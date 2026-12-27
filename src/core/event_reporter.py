"""结构化事件上报：业务代码在事件发生处直接上报，不再依赖日志文本 grep。

过去 log_scanner 每 30 分钟按关键词扫描 service.log / heartbeat.log：
日志文案一改就漏报，第三方文本里的 Exception 又容易误报，而且最多要
等一个扫描周期才能发现。现在业务模块调用 report_log_event() 或
report_heartbeat() 后立即进入后台队列，由 worker 线程投递到
/api/system/events/ingest（与 log_scanner 共用同一条事件链：去重→写库→通知）。

log_scanner 仍保留，作为尚未迁移的第三方异常文本的兜底；日志行带
[EVT:<code>] 标记的说明已由业务侧结构化上报，扫描时直接忽略，避免重复通知。
"""

import hashlib
import os
import queue
import threading
import time
from datetime import datetime

from src.core.logger import get_logger

logger = get_logger('event_reporter')

# 业务日志行里的结构化上报标记，例如 "... collection failed ... [EVT:collection_failed]"
EVENT_MARKER = '[EVT:'

_DEDUP_TTL = 300  # 秒；与 ingest_log_alert 的 5 分钟去重窗口一致
_QUEUE_MAX = 200

_queue: "queue.Queue[dict]" = queue.Queue(maxsize=_QUEUE_MAX)
_worker = None
_worker_lock = threading.Lock()

_dedup: dict = {}
_dedup_lock = threading.Lock()

# 心跳通知去重状态：key = f'sid={sid}|status={status}'，value = 上次通知时间戳
_HB_NOTIFY_KEY: dict = {}


def _get_setting(key: str, default: str = '') -> str:
    """Read a system_settings value (same lookup the scanner used)."""
    try:
        from src.models.database import query
        rows = query("SELECT value FROM system_settings WHERE key = ?", (key,))
        return rows[0]['value'] if rows else default
    except Exception:
        return default


def _ensure_worker():
    """Lazily start the single background delivery thread."""
    global _worker
    if _worker is not None and _worker.is_alive():
        return
    with _worker_lock:
        if _worker is not None and _worker.is_alive():
            return
        _worker = threading.Thread(target=_worker_loop, name='event_reporter', daemon=True)
        _worker.start()


def _worker_loop():
    while True:
        item = _queue.get()
        try:
            deliver_event(item, log=logger)
        except Exception as e:
            logger.warning(f'event delivery failed: {e}')
        finally:
            _queue.task_done()


def deliver_event(finding: dict, log=None) -> None:
    """POST one finding to /api/system/events/ingest (blocking, for worker/scanner).

    ReadTimeout means the request may already have been processed by ingest
    (event written / notification sent) — do not fall back and resend.
    Other failures (port down etc.) fall back to the in-process DB path.
    """
    import requests as _requests

    log = log or logger
    port = os.getenv('MONITOR_PORT', '9999')
    payload = {
        'log_file': finding.get('log_file', ''),
        'error_type': finding.get('error_type', ''),
        'keyword': finding.get('keyword', ''),
        'context': finding.get('context', ''),
        'line_number': finding.get('line_number'),
    }
    try:
        resp = _requests.post(
            f'http://127.0.0.1:{port}/api/system/events/ingest',
            json=payload,
            # ingest 内统一走 _deliver_event，遇 IM 节流/重试可能耗时 >5s；
            # 连接阶段仍 5s 快速失败，读取阶段给足 125s。
            timeout=(5, 125),
        )
        if resp.status_code == 200:
            data = resp.json()
            if data.get('skipped'):
                log.debug(f"Log alert deduped: {finding.get('keyword')} [EVT:event_reporter]")
            else:
                log.info(f"Log alert sent: [{finding.get('error_type')}] {finding.get('keyword')} [EVT:event_reporter]")
        else:
            log.warning(f"Log alert HTTP {resp.status_code}: {resp.text[:100]} [EVT:event_reporter]")
    except _requests.exceptions.ReadTimeout:
        log.warning(f"Log alert ingest slow (read timeout): {finding.get('keyword')} [EVT:event_reporter]")
    except Exception:
        from src.core.event_handler import emit_log_error
        emit_log_error(
            log_file=finding.get('log_file', ''),
            error_type=finding.get('error_type', ''),
            keyword=finding.get('keyword', ''),
            context=finding.get('context', ''),
            line_number=finding.get('line_number'),
        )


