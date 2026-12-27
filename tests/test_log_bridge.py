"""写入时日志桥接：未迁移的文本错误立刻转结构化事件，扫描器不再重复识别。"""

import logging

import pytest


def _record(msg, name='monitor.scheduler', args=()):
    return logging.LogRecord(name, logging.WARNING, __file__, 1, msg, args, None)


def _drain(er):
    er._ensure_worker()
    er._queue.join()


@pytest.mark.parametrize('msg,error_type,marker', [
    ('Pre-flight 网络错误（HTTP 502），30s 后重试 1/3', '网络错误', '[EVT:bridge_net]'),
    ('[EMAIL] Network error: Connection refused', '网络错误', '[EVT:bridge_net]'),
    ('Failed to write snapshot: No space left on device', '系统错误', '[EVT:bridge_sys]'),
    ('Quick IPS: Session expired', '认证错误', '[EVT:bridge_auth]'),
    ('upload failed: download failed', '采集错误', '[EVT:bridge_collect]'),
])
def test_bridge_reports_and_marks_unmigrated_text(_isolate_event_reporter, msg, error_type, marker):
    import src.core.event_reporter as er
    from src.core.log_scanner import _is_ignored_line
    from src.core.logger import _LegacyErrorBridge

    delivered = _isolate_event_reporter
    er._dedup.clear()

    rec = _record(msg)
    assert _LegacyErrorBridge().filter(rec) is True
    assert rec.getMessage().endswith(marker)
    assert _is_ignored_line(rec.getMessage())

    _drain(er)
    assert delivered and delivered[0]['error_type'] == error_type
    assert delivered[0]['source'] == 'logger.bridge'


def test_bridge_skips_already_marked_own_loggers_and_db_errors(_isolate_event_reporter):
    import src.core.event_reporter as er
    from src.core.logger import _LegacyErrorBridge

    delivered = _isolate_event_reporter
    er._dedup.clear()
    bridge = _LegacyErrorBridge()

    marked = _record('Single product collection failed: error=x [EVT:collection_failed]')
    bridge.filter(marked)
    assert marked.getMessage().endswith('[EVT:collection_failed]')

    own = _record('event delivery failed: Connection refused', name='monitor.event_reporter')
    bridge.filter(own)
    assert '[EVT:' not in own.getMessage()

    db = _record('OperationalError: no such table')
    bridge.filter(db)
    assert '[EVT:' not in db.getMessage()  # DB错误 由 Flask errorhandler 实时处理

    plain = _record('something odd happened')
    bridge.filter(plain)
    assert plain.getMessage() == 'something odd happened'

    _drain(er)
    assert delivered == []


def test_bridge_keeps_formatted_args_and_dedups(_isolate_event_reporter):
    import src.core.event_reporter as er
    from src.core.logger import _LegacyErrorBridge

    delivered = _isolate_event_reporter
    er._dedup.clear()
    bridge = _LegacyErrorBridge()

    r1 = _record('Pre-flight 网络错误（%s），%ds 后重试 %d/%d', args=('HTTP 502', 30, 1, 3))
    bridge.filter(r1)
    assert r1.getMessage() == 'Pre-flight 网络错误（HTTP 502），30s 后重试 1/3 [EVT:bridge_net]'

    # 同一文本 5 分钟内重复出现：仍打标供扫描器忽略，但不再入队
    r2 = _record('Pre-flight 网络错误（HTTP 502），30s 后重试 1/3')
    bridge.filter(r2)
    _drain(er)
    assert len(delivered) == 1


def test_local_access_error_reports_only_localhost_4xx5xx(_isolate_event_reporter):
    import src.core.event_reporter as er
    from src.app import report_local_access_error

    delivered = _isolate_event_reporter
    er._dedup.clear()

    report_local_access_error('10.0.0.5', 'GET', '/api/x', 404)
    report_local_access_error('127.0.0.1', 'GET', '/api/health', 200)
    report_local_access_error('127.0.0.1', 'GET', '/api/missing', 404)
    report_local_access_error('127.0.0.1', 'GET', '/api/missing', 404)  # 5 分钟内去重
    _drain(er)

    assert len(delivered) == 1
    ev = delivered[0]
    assert ev['error_type'] == 'HTTP错误'
    assert ev['keyword'] == 'HTTP 404'
    assert ev['log_file'] == 'access.log'
    assert ev['context'] == '127.0.0.1 GET /api/missing 404'
