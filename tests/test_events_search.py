"""事件列表关键字搜索与类型列表。"""

from datetime import datetime

import pytest
from flask import Flask


@pytest.fixture
def client(tmp_path, monkeypatch):
    import src.models.database as db_mod

    monkeypatch.setattr(db_mod, 'DB_PATH', str(tmp_path / 'nsfocus_monitor.db'))
    if hasattr(db_mod._local, 'conn'):
        monkeypatch.setattr(db_mod._local, 'conn', None)
    db_mod.get_db()
    from src.models import init_all_tables
    init_all_tables()
    from src.web.routes.system_routes import _ensure_event_ack_column
    assert _ensure_event_ack_column()
    from src.models.database import execute
    execute("INSERT INTO users (id, username, password_hash) VALUES (1, 'u', 'x')")

    from src.web.routes import system_routes
    app = Flask(__name__)
    app.register_blueprint(system_routes.bp)
    return app.test_client()


def _token():
    from src.web.auth import create_token
    return create_token(user_id=1, username='tester')


def _insert(event_type, severity, message):
    from src.models.database import execute
    now = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    execute(
        "INSERT INTO system_event_log (event_type, severity, message, created_at) VALUES (?, ?, ?, ?)",
        (event_type, severity, message, now),
    )


def _get(client, query):
    resp = client.get('/api/system/events?' + query, headers={'Authorization': f'Bearer {_token()}'})
    assert resp.status_code == 200, resp.data[:300]
    return resp.get_json()['data']


def test_event_keyword_search_and_type_list(client):
    _insert('log_error', 'WARNING', '{"log_file":"access.log","context":"GET /api/a 401"}')
    _insert('site_unavailable', 'ERROR', '{"url":"https://update.nsfocus.com","error":"timeout"}')
    _insert('collection_summary', 'INFO', '{"ok":true,"total_new":3}')

    data = _get(client, '?since_hours=24&q=update.nsfocus.com')
    assert data['total'] == 1
    assert data['events'][0]['event_type'] == 'site_unavailable'
    assert 'log_error' in data['event_types']
    assert 'collection_summary' in data['event_types']

    data = _get(client, '?since_hours=24&event_type=log_error&q=access.log')
    assert data['total'] == 1
    assert data['events'][0]['event_type'] == 'log_error'

    data = _get(client, '?since_hours=24&q=nothing-matches')
    assert data['total'] == 0


def test_event_search_escapes_like_wildcards(client):
    _insert('test', 'INFO', '{"note":"plain text"}')
    assert _get(client, '?since_hours=24&q=%25')['total'] == 0
    assert _get(client, '?since_hours=24&q=_')['total'] == 0
    assert _get(client, '?since_hours=24&q=plain')['total'] == 1
