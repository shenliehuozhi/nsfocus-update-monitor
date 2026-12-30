"""API 访问来源白名单：TCP 对端校验、CIDR 匹配、防伪造与防自锁。"""
import pytest
from flask import Flask

from src.app import api_allowlist_guard
from src.web.allowlist import ip_allowed, is_loopback, parse_allowlist


@pytest.fixture
def env(tmp_path, monkeypatch):
    import src.models.database as db_mod

    db_file = tmp_path / 'nsfocus_monitor.db'
    monkeypatch.setattr(db_mod, 'DB_PATH', str(db_file))
    if hasattr(db_mod._local, 'conn'):
        monkeypatch.setattr(db_mod._local, 'conn', None)
    db_mod.get_db()

    from src.models import init_all_tables
    init_all_tables()

    from src.models.database import execute
    execute("INSERT INTO users (id, username, password_hash, is_admin) VALUES (1, 'admin', 'x', 1)")
    execute("INSERT INTO users (id, username, password_hash, is_admin) VALUES (2, 'viewer', 'x', 0)")

    app = Flask(__name__)
    app.before_request(api_allowlist_guard)

    @app.get('/api/health')
    def health():
        return {'code': 0, 'data': {'status': 'ok'}}

    @app.route('/api/settings/config', methods=['GET', 'PUT'])
    def config():
        return {'code': 0, 'data': {}}

    return app.test_client()


def _set(key, value):
    from src.models.database import execute
    execute("INSERT OR REPLACE INTO system_settings (key, value, updated_at) VALUES (?, ?, datetime('now'))",
            (key, value))


def _token(user_id=1):
    from src.web.auth import create_token
    return create_token(user_id, 'admin' if user_id == 1 else 'viewer')


def _get(client, remote='127.0.0.1', path='/api/health', headers=None):
    return client.get(path, environ_overrides={'REMOTE_ADDR': remote}, headers=headers or {})


def test_parse_allowlist_normalizes_and_rejects_invalid():
    items, err = parse_allowlist('10.0.0.0/8, 192.168.1.5;\n::1')
    assert err is None and items == ['10.0.0.0/8', '192.168.1.5', '::1']
    _, err = parse_allowlist('10.0.0.1, not-an-ip')
    assert err and 'not-an-ip' in err
    _, err = parse_allowlist(','.join(f'10.0.{i}.1' for i in range(60)))
    assert err and '50' in err


def test_ip_allowed_loopback_and_cidr():
    assert is_loopback('127.0.0.1') and is_loopback('::1') and is_loopback('::ffff:127.0.0.1')
    assert ip_allowed('127.0.0.1', '')
    assert ip_allowed('::1', '')
    assert ip_allowed('172.19.0.5', '172.19.0.0/16, 10.1.2.3')
    assert not ip_allowed('172.20.0.5', '172.19.0.0/16')
    assert ip_allowed('10.1.2.3', '172.19.0.0/16, 10.1.2.3')
    assert not ip_allowed('203.0.113.1', 'invalid-entry')


def test_guard_disabled_allows_any_remote(env):
    assert _get(env, remote='203.0.113.9').status_code == 200


def test_guard_enabled_empty_allowlist_blocks_non_loopback(env):
    _set('api_allowlist_enabled', '1')
    assert _get(env, remote='127.0.0.1').status_code == 200
    assert _get(env, remote='::1').status_code == 200
    r = _get(env, remote='203.0.113.9')
    assert r.status_code == 403
    assert r.get_json()['code'] == 40300
    assert '白名单' in r.get_json()['message']
    # 伪造请求头不能绕过 TCP 对端校验
    r2 = _get(env, remote='203.0.113.9', headers={'X-Forwarded-For': '127.0.0.1', 'Host': '127.0.0.1'})
    assert r2.status_code == 403


def test_guard_cidr_allowlist_allows_configured_subnet(env):
    _set('api_allowlist_enabled', '1')
    _set('api_allowlist', '10.8.0.0/16, 172.19.0.1')
    assert _get(env, remote='10.8.3.4').status_code == 200
    assert _get(env, remote='172.19.0.1').status_code == 200
    assert _get(env, remote='10.9.0.1').status_code == 403
    assert _get(env, remote='172.19.0.2').status_code == 403
    # 静态 HTML 不受影响
    assert env.get('/', environ_overrides={'REMOTE_ADDR': '203.0.113.9'}).status_code == 404


def test_guard_admin_config_escape_hatch_prevents_lockout(env):
    _set('api_allowlist_enabled', '1')
    _set('api_allowlist', '')
    auth = {'Authorization': 'Bearer ' + _token(1)}
    assert _get(env, remote='203.0.113.9', path='/api/settings/config', headers=auth).status_code == 200
    r = env.put('/api/settings/config', json={'api_allowlist_enabled': '0'},
                environ_overrides={'REMOTE_ADDR': '203.0.113.9'}, headers=auth)
    assert r.status_code == 200
    # 未登录或非管理员仍被拦截
    assert _get(env, remote='203.0.113.9', path='/api/settings/config').status_code == 403
    assert _get(env, remote='203.0.113.9', path='/api/settings/config',
                headers={'Authorization': 'Bearer ' + _token(2)}).status_code == 403


def test_guard_legacy_localhost_only_compat(env):
    _set('api_localhost_only', '1')
    assert _get(env, remote='127.0.0.1').status_code == 200
    assert _get(env, remote='203.0.113.9').status_code == 403
    # 新键优先于旧键
    _set('api_allowlist_enabled', '0')
    assert _get(env, remote='203.0.113.9').status_code == 200


def test_normalize_api_allowlist_payload():
    from src.web.routes.api_routes import _normalize_api_allowlist_payload
    data = {'api_allowlist': '10.0.0.1, 172.19.0.0/16', 'api_localhost_only': '1'}
    assert _normalize_api_allowlist_payload(data) is None
    assert data['api_allowlist'] == '10.0.0.1, 172.19.0.0/16'
    assert data['api_localhost_only'] == '0'
    bad = {'api_allowlist': '10.0.0.1, bad'}
    assert 'bad' in _normalize_api_allowlist_payload(bad)
