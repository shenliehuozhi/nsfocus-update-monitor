"""本地访问 4xx 噪声治理：登录探测/静态图标/API 参数错误不再生成事件。"""

import pytest


def test_benign_local_access_errors_are_ignored(monkeypatch):
    import src.core.event_reporter as er
    from src.app import report_local_access_error

    calls = []
    monkeypatch.setattr(er, 'report_log_event', lambda *a, **k: calls.append((a, k)))

    # 预期客户端行为：登录态探测、静态图标、参数校验、常见 4xx
    report_local_access_error('127.0.0.1', 'GET', '/api/auth/me', 401)
    report_local_access_error('127.0.0.1', 'GET', '/api/system/log-files', 401)
    report_local_access_error('127.0.0.1', 'GET', '/favicon.ico', 404)
    report_local_access_error('127.0.0.1', 'GET', '/login', 404)
    report_local_access_error('127.0.0.1', 'GET', '/api/system/logs', 400)
    report_local_access_error('127.0.0.1', 'POST', '/api/system/logs', 405)
    report_local_access_error('::1', 'GET', '/api/auth/me', 403)
    assert calls == []

    # 真正的异常仍要上报：API 路由缺失 404、服务端 5xx
    report_local_access_error('127.0.0.1', 'GET', '/api/missing', 404)
    report_local_access_error('127.0.0.1', 'GET', '/api/system/boom', 500)
    assert len(calls) == 2
    assert calls[0][0][1] == 'HTTP错误'
    assert calls[0][0][2] == 'HTTP 404'
    assert calls[1][0][2] == 'HTTP 500'


@pytest.fixture
def ingest_client(tmp_path, monkeypatch):
    import src.models.database as db_mod

    monkeypatch.setattr(db_mod, 'DB_PATH', str(tmp_path / 'nsfocus_monitor.db'))
    if hasattr(db_mod._local, 'conn'):
        monkeypatch.setattr(db_mod._local, 'conn', None)
    db_mod.get_db()
    from src.models import init_all_tables
    init_all_tables()

    from flask import Flask
    from src.web.routes import system_routes
    system_routes._log_alert_dedup.clear()
    app = Flask(__name__)
    app.register_blueprint(system_routes.bp)
    yield app.test_client()
    system_routes._log_alert_dedup.clear()


def test_ingest_ignores_benign_access_errors(ingest_client):
    from src.models.database import query
    resp = ingest_client.post('/api/system/events/ingest', json={
        'log_file': 'access.log',
        'error_type': 'HTTP错误',
        'keyword': 'HTTP 401',
        'context': '127.0.0.1 GET /api/auth/me 401',
    })
    assert resp.status_code == 200
    assert resp.get_json().get('skipped') is True
    count = query("SELECT COUNT(*) AS n FROM system_event_log WHERE event_type='log_error'")[0]['n']
    assert count == 0

    resp = ingest_client.post('/api/system/events/ingest', json={
        'log_file': 'access.log',
        'error_type': 'HTTP错误',
        'keyword': 'HTTP 404',
        'context': '127.0.0.1 GET /favicon.ico 404',
    })
    assert resp.get_json().get('skipped') is True
    count = query("SELECT COUNT(*) AS n FROM system_event_log WHERE event_type='log_error'")[0]['n']
    assert count == 0