def report_log_event(log_file: str, error_type: str, keyword: str,
                     context: str = '', line_number: int = None,
                     source: str = '', dedup_ttl: int = _DEDUP_TTL) -> bool:
    """结构化上报一条错误事件（非阻塞）。

    返回 True 表示已入队投递；False 表示被去重或队列已满。
    """
    ctx = (context or '').strip()
    if dedup_ttl:
        if ctx:
            ctx_key = hashlib.sha1(ctx.encode('utf-8', 'replace')).hexdigest()
            key = (error_type, keyword, ctx_key)
        else:
            key = (log_file, error_type, keyword)
        now = time.time()
        with _dedup_lock:
            last = _dedup.get(key, 0)
            if now - last < dedup_ttl:
                return False
            _dedup[key] = now
            if len(_dedup) > 500:
                for k, t in list(_dedup.items()):
                    if now - t > dedup_ttl:
                        _dedup.pop(k, None)

    _ensure_worker()
    try:
        _queue.put_nowait({
            'log_file': log_file,
            'error_type': error_type,
            'keyword': keyword,
            'context': context,
            'line_number': line_number,
            'source': source,
        })
    except queue.Full:
        logger.warning(f'event_reporter queue full, dropped: [{error_type}] {keyword}')
        return False
    return True


def report_heartbeat(session_id, status: str, latency_ms: int = 0, msg: str = '',
                     purpose: str = '', collect_mode: str = '') -> bool:
    """心跳状态结构化上报（在 log_heartbeat 写入日志后调用）。

    语义与旧 log_scanner._scan_heartbeat_log 等价：
      - 正常 仅在 heartbeat_log_notify_on_success=1 时通知
      - 过期/污染/错误 在 heartbeat_log_notify_on_failure=1（默认开）时通知
      - sid+status 去重；系统事件需启用 log_error
    """
    try:
        from src.models.event_log import is_event_enabled
        if not is_event_enabled('log_error'):
            return False
    except Exception:
        return False

    notify_on_success = _get_setting('heartbeat_log_notify_on_success', '0') == '1'
    notify_on_failure = _get_setting('heartbeat_log_notify_on_failure', '1') == '1'
    should_notify = (
        (status == '正常' and notify_on_success) or
        (status in ('过期', '污染', '错误') and notify_on_failure)
    )
    if not should_notify:
        return False

    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    dedup_key = f'sid={session_id}|status={status}'
    with _dedup_lock:
        last = _HB_NOTIFY_KEY.get(dedup_key)
        if last is not None and last >= ts:
            return False
        _HB_NOTIFY_KEY[dedup_key] = ts

    purpose_cn = '采集' if purpose == 'collect' else '探测'
    collect_tag = f'/[{collect_mode}]' if collect_mode else ''
    if status == '正常':
        title = '【Session 心跳成功】'
        suggest = f'Session {session_id} ({purpose_cn}{collect_tag}) 连接正常，延迟 {latency_ms}ms'
    elif status == '过期':
        title = '【Session 失效】'
        suggest = f'Session {session_id} ({purpose_cn}{collect_tag}) 已过期，请重新登录更新 cookie'
    elif status == '污染':
        title = '【Session 污染】'
        suggest = f'Session {session_id} ({purpose_cn}{collect_tag}) 上下文被污染，请重新登录'
    else:
        title = '【Session 心跳失败】'
        suggest = f'Session {session_id} ({purpose_cn}{collect_tag}) 心跳错误：{msg}'

    return report_log_event(
        'heartbeat.log', f'hb_{status}', f'sid={session_id} {status}',
        context=f'{ts} {title}\n{suggest}',
        dedup_ttl=0, source='heartbeat',
    )
