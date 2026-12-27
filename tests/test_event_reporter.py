"""结构化事件上报：业务侧直接上报，不再依赖日志文本扫描。"""

import json

import pytest


def test_evt_marker_lines_are_ignored_by_scanner():
    from src.core.log_scanner import _is_ignored_line

    assert _is_ignored_line(
        '2026-12-27 13:00:00 [ERROR] monitor.scheduler: '
        'Single product collection failed: source_id=1 error=x [EVT:collection_failed]'
    )
    assert _is_ignored_line(
        '2026-12-27 13:00:00 [ERROR] monitor.email: '
        '[EMAIL] SMTP auth failed: 535 bad [EVT:smtp_auth_failed]'
    )
    # Session 过期链路：Quick 已迁移上报，备份切换仅降级不告警，通知成功行不再回扫
    assert _is_ignored_line(
        '2026-12-27 13:00:00 [ERROR] monitor.scheduler: '
        'Quick IPS: Session expired [EVT:quick_session_expired]'
    )
    assert _is_ignored_line(
        '2026-12-27 13:00:00 [WARNING] monitor.scheduler: '
        'Full [IPS]: session expired, trying backup session [EVT:session_failover]'
    )
    assert _is_ignored_line(
        '2026-12-27 13:00:00 [INFO] monitor.event_handler: '
        'Session expired notification sent: sid=21 (collect) [EVT:session_expired_notified]'
    )
    # 投递结果日志本身不能再被扫描成新告警（避免自激循环）
    assert _is_ignored_line(
        '2026-12-27 13:00:00 [INFO] monitor.event_reporter: '
        'Log alert sent: [采集错误] collection failed [EVT:event_reporter]'
    )
    # 未迁移的普通文本错误仍由 scanner 兜底
    assert not _is_ignored_line(
        '2026-12-27 13:00:00 [ERROR] monitor.scheduler: boom'
    )


def _reset_reporter():
    import src.core.event_reporter as er
    er._dedup.clear()
    er._HB_NOTIFY_KEY.clear()


def test_report_log_event_dedups_and_enqueues(monkeypatch):
    import src.core.event_reporter as er

    delivered = []
    monkeypatch.setattr(er, 'deliver_event', lambda finding, log=None: delivered.append(finding))
    _reset_reporter()

    assert er.report_log_event(
        'app.log', '采集错误', 'collection failed',
        context='Single product collection failed: source_id=1 error=x') is True
    # 同样的上下文 5 分钟内只上报一次
    assert er.report_log_event(
        'app.log', '采集错误', 'collection failed',
        context='Single product collection failed: source_id=1 error=x') is False

    er._ensure_worker()
    er._queue.join()

    assert len(delivered) == 1
    assert delivered[0]['error_type'] == '采集错误'
    assert delivered[0]['keyword'] == 'collection failed'
    _reset_reporter()


@pytest.fixture
def app_db(tmp_path, monkeypatch):
    import src.models.database as db_mod

    monkeypatch.setattr(db_mod, 'DB_PATH', str(tmp_path / 'nsfocus_monitor.db'))
    if hasattr(db_mod._local, 'conn'):
        monkeypatch.setattr(db_mod._local, 'conn', None)
    db_mod.get_db()

    from src.models import init_all_tables
    init_all_tables()
    return db_mod


def test_heartbeat_structured_report_respects_switches(app_db, monkeypatch):
    import src.core.event_reporter as er
    from src.models.database import execute

    delivered = []
    monkeypatch.setattr(er, 'deliver_event', lambda finding, log=None: delivered.append(finding))
    _reset_reporter()

    # 系统事件未启用 log_error → 不上报
    assert er.report_heartbeat(21, '过期', latency_ms=100, purpose='collect') is False
    er._queue.join()
    assert delivered == []

    # 启用 log_error 后，失败状态默认通知
    execute("UPDATE system_event_config SET enabled = 1, event_types = ?",
            (json.dumps(['log_error']),))
    assert er.report_heartbeat(21, '过期', latency_ms=100,
                               msg='302 跳转', purpose='collect') is True
    # 持续同一状态不重复通知（仅状态变化时通知）
    assert er.report_heartbeat(21, '过期', latency_ms=100,
                               msg='302 跳转', purpose='collect') is False
    # 成功状态默认不通知，但仍记录状态
    assert er.report_heartbeat(21, '正常', latency_ms=50, purpose='collect') is False
    # 开启「成功也通知」后：持续正常不再重复推，状态切换才通知
    execute("INSERT OR REPLACE INTO system_settings (key, value) "
            "VALUES ('heartbeat_log_notify_on_success', '1')")
    assert er.report_heartbeat(21, '正常', latency_ms=50, purpose='collect') is False
    assert er.report_heartbeat(21, '过期', latency_ms=100,
                               msg='302 跳转', purpose='collect') is True
    assert er.report_heartbeat(21, '正常', latency_ms=50, purpose='collect') is True

    er._ensure_worker()
    er._queue.join()

    assert [d['error_type'] for d in delivered] == ['hb_过期', 'hb_过期', 'hb_正常']
    assert delivered[0]['keyword'] == 'sid=21 过期'
    assert 'Session 失效' in delivered[0]['context']
    assert 'Session 心跳成功' in delivered[-1]['context']
    _reset_reporter()
