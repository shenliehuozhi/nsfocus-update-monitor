"""手动「重新推送」必须绕过 delivery_log 去重，并回传真实发送结果。

回归背景：
  /api/history/<sid>/resend 走 route_notifications(force_immediate=True) →
  _send_immediate 仍执行 delivery_log 去重，导致已推送过的包被 "Skip duplicate"
  静默跳过，接口却返回「已重新推送」；现在 force 路径显式传 ignore_dedup=True，
  接口按真实结果返回 sent/failed 计数与提示文案。
"""
import pytest
from flask import Flask


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    import src.models.database as db_mod

    db_file = tmp_path / 'nsfocus_monitor.db'
    monkeypatch.setattr(db_mod, 'DB_PATH', str(db_file))
    if hasattr(db_mod._local, 'conn'):
        monkeypatch.setattr(db_mod._local, 'conn', None)
    db_mod.get_db()
    from src.models import init_all_tables
    init_all_tables()
    return db_file


def test_force_immediate_forwards_ignore_dedup(monkeypatch):
    import src.notifiers.router as router
    import src.models.subscription as sub

    monkeypatch.setattr(router, '_is_maintenance_mode', lambda: False)
    monkeypatch.setattr(router, 'get_snapshot', lambda sid: {'id': sid})
    monkeypatch.setattr(sub, 'get_rule', lambda rid: {
        'id': rid, 'name': 'r', 'filter_conditions': {},
        'digest_mode': '', 'quiet_start': '', 'quiet_end': '',
        'delay_days': 0, 'min_interval_hours': 0, 'window_config': {},
    })
    captured = {}
    monkeypatch.setattr(router, '_send_immediate',
                        lambda snap, rule, **kw: captured.update(kw))

    router.route_notifications(1, 3, accumulate=False,
                               force_immediate=True, ignore_dedup=True)

    assert captured['accumulate'] is False
    assert captured['ignore_dedup'] is True


def test_force_immediate_defaults_to_keeping_dedup(monkeypatch):
    import src.notifiers.router as router
    import src.models.subscription as sub

    monkeypatch.setattr(router, '_is_maintenance_mode', lambda: False)
    monkeypatch.setattr(router, 'get_snapshot', lambda sid: {'id': sid})
    monkeypatch.setattr(sub, 'get_rule', lambda rid: {
        'id': rid, 'name': 'r', 'filter_conditions': {},
        'digest_mode': '', 'quiet_start': '', 'quiet_end': '',
        'delay_days': 0, 'min_interval_hours': 0, 'window_config': {},
    })
    captured = {}
    monkeypatch.setattr(router, '_send_immediate',
                        lambda snap, rule, **kw: captured.update(kw))

    router.route_notifications(1, 3, accumulate=False, force_immediate=True)

    assert captured['ignore_dedup'] is False


def test_resend_route_passes_ignore_dedup_and_aggregates(fresh_db, monkeypatch):
    from src.web.auth import create_token
    from src.web.routes import api_routes
    import src.notifiers.router as router_mod
    import src.models.snapshot as snap_mod
    import src.models.subscription as sub_mod

    calls = []

    monkeypatch.setattr(snap_mod, 'get_snapshot',
                        lambda sid: {'id': sid, 'file_name': 'a.zip'})
    monkeypatch.setattr(sub_mod, 'get_enabled_rules',
                        lambda: [{'id': 1}, {'id': 2}])

    def fake_route(sid, rid, **kw):
        calls.append((sid, rid, kw))
        if rid == 1:
            return {'sent': 1, 'failed': 0, 'skipped': 0, 'errors': []}
        return {'sent': 0, 'failed': 1, 'skipped': 0, 'errors': ['SMTP down']}

    monkeypatch.setattr(router_mod, 'route_notifications', fake_route)

    app = Flask(__name__)
    app.register_blueprint(api_routes.bp_history)
    resp = app.test_client().post(
        '/api/history/9/resend',
        headers={'Authorization': 'Bearer ' + create_token(1, 'tester')})

    body = resp.get_json()
    assert resp.status_code == 200
    assert calls and all(
        kw.get('force_immediate') is True
        and kw.get('ignore_dedup') is True
        and kw.get('accumulate') is False
        for _sid, _rid, kw in calls)
    assert body['code'] == 50001
    assert body['data'] == {'sent': 1, 'failed': 1, 'skipped': 0}
    assert '成功 1' in body['message'] and '失败 1' in body['message']
    assert 'SMTP down' in body['message']


def test_resend_route_reports_all_sent(fresh_db, monkeypatch):
    from src.web.auth import create_token
    from src.web.routes import api_routes
    import src.notifiers.router as router_mod
    import src.models.snapshot as snap_mod
    import src.models.subscription as sub_mod

    monkeypatch.setattr(snap_mod, 'get_snapshot', lambda sid: {'id': sid})
    monkeypatch.setattr(sub_mod, 'get_enabled_rules', lambda: [{'id': 5}])
    monkeypatch.setattr(
        router_mod, 'route_notifications',
        lambda sid, rid, **kw: {'sent': 2, 'failed': 0, 'skipped': 0, 'errors': []})

    app = Flask(__name__)
    app.register_blueprint(api_routes.bp_history)
    resp = app.test_client().post(
        '/api/history/9/resend',
        headers={'Authorization': 'Bearer ' + create_token(1, 'tester')})

    body = resp.get_json()
    assert body['code'] == 0
    assert body['data'] == {'sent': 2, 'failed': 0, 'skipped': 0}
    assert body['message'] == '已重新推送（成功 2 条）'


def test_resend_route_no_channels_message(fresh_db, monkeypatch):
    from src.web.auth import create_token
    from src.web.routes import api_routes
    import src.notifiers.router as router_mod
    import src.models.snapshot as snap_mod
    import src.models.subscription as sub_mod

    monkeypatch.setattr(snap_mod, 'get_snapshot', lambda sid: {'id': sid})
    monkeypatch.setattr(sub_mod, 'get_enabled_rules', lambda: [{'id': 5}])
    monkeypatch.setattr(
        router_mod, 'route_notifications',
        lambda sid, rid, **kw: {'sent': 0, 'failed': 0, 'skipped': 0,
                                'no_channels': True, 'errors': []})

    app = Flask(__name__)
    app.register_blueprint(api_routes.bp_history)
    resp = app.test_client().post(
        '/api/history/9/resend',
        headers={'Authorization': 'Bearer ' + create_token(1, 'tester')})

    body = resp.get_json()
    assert body['code'] == 0
    assert '没有绑定可用渠道' in body['message']


def test_manual_push_toast_uses_server_message():
    from tests.frontend_source import js_source

    src = js_source()
    assert "toast(r.message || (r.code === 0 ? '已推送' : '失败')" in src
    assert "'/history/' + sid + '/resend'" in src
