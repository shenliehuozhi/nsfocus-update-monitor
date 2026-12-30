"""Web 访问来源白名单：全站（页面 + 静态 + API）TCP 对端校验、CIDR 与防伪造。"""
import pytest
from flask import Flask

from src.app import web_allowlist_guard
from src.web.allowlist import ip_allowed, is_loopback, parse_allowlist


@pytest.fixture
def client(tmp_path, monkeypatch):
    import src.models.database as db_mod

    db_file = tmp_path / 'nsfocus_monitor.db'
    monkeypatch.setattr(db_mod, 'DB_PATH', str(db_file))
    if hasattr(db_mod._local, 'conn'):
        monkeypatch.setattr(db_mod._local, 'conn', None)
    db_mod.get_db()

    from src.models import init_all_tables
    init_all_tables()

    app = Flask(__name__)
    app.before_request(web_allowlist_guard)

    @app.get('/')
    def index():
        return '<html><body>index</body></html>'

    @app.get('/static/app.css')
    def static_css():
        return 'body{}', 200, {'Content-Type': 'text/css'}

    @app.get('/api/health')
    def health():
        return {'code': 0, 'data': {'status': 'ok'}}

    return app.test_client()


def _set(key, value):
    from src.models.database import execute
    execute("INSERT OR REPLACE INTO system_settings (key, value, updated_at) VALUES (?, ?, datetime('now'))",
            (key, value))


def _get(client, path='/', remote='127.0.0.1', headers=None):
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


def test_guard_disabled_allows_any_remote(client):
    for path in ('/', '/static/app.css', '/api/health'):
        assert _get(client, path, remote='203.0.113.9').status_code == 200


def test_guard_enabled_empty_allowlist_blocks_whole_site(client):
    _set('web_allowlist_enabled', '1')
    for path in ('/', '/static/app.css', '/api/health'):
        assert _get(client, path, remote='127.0.0.1').status_code == 200
        assert _get(client, path, remote='::1').status_code == 200
        r = _get(client, path, remote='203.0.113.9')
        assert r.status_code == 403
        if path.startswith('/api/'):
            assert r.get_json()['code'] == 40300
            assert '白名单' in r.get_json()['message']
        else:
            assert '访问受限' in r.get_data(as_text=True)
            assert '203.0.113.9' in r.get_data(as_text=True)
            # 403 页自包含，不引用会被同样拦截的静态资源
            assert '<link' not in r.get_data(as_text=True)
            assert '<script' not in r.get_data(as_text=True)
    # 伪造请求头不能绕过 TCP 对端校验
    r2 = _get(client, '/', remote='203.0.113.9',
              headers={'X-Forwarded-For': '127.0.0.1', 'Host': '127.0.0.1'})
    assert r2.status_code == 403


def test_guard_cidr_allowlist_allows_whole_site(client):
    _set('web_allowlist_enabled', '1')
    _set('web_allowlist', '10.8.0.0/16, 172.19.0.1')
    for path in ('/', '/static/app.css', '/api/health'):
        assert _get(client, path, remote='10.8.3.4').status_code == 200
        assert _get(client, path, remote='172.19.0.1').status_code == 200
        assert _get(client, path, remote='10.9.0.1').status_code == 403
        assert _get(client, path, remote='172.19.0.2').status_code == 403


def test_guard_legacy_keys_compat_and_priority(client):
    for legacy in ('api_localhost_only', 'api_allowlist_enabled'):
        _set(legacy, '1')
        assert _get(client, '/', remote='127.0.0.1').status_code == 200
        assert _get(client, '/', remote='203.0.113.9').status_code == 403
        _set(legacy, '0')
    # 旧键配了 CIDR 时兼容沿用
    _set('api_allowlist_enabled', '1')
    _set('api_allowlist', '10.20.0.0/16')
    assert _get(client, '/', remote='10.20.1.1').status_code == 200
    assert _get(client, '/', remote='10.21.1.1').status_code == 403
    # 新键显式关闭时优先于旧键
    _set('web_allowlist_enabled', '0')
    assert _get(client, '/', remote='10.21.1.1').status_code == 200


def test_normalize_web_allowlist_payload():
    from src.web.routes.api_routes import _normalize_web_allowlist_payload
    data = {'web_allowlist': '10.0.0.1, 172.19.0.0/16',
            'api_localhost_only': '1', 'api_allowlist_enabled': '1'}
    assert _normalize_web_allowlist_payload(data) is None
    assert data['web_allowlist'] == '10.0.0.1, 172.19.0.0/16'
    assert data['api_localhost_only'] == '0'
    assert data['api_allowlist_enabled'] == '0'
    assert 'bad' in _normalize_web_allowlist_payload({'web_allowlist': '10.0.0.1, bad'})
    enabled = {'web_allowlist_enabled': '1', 'api_allowlist_enabled': '1'}
    assert _normalize_web_allowlist_payload(enabled) is None
    assert enabled['api_allowlist_enabled'] == '0'
