"""日志查看接口：轮转备份（app.log.1 / *.gz）可读，非法文件名仍被拒绝。"""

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


def _get(client, filename, extra=''):
    resp = client.get(
        f'/api/system/logs?file={filename}&lines=20{extra}',
        headers={'Authorization': f'Bearer {_token()}'},
    )
    return resp.status_code, resp.get_json()


@pytest.fixture
def log_dir(tmp_path, monkeypatch):
    d = tmp_path / 'logs'
    d.mkdir()
    (d / 'app.log').write_text(
        '2026-12-27 10:00:00 [INFO] monitor.a: live line\n', encoding='utf-8')
    (d / 'app.log.1').write_text(
        '2026-12-26 10:00:00 [ERROR] monitor.a: rotated error\n', encoding='utf-8')
    with gzip.open(d / 'service_error.log.2.gz', 'wt', encoding='utf-8') as f:
        f.write(''.join(f'gz line {i}\n' for i in range(1, 51)))
    (d / 'app.log.bak').write_text('should never be readable\n', encoding='utf-8')
    monkeypatch.setattr('src.core.logger.get_log_dir', lambda: str(d))
    return d


def test_rotated_backup_is_readable(client, log_dir):
    status, body = _get(client, 'app.log.1')
    assert status == 200
    lines = body['data']['lines']
    assert any('rotated error' in l for l in lines)


def test_gz_backup_returns_tail_lines(client, log_dir):
    status, body = _get(client, 'service_error.log.2.gz')
    assert status == 200
    lines = body['data']['lines']
    assert len(lines) == 20
    assert lines[0].strip() == 'gz line 50'
    assert lines[-1].strip() == 'gz line 31'


@pytest.mark.parametrize('name', [
    '../etc/passwd',
    'sub/app.log',
    'app.log.bak',
    'app.log.evil',
    'secret.txt',
    'app.log.1.tmp',
])
def test_invalid_filenames_still_rejected(client, log_dir, name):
    status, _ = _get(client, name)
    assert status == 400
