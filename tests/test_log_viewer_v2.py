"""日志查看增强：过滤后取尾、时间顺序、关键字/排除、脱敏、下载、增量游标。"""

import gzip

import pytest
from flask import Flask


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
    from src.models.database import execute
    execute("INSERT INTO users (id, username, password_hash) VALUES (1, 'u', 'x')")

    from src.web.routes import system_routes
    app = Flask(__name__)
    app.register_blueprint(system_routes.bp)
    return app.test_client()


def _token():
    from src.web.auth import create_token
    return create_token(user_id=1, username='tester')


def _headers():
    return {'Authorization': f'Bearer {_token()}'}


@pytest.fixture
def log_dir(tmp_path, monkeypatch):
    d = tmp_path / 'logs'
    d.mkdir()
    rows = []
    for i in range(1, 301):
        lvl = 'ERROR' if i == 10 else 'INFO'
        rows.append(f'2026-12-27 10:{i // 60:02d}:{i % 60:02d} [{lvl}] monitor.a: line-{i:03d}')
    (d / 'app.log').write_text('\n'.join(rows) + '\n', encoding='utf-8')
    (d / 'access.log').write_text(
        '2026-12-27 10:00:00 127.0.0.1 GET /api/a 200 12ms\n'
        '2026-12-27 10:00:01 127.0.0.1 GET /api/b 500 30ms\n',
        encoding='utf-8')
    with gzip.open(d / 'service.log.1.gz', 'wt', encoding='utf-8') as f:
        f.write(''.join(f'2026-12-27 09:00:{i:02d} gz-needle-{i}\n' for i in range(1, 31)))
    (d / 'secret.log').write_text(
        '2026-12-27 10:00:00 [INFO] x: token=abc123 cookie=sid42 user a.b@example.com\n',
        encoding='utf-8')
    monkeypatch.setattr('src.core.logger.get_log_dir', lambda: str(d))
    return d


def _get(client, query):
    resp = client.get('/api/system/logs?' + query, headers=_headers())
    return resp.status_code, resp.get_json()


def test_level_filter_scans_past_tail_window(client, log_dir):
    status, body = _get(client, 'file=app.log&lines=10&level=ERROR')
    assert status == 200
    data = body['data']
    assert any('line-010' in l for l in data['lines'])
    # 扫描范围大于最后 10 行，避免“无匹配”假象；完整扫描后无截断
    assert data['scanned'] == 300
    assert data['matched'] == 1
    assert data['scan_limited'] is False


def test_keyword_include_and_exclude_filters(client, log_dir):
    status, body = _get(client, 'file=app.log&lines=50&q=line-123&order=asc')
    assert status == 200
    lines = body['data']['lines']
    assert len(lines) == 1 and 'line-123' in lines[0]
    assert body['data']['matched'] == 1

    status, body = _get(client, 'file=app.log&lines=50&q=line-1&exclude=line-10&order=asc')
    lines = body['data']['lines']
    assert lines and all('line-10' not in l for l in lines)
    assert all('line-1' in l for l in lines)


def test_keyword_search_works_on_gz_rotation(client, log_dir):
    status, body = _get(client, 'file=service.log.1.gz&lines=5&q=needle-17&order=asc')
    assert status == 200
    assert body['data']['lines'] == ['2026-12-27 09:00:17 gz-needle-17']


def test_order_asc_is_chronological(client, log_dir):
    status, body = _get(client, 'file=app.log&lines=5&order=asc')
    assert status == 200
    lines = body['data']['lines']
    assert lines[0].endswith('line-296')
    assert lines[-1].endswith('line-300')


def test_sensitive_values_are_masked(client, log_dir):
    status, body = _get(client, 'file=secret.log&lines=10')
    assert status == 200
    line = body['data']['lines'][0]
    assert 'abc123' not in line
    assert 'sid42' not in line
    assert 'a.b@example.com' not in line
    assert '***@example.com' in line
    assert 'token=***' in line and 'cookie=***' in line
    status, body = _get(client, 'file=secret.log&lines=10&mask=0')
    assert 'abc123' in body['data']['lines'][0]


def test_since_ts_inclusive_incremental_cursor(client, log_dir):
    # 同一秒内的多行：inclusive 返回同秒行，严格模式只返回更晚的行
    p = log_dir / 'same.log'
    p.write_text(
        '2026-12-27 10:00:00 [INFO] a: one\n'
        '2026-12-27 10:00:00 [INFO] a: two\n'
        '2026-12-27 10:00:01 [INFO] a: three\n', encoding='utf-8')
    status, body = _get(client, 'file=same.log&lines=10&since_ts=2026-12-27+10:00:00&since_inclusive=1&order=asc')
    assert status == 200
    assert [l.split()[-1] for l in body['data']['lines']] == ['one', 'two', 'three']
    status, body = _get(client, 'file=same.log&lines=10&since_ts=2026-12-27+10:00:00&order=asc')
    assert [l.split()[-1] for l in body['data']['lines']] == ['three']


def test_download_view_and_full_are_masked(client, log_dir):
    resp = client.get('/api/system/logs/download?file=secret.log&view=0', headers=_headers())
    assert resp.status_code == 200
    assert 'attachment' in resp.headers['Content-Disposition']
    text = resp.get_data(as_text=True)
    assert 'abc123' not in text and '***@example.com' in text

    resp = client.get(
        '/api/system/logs/download?file=app.log&view=1&q=line-010&order=asc',
        headers=_headers())
    assert resp.status_code == 200
    text = resp.get_data(as_text=True)
    assert 'line-010' in text and 'line-011' not in text

    resp = client.get('/api/system/logs/download?file=../etc/passwd', headers=_headers())
    assert resp.status_code == 400


def test_download_gz_is_expanded_and_masked(client, log_dir):
    resp = client.get('/api/system/logs/download?file=service.log.1.gz', headers=_headers())
    assert resp.status_code == 200
    assert 'service.log.1' in resp.headers['Content-Disposition']
    text = resp.get_data(as_text=True)
    assert 'gz-needle-1' in text and 'gz-needle-30' in text


def test_log_files_include_kind_and_base(client, log_dir):
    resp = client.get('/api/system/log-files', headers=_headers())
    assert resp.status_code == 200
    files = {f['name']: f for f in resp.get_json()['data']['files']}
    assert files['app.log']['kind'] == 'active'
    assert files['service.log.1.gz']['kind'] == 'rotated'
    assert files['service.log.1.gz']['base'] == 'service.log'
