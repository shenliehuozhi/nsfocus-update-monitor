"""Scheduler — periodic collection + detection + notification pipeline.

Supports two modes:
  'delta' (fast) — only check list pages, ~20s, for frequent runs
  'full'  (slow) — traverse all detail pages, ~15-20min, for weekly deep scan
"""

import os
import random
import time
import threading
import atexit
from datetime import datetime, timedelta, timezone
from typing import Optional

from src.core.logger import get_logger
from src.core.site_url import get_base_url, join_url
from src.collectors.nsfocus import (
    NsfocusCollector, SessionExpiredError, RedirectToLicenseError,
    _get_products as _collector_products,
)
from src.detector.change import run_detection, get_new_for_subscription
from src.notifiers.router import route_notifications, process_delayed_queue
from src.models.user_session import (
    get_active_sessions,
    get_active_collect_sessions,
    update_status, update_heartbeat, log_heartbeat,
)
from src.models.snapshot import (
    get_source_by_name, update_source_health,
    list_sources as list_content_sources,
    create_source as create_content_source,
    get_active_snapshots,
    upsert_source,
)
from src.models.subscription import get_enabled_rules
from src.notifiers.base import resolve_chain_pkg

logger = get_logger('scheduler')

# ── URL / path_id → Chain 缓存（用于订阅规则链路径匹配）─────────────
# 结构: _url_chain_cache[source_id] = {
#   'by_url':      {norm_url: chain_list},         # legacy fallback
#   'by_path_id':  {path_id: chain_list},          # 精确匹配(优先)
# }
# 在 start_scheduler 时通过 _build_url_chain_cache() 构建。
#
# path_id 算法与 _collect_quick / _extract_table_items 完全一致:
#   MD5(站点基础地址 + url)[:12]
# content_sources.package_type.paths[].path_id 字段当前未存(discover 时未写),
# 因此 cache 重建时实时计算,确保与 snapshots.path_id 字符串完全一致。
_url_chain_cache: dict[int, dict[str, dict]] = {}
_chain_cache_loaded = False



def _compute_path_id(source_url: str, chain: list = None) -> str:
    """Compute path_id from source_url only.

    Chain argument is accepted but ignored — it was previously used in the
    hash to disambiguate chains sharing a URL, but that caused snapshots to
    be re-keyed (and re-emitted) whenever paths.chain text drifted (e.g.
    sec_c_b_tit block names changed). Identity should be stable across
    chain-text changes: a file is the same file regardless of which
    subscription branch discovered it. See plan discussion 2026-07-16.

    `chain` is kept in the signature for backward compatibility with callers
    that still pass it.
    """
    import hashlib as _hl
    url = source_url or ''
    if not url.startswith('http'):
        url = join_url(url)
    return _hl.md5(url.encode()).hexdigest()[:12]


def _build_url_chain_cache():
    """从 DB 加载所有 source 的 package_type.paths，构建 chain 反查缓存。

    snapshot 通过 source_url + path_id 在这里反查 chain，用于订阅规则链路径匹配。
    每次 scheduler 启动时重建（产品管理修改路径后下次调度自动刷新）。

    2026-08-08: 改为同 URL 存所有 chain(共享 URL 时 NSFocus 返回同一组 snap,
    不同 chain 都需要匹配订阅规则)。调用方 detector/change.py 用 snap 的
    ver/pkg 进一步精确匹配(订阅链 match)。
    """
    global _url_chain_cache, _chain_cache_loaded
    import json as _json
    from src.models.database import query

    _url_chain_cache = {}
    rows = query("SELECT id, package_type FROM content_sources WHERE is_active=1")
    for row in rows:
        try:
            pt = _json.loads(row['package_type'] or '{}')
        except Exception:
            pt = {}
        # 同 URL 收集所有 chain(URL 去重下多 chain 共 URL,都该被订阅匹配考虑)
        url_to_chains = {}
        # 2026-08-08: path_id → list of chains。URL-only path_id 多 chain 共享,
        # 存 list 让 detector 试每条 chain (订阅海光 leaf 时 path_id 取到 WAF chain,
        # 继续试海光 chain 匹配)。
        path_id_to_chains = {}
        for p in pt.get('paths', []):
            url = p.get('url')
            chain = p.get('chain')
            if not (url and chain and isinstance(chain, list)):
                continue
            norm = '/' + url.lstrip('/').rstrip('/')
            if norm not in url_to_chains:
                url_to_chains[norm] = []
            url_to_chains[norm].append(chain)
            try:
                pid = _compute_path_id(norm, chain)
                if pid not in path_id_to_chains:
                    path_id_to_chains[pid] = []
                path_id_to_chains[pid].append(chain)
            except Exception:
                pass
        _url_chain_cache[row['id']] = {
            'by_url': url_to_chains,        # list of chains (URL → 所有 chain)
            'by_path_id': path_id_to_chains, # list of chains (path_id → 所有 chain)
        }
    _chain_cache_loaded = True
    logger.debug(f'URL/path_id→Chain cache built: {len(_url_chain_cache)} sources')
    logger.debug(f'URL/path_id→Chain cache built: {len(_url_chain_cache)} sources')


def _scan_network_errors_from_log(started_at: str, finished_at: str) -> list:
    """扫描 app.log 中指定时间窗口内的网络错误，返回错误列表（不写数据库）。

    匹配关键词：ConnectTimeoutError / ConnectError / ConnectionError /
    NewConnectionError / Max retries exceeded / DNS / Network is unreachable
    """
    import re

    try:
        from src.core.logger import get_log_dir
        log_path = os.path.join(get_log_dir(), 'app.log')
        if not os.path.exists(log_path):
            return []
    except Exception:
        log_path = '/tmp/app.log'
        if not os.path.exists(log_path):
            return []

    # 解析时间窗口
    try:
        start_dt = datetime.fromisoformat(started_at)
        end_dt = datetime.fromisoformat(finished_at)
    except Exception:
        return []

    errors = []
    # 网络错误关键词模式（从 nsfocus.py 的检测逻辑保持一致）
    NET_ERROR_PATTERNS = (
        'ConnectTimeoutError', 'ConnectError', 'ConnectionError',
        'NewConnectionError', 'Max retries exceeded',
        'Connection to', 'timed out', 'DNS', 'Network is unreachable',
    )

    # 日志格式：2026-06-12 14:30:00 [INFO] scheduler: Quick WAF: /update/xxx ...
    TS_FMT = '%Y-%m-%d %H:%M:%S'
    log_ts_re = re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})')

    try:
        with open(log_path, encoding='utf-8', errors='replace') as f:
            for line in f:
                line_dt = None  # init for lines without timestamp prefix
                m = log_ts_re.match(line)
                if m:
                    try:
                        line_dt = datetime.strptime(m.group(1), TS_FMT)
                    except ValueError:
                        continue
                    if not (start_dt <= line_dt <= end_dt):
                        continue

                # 时间窗口内，检测网络错误关键词
                if any(pat in line for pat in NET_ERROR_PATTERNS):
                    # 日志格式：... Quick{product}:{url}: HTTPSConnectionPool...
                    # 产品名可能紧跟Quick无空格（如中文名），URL可能为 //host/path 或 /update/...
                    # 找 HTTPSConnectionPool 作为错误起始，解析其前后的 product 和 url
                    err_start = line.find('HTTPSConnectionPool')
                    err_msg = line[err_start:err_start+150] if err_start != -1 else line.strip()[-100:]

                    q = line.find('Quick')  # 无空格，因为中文产品名紧跟Quick
                    if q != -1:
                        after_quick = line[q+5:]  # 跳过 'Quick'
                        err_marker = re.search(r':\s*HTTPSConnectionPool', after_quick)
                        before_err = after_quick[:err_marker.start()] if err_marker else after_quick
                        url_m = re.search(r'(//[^\s]+|/\S*)', before_err)
                        url = url_m.group(1) if url_m else ''
                        if url_m:
                            product = before_err[:url_m.start()].strip().rstrip(':')
                        else:
                            product = before_err.strip()
                    else:
                        product = 'unknown'
                        url = ''

                    errors.append({
                        'product_name': product,
                        'url': url,
                        'error_msg': err_msg[:150],
                        'error_time': line_dt.isoformat() if line_dt else '',  # CST 实际发生时间,避免告警延迟 8h 后看不出真凶
                    })
    except Exception as e:
        logger.debug(f'_scan_network_errors_from_log: {e}')

    return errors


def _get_chain(source_id: int, source_url: str, path_id: str = None) -> list:
    """从缓存反查 snapshot 的完整 chain 路径。

    返回 list of chains(URL 去重下多 chain 共享时,所有 chain 都返回):
      - path_id 精确匹配:同 URL 多 chain 共享 path_id,返回匹配 path_id 的所有 chain
        (URL-only path_id 实际只取第一条 — 但 detector 现在用 snap.ver/pkg 二次精确)
      - URL fallback:返回该 URL 对应的所有 chain 列表

    返回 list of chain 列表(每个 chain 是 list of str),detector 对任一 chain
    做 _chain_matches 判定。

    返回 [] 找不到。
    """
    if not _chain_cache_loaded:
        _build_url_chain_cache()
    cache = _url_chain_cache.get(source_id, {})
    if not isinstance(cache, dict):
        cache = {'by_url': cache, 'by_path_id': {}}
    # 1) path_id 精确匹配(URL-only,同 URL 多 chain 同 path_id → 返回所有 chain list)
    if path_id:
        by_path = cache.get('by_path_id') or {}
        chs = by_path.get(path_id)
        if chs:
            # chs 是 list of chains,直接返回
            return chs if isinstance(chs, list) else [chs]
    # 2) URL fallback — 2026-08-08: 返回该 URL 对应的所有 chain 列表
    by_url = cache.get('by_url') or {}
    import re as _re
    m = _re.match(r'^https?://[^/]+(.*)', source_url or '')
    rel_path = '/' + m.group(1).lstrip('/').rstrip('/') if m else ('/' + source_url.lstrip('/').rstrip('/') if source_url else '/')
    chains_list = by_url.get(rel_path, [])
    return chains_list if isinstance(chains_list, list) else ([chains_list] if chains_list else [])


def invalidate_chain_cache():
    """供外部调用的缓存失效接口（产品管理修改路径后调用）。"""
    global _chain_cache_loaded
    _chain_cache_loaded = False
    _build_url_chain_cache()


def _get_setting(key: str, default: str) -> str:
    """Read setting from DB, fallback to env, fallback to default."""
    try:
        from src.models.database import query
        rows = query("SELECT value FROM system_settings WHERE key = ?", (key,))
        if rows:
            return rows[0]['value']
    except Exception:
        pass
    return os.getenv(f'MONITOR_{key.upper()}', default)


def _set_collection_running(mode: str):
    """Persist collection running state to DB. Non-blocking: gives up immediately on lock contention so the collector thread is never blocked."""
    import json
    from src.models.database import execute
    try:
        execute(
            "INSERT OR REPLACE INTO system_settings (key, value, updated_at) VALUES ('collection_running', ?, datetime('now'))",
            (json.dumps({"status": "1", "started_at": datetime.utcnow().isoformat(), "mode": mode}),)
        )
    except Exception as e:
        if 'locked' in str(e):
            logger.debug(f'_set_collection_running: skipped (DB locked), collection will proceed without DB flag')
        else:
            logger.warning(f'_set_collection_running: {e}')


def _clear_collection_running():
    """Clear collection running state from DB. Non-blocking: gives up immediately on lock contention."""
    import json
    from src.models.database import execute
    try:
        execute(
            "INSERT OR REPLACE INTO system_settings (key, value, updated_at) VALUES ('collection_running', ?, datetime('now'))",
            (json.dumps({"status": "0", "started_at": "", "mode": ""}),)
        )
    except Exception as e:
        if 'locked' in str(e):
            logger.debug(f'_clear_collection_running: skipped (DB locked)')
        else:
            logger.warning(f'_clear_collection_running: {e}')


# Record process start time for stale detection
_process_start_time = datetime.utcnow()


def _check_concurrent_stale() -> bool:
    """
    Check if a previous collection is still running (or crashed while running).
    Returns True if we should skip this trigger, False if safe to start.

    Persists state to DB so it survives process restarts.
    """
    from src.models.database import query
    import json
    rows = query("SELECT value FROM system_settings WHERE key = 'collection_running'")
    if not rows or not rows[0]['value']:
        return False

    try:
        data = json.loads(rows[0]['value'])
    except Exception:
        return False

    # data must be a dict with 'status' field; int/str/None is invalid
    if not isinstance(data, dict):
        return False

    if data.get('status') == '0':
        return False  # Idle, safe to start

    # status='1' means previous collection did not end normally
    started_str = data.get('started_at', '')
    if not started_str:
        return False

    try:
        started = datetime.fromisoformat(started_str)
    except Exception:
        return False

    # Defense-in-depth: if collection_running was set BEFORE current process started,
    # it is a leftover from a crashed predecessor — treat as stale regardless of elapsed time
    if started < _process_start_time:
        logger.warning(f'Previous collection started {started} '
                       f'before this process ({_process_start_time}), '
                       f'treating as stale, clearing and allowing this trigger')
        _clear_collection_running()
        return False

    elapsed_hours = (datetime.utcnow() - started).total_seconds() / 3600
    threshold = COLLECT_INTERVAL * 2  # 2x collection interval

    if elapsed_hours > threshold:
        logger.warning(f'Previous collection (mode={data["mode"]}) '
                       f'started {elapsed_hours:.1f}h ago (> {threshold}h threshold), '
                       f'treating as stale, clearing and allowing this trigger')
        _clear_collection_running()
        return False

    logger.info(f'Previous collection (mode={data["mode"]}) still running '
                f'({elapsed_hours:.1f}h < {threshold}h threshold), skipping trigger')
    return True  # Previous still running, skip


COLLECT_INTERVAL = int(_get_setting('collect_interval', '4'))
FULL_SCAN_INTERVAL = int(_get_setting('full_scan_interval', '24'))  # hours, default 1 day
HEALTH_URL = _get_setting('heartbeat_url', '/update/listBvsV6/v/bvssys')

_collector = NsfocusCollector()
_last_full_run: Optional[datetime] = None
_last_quick_run: Optional[datetime] = None  # 最近一次 quick cycle 完成时间(采集中时仍为上轮值)
_is_running = False
_startup_complete = False  # Set True after startup finishes to prevent premature job execution

# ── Progress state (for async collection) ────────────────────────

_progress = {
    'active': False,
    'mode': '',
    'phase': '',        # 'init' | 'collecting' | 'detecting' | 'notifying' | 'done'
    'current_product': '',
    'current_version': '',
    'products_done': 0,
    'products_total': 0,   # updated dynamically at run time from DB
    'items_collected': 0,
    'total_new': 0,
    'total_rollback': 0,
    'errors': [],
    'started_at': None,
    'finished_at': None,
    'duration_s': 0,
}
_progress_lock = threading.Lock()

_scheduler = None  # APScheduler instance, for runtime rescheduling
_last_heartbeat_run = None    # datetime of last heartbeat invocation
_last_heartbeat_success = None  # datetime of last heartbeat with ≥1 healthy session
_last_health_alert_at = None   # datetime of last health alert sent (avoid spam)
_start_time = None            # datetime of process start (for startup grace period)

# ── Package-type refresh progress (per-source) ──────────────────
_pkg_refresh_state = {
    'active': False,
    'source_id': None,
    'source_name': '',
    'phase': '',      # 'idle' | 'fetching_home' | 'fetching_ver' | 'done' | 'error'
    'log_lines': [],  # list of strings
    'started_at': None,
    'finished_at': None,
}
_pkg_refresh_lock = threading.Lock()


# ── Single product collection state (mirrors pkg_refresh pattern) ─────
# Shared between background thread (run_for_source) and HTTP polling endpoint.
# Phase: 'idle' | 'starting' | 'collecting' | 'detecting' | 'notifying' | 'done' | 'error' | 'skipped'
_single_product_state: dict = {
    'active': False,
    'source_id': None,
    'source_name': '',
    'phase': '',
    'log_lines': [],
    'items': 0,
    'duration_s': 0,
    'started_at': None,
    'finished_at': None,
}
_single_product_lock = threading.Lock()


def get_single_product_progress() -> dict:
    """Return current single product collection state (for HTTP polling)."""
    with _single_product_lock:
        return dict(_single_product_state)


def get_pkg_refresh_progress() -> dict:
    with _pkg_refresh_lock:
        return dict(_pkg_refresh_state)


def get_progress() -> dict:
    """Return current collection progress (thread-safe)."""
    with _progress_lock:
        return dict(_progress)


def get_status() -> dict:
    # Read intervals dynamically from DB (user may have changed via settings page)
    interval_hours = int(_get_setting('collect_interval', '4'))
    full_interval_hours = int(_get_setting('full_scan_interval', '24'))

    # Compute next mode
    next_mode = 'full' if is_full_scan_due() else 'quick'
    # 进程刚重启时内存态为空，回落到 system_settings 里持久化的完成时间，
    # 否则仪表盘和 /api/metrics 在首轮采集结束前一直显示「从未采集」
    last_full = _last_full_run or _load_last_full_scan()
    last_quick = _last_quick_run or _load_last_quick_scan()
    # Compute next full scan time
    next_full = None
    if last_full:
        next_full = (last_full + timedelta(hours=full_interval_hours)).isoformat()

    return {
        'last_full_run': last_full.isoformat() if last_full else None,
        'last_quick_run': last_quick.isoformat() if last_quick else None,
        'last_run': (last_quick or last_full).isoformat() if (last_quick or last_full) else None,
        'is_running': _is_running and _progress.get('active', False),  # True only when collection is actually in progress
        'current_mode': _progress.get('mode', ''),
        'interval_hours': interval_hours,
        'full_scan_interval_hours': full_interval_hours,
        'next_mode': next_mode,
        'next_full_scan': next_full,
        'enabled': _get_setting('scheduler_enabled', '1') == '1',
    }


def get_job_status() -> list:
    """Return scheduled jobs with their next run (for /api/metrics).

    Empty list when the scheduler is not running (e.g. under pytest or
    before start_scheduler()).
    """
    if not _scheduler:
        return []
    now = datetime.utcnow()
    jobs = []
    for job in _scheduler.get_jobs():
        nrt = getattr(job, 'next_run_time', None)
        if nrt is None:
            continue
        nrt_utc = nrt.astimezone(timezone.utc).replace(tzinfo=None) if nrt.tzinfo else nrt
        jobs.append({
            'id': job.id,
            'next_run': nrt_utc.isoformat() + 'Z',
            'seconds_until': round((nrt_utc - now).total_seconds()),
        })
    jobs.sort(key=lambda j: j['seconds_until'])
    return jobs


def _mark_session_polluted(sess: dict, reason: str):
    """Mark a collect session as polluted after a /update/upLic traversal and notify."""
    try:
        update_status(sess['id'], '污染')
        update_heartbeat(sess['id'], '污染')
        log_heartbeat(sess['id'], '污染', error_msg=reason,
                      purpose=sess.get('purpose', 'collect'),
                      collect_mode=sess.get('collect_mode', ''))
    except Exception as e:
        logger.warning(f'Session {sess["id"]} DB 更新失败（采集 upLic 污染）: {e}')
    logger.warning(f'Session {sess["id"]} 污染: {reason}')
    from src.core.event_handler import emit_session_error
    emit_session_error(
        username=sess.get('username', ''),
        product_name=sess.get('product_name', ''),
        reason=f'Session 污染（采集跳转 /update/upLic）: {reason}',
    )


# 预检网络错误重试：30s → 90s → 270s；过期/污染不重试。
PREFLIGHT_RETRY_DELAYS = (30, 90, 270)


def _preflight_with_retry(health_url: str) -> tuple:
    """采集前预检；仅 'error'（网络/HTTP）重试，返回 (status, reason, ms, attempts)。"""
    total = len(PREFLIGHT_RETRY_DELAYS) + 1
    for attempt in range(1, total + 1):
        started = time.monotonic()
        status, reason = _collector.check_session_status(health_url)
        latency_ms = int((time.monotonic() - started) * 1000)
        if status != 'error' or attempt == total:
            return status, reason, latency_ms, attempt
        delay = PREFLIGHT_RETRY_DELAYS[attempt - 1]
        logger.warning('Pre-flight 网络错误（%s），%ds 后重试 %d/%d',
                       reason, delay, attempt, total - 1)
        time.sleep(delay)
    return 'error', '', 0, total


def run_now(mode: str = 'delta', progress_callback=None) -> dict:
    """Execute a collection+detection+notification cycle.

    Args:
        mode: 'delta' (fast, list pages only) or 'full' (deep traversal)
        progress_callback: optional callable(phase, detail) for progress updates
    """
    global _last_full_run, _last_quick_run, _is_running, _progress

    # Prevent concurrent collection across process restarts
    if mode in ('quick', 'delta', 'full'):
        if _check_concurrent_stale():
            return {'status': 'skipped', 'reason': 'Previous collection still running'}

    if _is_running:
        return {'status': 'skipped', 'reason': 'Already running (memory)'}

    _is_running = True
    logger.info(f'Collection starting: mode={mode}')
    start = time.time()

    # Initialize progress
    with _progress_lock:
        _progress.update({
            'active': True, 'mode': mode, 'phase': 'init',
            'current_product': '', 'current_version': '',
            'products_done': 0, 'products_total': len(_collector_products()),
            'zero_items': [],  # 0 items 产品诊断列表: [{name, changed_urls, stable_urls}]
            'items_collected': 0, 'total_new': 0, 'total_rollback': 0,
            'errors': [], 'started_at': datetime.utcnow().isoformat(),
            'finished_at': None, 'duration_s': 0, 'is_single': False,
        })

    def _emit(phase: str, product: str = '', version: str = '', items: int = 0):
        with _progress_lock:
            _progress['phase'] = phase
            if product:
                _progress['current_product'] = product
            if version:
                _progress['current_version'] = version
            if items:
                _progress['items_collected'] += items
        if progress_callback:
            try:
                progress_callback(phase, {
                    'product': product, 'version': version,
                    'items': items, 'products_done': _progress['products_done'],
                    'products_total': len(_collector_products()),
                })
            except Exception:
                pass

    summary = {
        'status': 'ok', 'mode': mode,
        'started_at': datetime.utcnow().isoformat(),
        'finished_at': None,  # Set on every completion path (L519, L640, L654) and used by L521/L641/L663
        'products': {},
        'products_total': len(_collector_products()),  # 实际访问过的产品数 (=active 总数)
        'zero_items': [],  # 0 items 产品诊断列表: [{name, changed_urls, stable_count}]
        'total_new': 0, 'total_rollback': 0, 'total_notified': 0,
        'errors': [],
    }

    try:
        # 0. Rebuild HTTP sessions so context cookies picked up in a previous
        # cycle (e.g. vendor VM/license mode) cannot leak into this one.
        _collector.reset_session()

        # 1. Pre-flight-validate ALL active sessions (both discover and collect).
        # All sessions get their heartbeat updated regardless of purpose.
        # Collection MUST use a collect-purpose session.
        all_sessions = get_active_sessions()
        collect_sessions = get_active_collect_sessions()
        if not all_sessions:
            summary['status'] = 'error'
            summary['errors'].append('No active sessions')
            logger.warning('Collection aborted: no active sessions')
            with _progress_lock:
                _progress['active'] = False
                _progress['phase'] = 'error'
                _progress['errors'].append('No active sessions')
                _progress['current_product'] = ''
                _progress['current_version'] = ''
            return summary

        valid_session = None
        for sess in all_sessions:
            _collector._set_cookie(sess['cookie_value'])
            is_collect = sess['purpose'] == 'collect'
            purpose_tag = 'collect' if is_collect else 'discover'
            # 2026-08-25: 采集前预检,跟主动心跳用同一套污染检测逻辑(downloadsVm/id)
            # 2026-11-28: 网络错误与真过期分开处理，网络错误按 30/90/270s 重试。
            preflight_ok, preflight_reason, preflight_ms, preflight_attempts = _preflight_with_retry(
                _get_setting('heartbeat_url', '/update/listBvsV6/v/bvssys'))
            if preflight_ok == 'ok':
                update_status(sess['id'], 'active')
                update_heartbeat(sess['id'], '正常')
                log_heartbeat(sess['id'], '正常', latency_ms=preflight_ms,
                              error_msg=f'pre-flight OK ({purpose_tag})',
                              purpose=sess['purpose'], collect_mode=sess.get('collect_mode', ''))
                if is_collect and valid_session is None:
                    valid_session = sess
                    logger.info(f'Pre-flight passed: session {sess["id"]} (collect/{sess.get("collect_mode","standard")})')
            elif preflight_ok == '污染':
                # session 被虚拟化上下文污染,跟心跳路径的处理一致
                logger.warning(f'Session {sess["id"]} ({purpose_tag}) pre-flight: 污染检测到 (downloadsVm/id)')
                try:
                    update_status(sess['id'], '污染')
                    update_heartbeat(sess['id'], '污染')
                    log_heartbeat(sess['id'], '污染', latency_ms=preflight_ms,
                                  error_msg=f'pre-flight 污染: {preflight_reason}',
                                  purpose=sess['purpose'], collect_mode=sess.get('collect_mode', ''))
                except Exception as ex:
                    logger.warning(f'Session {sess["id"]} DB 更新失败（预检污染）: {ex}')
                from src.core.event_handler import emit_session_error
                emit_session_error(
                    username=sess.get('username', ''),
                    product_name=sess.get('product_name', ''),
                    reason='Session 污染（预检:响应 body 含 downloadsVm/id,上下文被 upLic/Vm 格式污染）'
                )
            elif preflight_ok == 'expired':
                # 只有明确被重定向到登录页才标记过期
                logger.warning(f'Session {sess["id"]} ({purpose_tag}) pre-flight expired: {preflight_reason}')
                update_status(sess['id'], 'expired')
                update_heartbeat(sess['id'], '过期')
                log_heartbeat(sess['id'], '过期', latency_ms=preflight_ms,
                              error_msg=f'pre-flight 失效: {preflight_reason}',
                              purpose=sess['purpose'], collect_mode=sess.get('collect_mode', ''))
                from src.core.event_handler import emit_session_expired
                emit_session_expired(
                    session_id=sess['id'],
                    purpose=sess['purpose'],
                    collect_mode=sess.get('collect_mode', ''),
                    reason=f'预检失效（{preflight_reason}）',
                    source='pre-flight'
                )
            else:
                # 'error'：网络超时/HTTP 异常，重试后仍失败。保留原 Session 状态，
                # 不标记过期、不发过期事件；记录「错误」便于区分真失效。
                logger.warning('Session %s (%s) pre-flight 网络错误（%s），已尝试 %d 次，保留原状态',
                               sess['id'], purpose_tag, preflight_reason, preflight_attempts)
                try:
                    update_heartbeat(sess['id'], '错误')
                    log_heartbeat(sess['id'], '错误', latency_ms=preflight_ms,
                                  error_msg=f'pre-flight 网络错误: {preflight_reason}'
                                            f'（已尝试 {preflight_attempts} 次）',
                                  purpose=sess['purpose'], collect_mode=sess.get('collect_mode', ''))
                except Exception as ex:
                    logger.warning(f'Session {sess["id"]} DB 更新失败（预检网络错误）: {ex}')
                from src.core.event_handler import emit_session_error
                emit_session_error(
                    username=sess.get('username', ''),
                    product_name=sess.get('product_name', ''),
                    reason=f'预检网络错误（重试 {preflight_attempts - 1} 次后仍失败）: {preflight_reason}'
                )

        if valid_session is None:
            summary['status'] = 'error'
            summary['errors'].append('No session passed pre-flight — collection aborted')
            with _progress_lock:
                _progress['active'] = False
                _progress['phase'] = 'error'
                _progress['errors'].append('No session passed pre-flight — collection aborted')
                _progress['current_product'] = ''
                _progress['current_version'] = ''
            return summary

        # Use the first valid collect session
        cookie = valid_session['cookie_value']
        _collector._set_cookie(cookie)

        # 2. Ensure content sources exist in DB (bootstrap from PRODUCTS for backward compat)
        existing_sources = {s['name']: s for s in list_content_sources('nsfocus')}
        for name, entry_url in _collector_products().items():
            if name not in existing_sources:
                upsert_source(name, 'nsfocus', entry_url, 'standard', category='security')
        existing_sources = {s['name']: s for s in list_content_sources('nsfocus')}

        # 3. Collect
        _emit('collecting')
        all_items = []
        zero_hashes_by_name: dict = {}  # 默认空,full 模式不填充

        cycle_withdrawn_by_src: dict = {}  # source_id -> [snap_dict, ...]

        try:
            if mode == 'quick':
                all_items, zero_hashes_by_name, cycle_withdrawn_by_src = _collect_quick(existing_sources, cookie, _emit)
            elif mode == 'delta':
                # Legacy: redirect delta to quick
                all_items, zero_hashes_by_name, cycle_withdrawn_by_src = _collect_quick(existing_sources, cookie, _emit)
            else:
                all_items, cycle_withdrawn_by_src = _collect_full(existing_sources, list(collect_sessions.values()), cookie, _emit)
        except RedirectToLicenseError as e:
            _mark_session_polluted(valid_session, str(e))
            raise

        # 进度只统计已启用产品：existing_sources 含已停用源，而采集循环只遍历
        # _collector_products()，用全量 source 数会让进度出现 83/79 这种倒挂
        enabled_names = set(_collector_products())
        with _progress_lock:
            _progress['products_done'] = sum(1 for n in existing_sources if n in enabled_names)

        if not all_items:
            _merge_progress_errors(summary)
            summary['status'] = 'warning' if summary['errors'] else 'ok'
            summary['duration_s'] = int(time.time() - start)
            if mode == 'full':
                _last_full_run = datetime.utcnow()
                _save_last_full_scan()
            elif mode in ('quick', 'delta'):
                _last_quick_run = datetime.utcnow()
                _save_last_quick_scan()
            with _progress_lock:
                _progress['active'] = False
                _progress['phase'] = 'done'
                _progress['current_product'] = ''  # 2026-08-22: 清掉避免banner残留
                _progress['current_version'] = ''
                _progress['duration_s'] = summary['duration_s']
                _progress['finished_at'] = datetime.utcnow().isoformat()
            # 发送采集完成通知（即使无新包）
            summary['finished_at'] = datetime.utcnow().isoformat()
            # 扫描 app.log 中的网络错误，汇总通知
            net_errors = _scan_network_errors_from_log(summary['started_at'], summary.get('finished_at') or summary['started_at'])
            if net_errors:
                from src.core.event_handler import emit_network_error
                emit_network_error(net_errors)
            from src.core.event_handler import emit_collection_summary
            emit_collection_summary(summary, mode)
            return summary

        # 4. Run detection per source
        _emit('detecting')
        for name, src in existing_sources.items():
            src_items = [it for it in all_items if it.source_id == src['id']]
            if not src_items:
                continue

            # ── Capture "before" state for change logging ──────────────
            from src.models.database import query as _db_q
            before_snaps = _db_q(
                """SELECT id, file_name, md5_hash FROM snapshots
                   WHERE source_id=? AND status = 'active'""",
                (src['id'],)
            )
            before_files = {s['file_name'] for s in before_snaps}
            before_by_fname = {s['file_name']: s['md5_hash'] for s in before_snaps}

            result = run_detection(src['id'], src_items,
                                  seen_ids={s['id'] for s in before_snaps},
                                  withdrawn_items=cycle_withdrawn_by_src.get(src['id']))
            push_items = result.new_chain_items or result.new_items
            summary['total_new'] += len(result.new_items)
            summary['total_rollback'] += len(result.rollback_items)
            summary['products'][name] = summary['products'].get(name, {})
            # 2026-08-21: products[name]['new'] 统计物理包数,不统计 chain 事件数。
            # 同一物理文件 + 多 chain(例如 WAF V6.0.9 共享 URL)→ 1 个新文件而非 N 个。
            summary['products'][name]['new'] = len(result.new_items)
            by_type = {}
            for sid, snap, chain in push_items:
                # 2026-08-08: 用 chain 派生 pkg_type,不读 snap 行
                pt = (chain[-1] if chain else resolve_chain_pkg(snap)) or 'other'
                # 同一 snap 在同一 chain 末项下不应重复累加(detector 已经去重),
                # 但用 dict-from-set 做一次保险
                by_type.setdefault(pt, set()).add(sid)
            summary['products'][name]['by_type'] = {
                k: len(v) for k, v in by_type.items()
            }

            # ── Detailed Chinese logging ──────────────────────────────
            after_files = before_files.copy()
            new_files = []
            for sid, snap, _chain in push_items:
                fname = snap.get('file_name', '')
                after_files.add(fname)
                new_files.append(fname)
            gone_files = sorted(before_files - after_files)

            # Summary line per product
            total_items = len(src_items)
            new_count = len(result.new_items)
            roll_count = len(result.rollback_items)
            if new_count > 0 or roll_count > 0:
                logger.info(f'【{name}】采集完成：本次提取 {total_items} 个文件 | 新增 {new_count} | 回滚 {roll_count}')
                if new_files:
                    new_detail = ', '.join(sorted(new_files)[:15])
                    if len(new_files) > 15:
                        new_detail += f' ...（共{len(new_files)}个）'
                    logger.info(f'  新增文件：{new_detail}')
                if gone_files:
                    gone_detail = ', '.join(gone_files[:15])
                    if len(gone_files) > 15:
                        gone_detail += f' ...（共{len(gone_files)}个）'
                    logger.warning(f'  消失文件（可能被回滚）：{gone_detail}')
            else:
                logger.info(f'【{name}】采集完成：{total_items} 个文件，无变化')
            # ── end detailed logging ──────────────────────────────────

            with _progress_lock:
                _progress['total_new'] = summary['total_new']
                _progress['total_rollback'] = summary['total_rollback']

            # 5. Route notifications for new items
            if push_items:
                _emit('notifying', product=name)
                rules = get_enabled_rules()
                for rule in rules:
                    matched = get_new_for_subscription(rule, push_items)
                    for sid, snap, matched_chain in matched:
                        route_notifications(sid, rule['id'], user_chain=matched_chain)

            # 6. Handle rollbacks (only for rules with notify_rollback enabled)
            for sid, snap in result.rollback_items:
                rules = get_enabled_rules()
                for rule in rules:
                    if not rule.get('notify_rollback', 1):
                        continue
                    # 过滤订阅条件：回滚也要符合规则的 filter_conditions
                    matched = get_new_for_subscription(rule, [(sid, snap)])
                    if not matched:
                        continue
                    # 2026-08-21: 同一物理 snap + 规则可能匹配多个 chain
                    # (subtree root in WAF 顶层 → chain-A WAF V6.0.9 + chain-B 海光 V6.0.9 都匹配)。
                    # 循环每条匹配事件,各自发一份回滚 (user_chain 区分)。
                    for _matched_sid, _matched_snap, matched_chain in matched:
                        route_notifications(
                            sid,
                            rule['id'],
                            is_rollback=True,
                            user_chain=matched_chain,
                        )

        # 7. Process delayed queue
        process_delayed_queue()

        # 7b. 0-items 诊断:对比 url→hash 与 DB 中上次记录,只 UPDATE 实际变化的
        # 仅 quick 模式有意义(其他模式 zero_hashes_by_name 为空 dict)
        if zero_hashes_by_name:
            _build_zero_items_diag(summary, existing_sources, zero_hashes_by_name)

        _merge_progress_errors(summary)
        summary['duration_s'] = int(time.time() - start)
        summary['finished_at'] = datetime.utcnow().isoformat()
        if mode == 'full':
            _last_full_run = datetime.utcnow()
            _save_last_full_scan()
            _check_package_types_fresh(existing_sources, cookie, _emit)
        elif mode in ('quick', 'delta'):
            _last_quick_run = datetime.utcnow()
            _save_last_quick_scan()

        # WAL checkpoint removed — was failing silently with TRUNCATE (requires exclusive lock).
        # Replaced by a daemon thread doing PASSIVE checkpoint every 5 minutes (no lock needed).
        # See: docs/database-is-locked-analysis.md
        from src.notifiers.router import _emit_push_summary
        summary['push_summaries'] = _emit_push_summary()

        logger.info(f'Cycle complete ({mode}): {summary["total_new"]} new, '
                    f'{summary["total_rollback"]} rollbacks, {summary["duration_s"]}s')

        with _progress_lock:
            _progress['active'] = False
            _progress['phase'] = 'done'
            _progress['current_product'] = ''  # 2026-08-22: 清掉避免banner残留
            _progress['current_version'] = ''
            _progress['duration_s'] = summary['duration_s']
            _progress['finished_at'] = datetime.utcnow().isoformat()
        _progress['total_new'] = summary['total_new']
        _progress['total_rollback'] = summary['total_rollback']

        # Emit collection summary event
        from src.core.event_handler import emit_collection_summary, emit_network_error
        net_errors = _scan_network_errors_from_log(summary['started_at'], summary.get('finished_at') or summary['started_at'])
        if net_errors:
            emit_network_error(net_errors)
        emit_collection_summary(summary, mode)

        return summary

    except Exception as e:
        import traceback
        logger.error(f'Collection failed: {e}\n{traceback.format_exc()} [EVT:collection_failed]')
        try:
            from src.core.event_reporter import report_log_event
            report_log_event(
                'app.log', '采集错误', 'collection failed',
                context=f'Collection failed: {e}',
                source='scheduler.run_collection')
        except Exception:
            pass
        summary['status'] = 'error'
        summary['errors'].append(str(e)[:200])
        _merge_progress_errors(summary)
        summary['duration_s'] = int(time.time() - start)
        summary['finished_at'] = datetime.utcnow().isoformat()
        with _progress_lock:
            _progress['active'] = False
            _progress['phase'] = 'error'
            _progress['current_product'] = ''
            _progress['current_version'] = ''
            _progress['errors'].append(str(e)[:200])
            _progress['duration_s'] = summary['duration_s']
            _progress['finished_at'] = datetime.utcnow().isoformat()
        # 发送采集失败通知
        from src.core.event_handler import emit_collection_summary, emit_network_error
        net_errors = _scan_network_errors_from_log(summary['started_at'], summary.get('finished_at') or summary['started_at'])
        if net_errors:
            emit_network_error(net_errors)
        # 异常中断也要把已发生的推送汇总出去并清空累加器,
        # 否则旧条目会混进下一轮(带几小时前的时间戳)
        try:
            from src.notifiers.router import _emit_push_summary
            summary['push_summaries'] = _emit_push_summary()
        except Exception as se:
            logger.warning(f'Failed to emit partial push summary: {se}')
        emit_collection_summary(summary, mode)
        return summary

    finally:
        _is_running = False
        try:
            _clear_collection_running()
        except Exception as e:
            logger.warning(f'Failed to clear collection_running in finally block: {e}')


def _stats_snapshot(stats: dict) -> tuple:
    return (
        stats.get('fetches', 0),
        stats.get('in_product_hits', 0),
        stats.get('cross_sid_hits', 0),
        stats.get('url_failures', 0),
    )


def _url_failure_detail(stats: dict, before: tuple) -> str:
    """URL 大量失败时返回聚合说明，单条超时不重复上报。

    只有真正影响数据完整性的情况才算失败：本轮一个页面都没成功，或失败
    URL 不少于成功页面。失败行本身已由 collector 逐条 warning，这里只补
    一条进入采集汇总，避免 errors_count=0 把不完整快照当成成功。
    """
    pages = (
        (stats.get('fetches', 0) - before[0])
        + (stats.get('in_product_hits', 0) - before[1])
        + (stats.get('cross_sid_hits', 0) - before[2])
    )
    failures = stats.get('url_failures', 0) - before[3]
    if failures and (pages == 0 or failures >= pages):
        return f'{failures} 个 URL 请求失败（本轮成功 {pages} 个页面）'
    return ''


def _merge_progress_errors(summary: dict) -> None:
    """把产品级/聚合失败从 _progress 并入采集汇总，汇总才能反映不完整采集。"""
    with _progress_lock:
        progress_errors = list(_progress.get('errors') or [])
    for err in progress_errors:
        if err not in summary['errors']:
            summary['errors'].append(err)


def _collect_quick(existing_sources: dict, cookie: str, emit) -> list:
    """Quick collection: revisit known snapshot URLs, only GET changed pages.

    Uses collector._collect_quick which does HEAD/page-hash checks on known detail pages.
    Falls back gracefully if no known URLs exist (new installation).
    Keeps the package-level dedup from delta mode as safety net.
    """
    _collector._set_cookie(cookie)

    # Note: No dedup safety net here — save_snapshot's 5-tuple unique key
    # (source_id, product_name, version_branch, package_type, md5_hash) handles
    # INSERT-or-UPDATE naturally, so re-feeding items that already exist in DB
    # is a no-op UPDATE (last_seen_at refresh). The previous dedup safety net
    # used (product_name, file_name, md5_hash) without version_branch, which
    # caused all chains sharing a single NSFocus URL (e.g. UTS /wcl_V2.0R00F06
    # shared by 7 chains) to be filtered out after the first chain wrote its row.

    all_items = []
    products = list(_collector_products().items())
    done = 0
    touched_source_ids = []  # batch: collect all touched source_ids for single SQL
    zero_hashes_by_name: dict = {}  # name -> {url: hash}  0 items 诊断
    # Cross-product (and cross-chain) URL dedup cache: shared by all products
    # in this cycle. Filled lazily by NsfocusCollector._collect_quick on the
    # first fetch per URL; subsequent hits (same product's later chain, or any
    # other product) skip fetch+parse+old_snaps SQL entirely.
    shared_url_cache: dict = {}
    # Parallel dict tracking which source_id first wrote each URL into
    # shared_url_cache. Used by _collect_quick to classify cache hits as
    # in-product (same sid) vs cross-sid (different sid) — the latter is the
    # new value added by the shared_url_cache patch.
    shared_url_sids: dict = {}

    cycle_stats = {'fetches': 0, 'in_product_hits': 0, 'cross_sid_hits': 0,
                   'urls_total': 0, 'url_failures': 0}

    # 2026-07-22 改动 3: 撤回通知 — 每个 sid 收集本次 cycle 被标 withdrawn 的行
    # 收集在 product 循环外,detector 再按 source_id 分发
    cycle_withdrawn_by_src: dict = {}  # source_id -> [snap_dict, ...]

    for name, url in products:
        done += 1
        emit('collecting', product=name)
        if name not in existing_sources:
            continue
        src = existing_sources[name]
        before_stats = _stats_snapshot(cycle_stats)
        try:
            # Quick mode: HEAD-check known URLs, GET only changed pages
            # 2026-07-22 改动 3: out_withdrawn 传给 collector 收集撤回行
            per_src_withdrawn: list = []
            items, zhash = _collector._collect_quick(
                src['id'], name,
                shared_url_cache=shared_url_cache,
                shared_url_sids=shared_url_sids,
                shared_stats=cycle_stats,
                out_withdrawn=per_src_withdrawn)
            all_items.extend(items)
            if per_src_withdrawn:
                cycle_withdrawn_by_src.setdefault(src['id'], []).extend(per_src_withdrawn)
            failure_detail = _url_failure_detail(cycle_stats, before_stats)
            if failure_detail:
                logger.warning(f'Quick {name}: {failure_detail}')
                with _progress_lock:
                    _progress['errors'].append(f'{name}: {failure_detail}')
            if items:
                logger.info(f'Quick: {name} extracted {len(items)} items')
            elif zhash:
                zero_hashes_by_name[name] = zhash
            emit('collecting', product=name, items=len(items))
            update_source_health(src['id'], 'ok', datetime.utcnow().isoformat())
            # Bump last_seen_at for unchanged packages too (reflects collection ran)
            touched_source_ids.append(src['id'])

        except RedirectToLicenseError:
            # Session 已被服务端切到 VM/License 模式,继续采其它产品只会扩大污染。
            # 直接冒泡到 run_now,由上层标记 session 并中止本轮。
            raise
        except SessionExpiredError:
            logger.error(f'Quick {name}: Session expired [EVT:quick_session_expired]')
            try:
                from src.core.event_reporter import report_log_event
                report_log_event(
                    'app.log', '认证错误', 'Session expired',
                    context=f'Quick {name}: Session expired',
                    source='scheduler.quick_collect')
            except Exception:
                pass
            emit('collecting', product=name, version='SESSION EXPIRED')
            _progress['errors'].append(f'{name}: Session expired')
        except Exception as e:
            logger.error(f'Quick {name}: {e}')
            _progress['errors'].append(f'{name}: {str(e)[:100]}')

        _progress['products_done'] = done

    # Cycle cache summary — fetches vs hits (in-product vs cross-sid).
    # Logged at INFO so it's visible in service_error.log without enabling debug.
    logger.info(f'[cache] cycle summary: fetches={cycle_stats["fetches"]}, '
                f'in_product_hits={cycle_stats["in_product_hits"]}, '
                f'cross_sid_hits={cycle_stats["cross_sid_hits"]}, '
                f'unique_urls={len(shared_url_cache)}')

    # Batch update: single SQL for all sources (minimizes SQLite lock contention)
    if touched_source_ids:
        from src.models.snapshot import touch_active_snapshots
        touch_active_snapshots(touched_source_ids)

    return all_items, zero_hashes_by_name, cycle_withdrawn_by_src


def _collect_full(existing_sources: dict, sessions: list, cookie: str, emit) -> list:
    """Full collection: for each source, directly GET all known final-page URLs.

    Uses package_type_discovered.paths as URL source (same as _collect_quick).
    No recursive traversal needed — paths already contain all final-page URLs.
    Session fallback: on SessionExpiredError, try next available session.
    """
    all_items = []
    products = list(_collector_products().items())
    done = 0
    touched_source_ids = []  # batch: collect all touched source_ids for single SQL
    # _collect_full delegates to _collect_quick — share the same cross-product cache.
    shared_url_cache: dict = {}
    shared_url_sids: dict = {}
    cycle_stats = {'fetches': 0, 'in_product_hits': 0, 'cross_sid_hits': 0,
                   'urls_total': 0, 'url_failures': 0}
    cycle_withdrawn_by_src: dict = {}  # source_id -> [snap_dict, ...]

    for name, url in products:
        done += 1
        emit('collecting', product=name)
        if name not in existing_sources:
            continue
        src = existing_sources[name]
        current_cookie = cookie
        session_idx = 0
        before_stats = _stats_snapshot(cycle_stats)
        # Try each session in order on SessionExpiredError
        while session_idx < len(sessions):
            try:
                # 2026-07-22 改动 3: full mode 也支持撤回通知
                per_src_withdrawn: list = []
                items = _collector._collect_quick(
                    src['id'], name,
                    shared_url_cache=shared_url_cache,
                    shared_url_sids=shared_url_sids,
                    shared_stats=cycle_stats,
                    out_withdrawn=per_src_withdrawn)
                all_items.extend(items)
                if per_src_withdrawn:
                    cycle_withdrawn_by_src.setdefault(src['id'], []).extend(per_src_withdrawn)
                failure_detail = _url_failure_detail(cycle_stats, before_stats)
                if failure_detail:
                    logger.warning(f'Full {name}: {failure_detail}')
                    with _progress_lock:
                        _progress['errors'].append(f'{name}: {failure_detail}')
                emit('collecting', product=name, items=len(items))
                update_source_health(src['id'], 'ok', datetime.utcnow().isoformat())
                touched_source_ids.append(src['id'])
                break  # success, move to next product
            except RedirectToLicenseError:
                # 换 session 也没用——污染的是 session 本身,继续尝试会污染备选。
                raise
            except SessionExpiredError:
                session_idx += 1
                if session_idx < len(sessions):
                    current_cookie = sessions[session_idx]['cookie_value']
                    _collector._set_cookie(current_cookie)
                    # 切到备份 session 属正常降级，不产生告警事件
                    logger.warning(f'Full [{name}]: session expired, trying backup session [EVT:session_failover]')
                else:
                    update_status(sessions[0]['id'], 'expired')
                    logger.error(f'Full [{name}]: all sessions expired [EVT:all_sessions_expired]')
                    try:
                        from src.core.event_reporter import report_log_event
                        report_log_event(
                            'app.log', '认证错误', 'Session expired',
                            context=f'Full [{name}]: all sessions expired',
                            source='scheduler.full_collect')
                    except Exception:
                        pass
                    _progress['errors'].append(f'{name}: all sessions expired')
                    emit('collecting', product=name, version='ALL SESSIONS EXPIRED')
                    break
            except Exception as e:
                logger.error(f'Full {name}: {e}')
                _progress['errors'].append(f'{name}: {str(e)[:100]}')
                update_source_health(src['id'], 'error')
                break

        _progress['products_done'] = done

    # Batch update: single SQL for all sources (minimizes SQLite lock contention)
    if touched_source_ids:
        from src.models.snapshot import touch_active_snapshots
        touch_active_snapshots(touched_source_ids)

    return all_items, cycle_withdrawn_by_src


def run_for_source(source_id: int, mode: str = 'quick', progress_callback=None) -> dict:
    """手动按产品采集 — 对单一 source 跑 quick 采集+检测+推送.

    与 run_now() 区别: 只跑一个 source_id, 不遍历所有产品.
    与全局采集互斥 (共用 _is_running lock).
    mode: 仅 'quick' 支持 (full mode 已被显式禁用, 见 is_full_scan_due).

    进度通过 _single_product_state 全局状态发布,HTTP endpoint 暴露给前端轮询.
    """
    global _is_running

    # 全系统采集在跑 → skip, 让用户等
    if _is_running:
        return {'status': 'skipped', 'reason': 'global collection running'}

    # stale check (跟 run_now 一致)
    if _check_concurrent_stale():
        return {'status': 'skipped', 'reason': 'Previous collection still running'}

    from src.models.snapshot import get_source
    src = get_source(source_id)
    if not src:
        return {'status': 'error', 'reason': f'source_id {source_id} not found'}
    if not src.get('is_active'):
        return {'status': 'error', 'reason': 'source not active'}

    _is_running = True

    # ── 初始化进度状态 ──
    from datetime import datetime as _dt
    started_iso = _dt.utcnow().isoformat()
    with _single_product_lock:
        _single_product_state.update({
            'active': True, 'source_id': source_id, 'source_name': src['name'],
            'phase': 'starting', 'log_lines': [], 'items': 0, 'duration_s': 0,
            'started_at': started_iso, 'finished_at': None,
        })

    def _push_log(line: str):
        with _single_product_lock:
            _single_product_state['log_lines'].append(line)
            # Keep last 100 lines to avoid unbounded growth
            if len(_single_product_state['log_lines']) > 100:
                _single_product_state['log_lines'] = _single_product_state['log_lines'][-100:]

    def _set_phase(phase: str):
        with _single_product_lock:
            _single_product_state['phase'] = phase
        # 2026-08-22: 同时同步到全局 _progress,让 dashboard 的 banner / 进度条
        # 也能反映单产品采集。避免 banner 还显示上一次的残留数据(如 WAF)。
        # banner 显示 phase + (products_done/products_total):
        #   - starting → (0/4) [init 阶段]
        #   - collecting → (1/4)
        #   - detecting → (2/4)
        #   - notifying → (3/4)
        #   - done → (4/4)
        # 这样 banner 进度条跟单产品子阶段对齐,用户看到平滑的 25% → 50% → 75% → 100%。
        phase_step = {'starting': 0, 'collecting': 1, 'detecting': 2,
                      'notify': 3, 'notifying': 3, 'done': 4,
                      'error': 4, 'skipped': 4}
        with _progress_lock:
            _progress['phase'] = phase
            _progress['current_product'] = src['name']
            if phase == 'starting':
                _progress['active'] = True
                _progress['is_single'] = True
                _progress['source_id'] = source_id
                _progress['mode'] = mode
                _progress['products_done'] = 0
                _progress['products_total'] = 4
                _progress['items_collected'] = 0
                _progress['total_new'] = 0
                _progress['total_rollback'] = 0
                _progress['started_at'] = datetime.utcnow().isoformat()
                _progress['finished_at'] = None
            elif phase in ('collecting', 'detecting', 'notify', 'notifying'):
                _progress['products_done'] = phase_step.get(phase, _progress['products_done'])
                if _progress['products_total'] < 4:
                    _progress['products_total'] = 4
            elif phase == 'done':
                _progress['products_done'] = 4
                _progress['products_total'] = 4
                _progress['active'] = False
                _progress['finished_at'] = datetime.utcnow().isoformat()
            elif phase in ('error', 'skipped'):
                _progress['active'] = False

    logger.info(f'Single product collection starting: source_id={source_id} name={src["name"]} mode={mode}')
    _push_log(f'开始采集: {src["name"]} (source_id={source_id})')
    start = time.time()
    cycle_withdrawn_by_src: dict = {}

    try:
        # ── 拿 cookie ──
        collect_sessions = get_active_collect_sessions()
        if not collect_sessions:
            _set_phase('error')
            _push_log('❌ 无 active session cookie')
            return {'status': 'error', 'reason': 'no active session cookie'}

        valid_session = list(collect_sessions.values())[0]
        cookie = valid_session['cookie_value']
        # 重建 HTTP session,避免上一轮残留的上下文 cookie(如 VM/License 模式)干扰
        _collector.reset_session()
        _collector._set_cookie(cookie)
        _push_log(f'✓ session 已就绪')

        # ── 单产品采集 ──
        _set_phase('collecting')
        _push_log(f'🔍 采集阶段: 抓取已知 URL 并比对 page_hash...')
        per_src_withdrawn: list = []
        try:
            items, zhash = _collector._collect_quick(
                source_id, src['name'],
                shared_url_cache={},
                shared_url_sids={},
                shared_stats={'fetches': 0, 'in_product_hits': 0, 'cross_sid_hits': 0},
                out_withdrawn=per_src_withdrawn)
        except RedirectToLicenseError as e:
            _mark_session_polluted(valid_session, str(e))
            _push_log(f'❌ Session 污染: 采集跳转 /update/upLic,已中止')
            raise
        if per_src_withdrawn:
            cycle_withdrawn_by_src[source_id] = per_src_withdrawn
        logger.info(f'Single product collection done: source_id={source_id} items={len(items)}')
        _push_log(f'✓ 采集完成: 提取 {len(items)} 个文件')
        with _single_product_lock:
            _single_product_state['items'] = len(items)

        # ── run_detection: 检测新增/撤回 ──
        if items:
            _set_phase('detecting')
            _push_log(f'🔬 检测阶段: 比对 DB 历史快照...')
            from src.models.database import query as _db_q
            before_snaps = _db_q(
                """SELECT id, file_name, md5_hash FROM snapshots
                   WHERE source_id=? AND status = 'active'""",
                (source_id,)
            )
            result = run_detection(source_id, items,
                                  seen_ids={s['id'] for s in before_snaps},
                                  withdrawn_items=cycle_withdrawn_by_src.get(source_id))
            push_items = result.new_chain_items or result.new_items
            logger.info(f'Single product detection: new={len(result.new_items)} rollback={len(result.rollback_items)}')
            _push_log(f'✓ 检测完成: 新增 {len(push_items)} | 回滚 {len(result.rollback_items)}')

            # ── route_notifications: 推送新包 ──
            if push_items:
                _set_phase('notify')
                _push_log(f'📤 推送阶段: {len(push_items)} 个新包...')
                rules = get_enabled_rules()
                push_count = 0
                for rule in rules:
                    matched = get_new_for_subscription(rule, push_items)
                    for sid, snap, matched_chain in matched:
                        route_notifications(sid, rule['id'], user_chain=matched_chain)
                        push_count += 1
                _push_log(f'✓ 推送触发: {push_count} 条订阅匹配')

            # ── rollback 推送 ──
            if result.rollback_items:
                rb_push_count = 0
                for sid, snap in result.rollback_items:
                    rules = get_enabled_rules()
                    for rule in rules:
                        if not rule.get('notify_rollback', 1):
                            continue
                        matched = get_new_for_subscription(rule, [(sid, snap)])
                        if not matched:
                            continue
                        # 2026-08-21: 同一物理 snap + 规则可能匹配多个 chain,
                        # 循环每条事件分别发 (user_chain 区分 chain 维度)。
                        for _matched_sid, _matched_snap, matched_chain in matched:
                            route_notifications(
                                sid,
                                rule['id'],
                                is_rollback=True,
                                user_chain=matched_chain,
                            )
                            rb_push_count += 1
                if rb_push_count:
                    _push_log(f'✓ 回滚推送: {rb_push_count} 条')

        # ── 延迟队列处理 ──
        process_delayed_queue()

        # ── update health ──
        update_source_health(source_id, 'ok', datetime.utcnow().isoformat())
        from src.models.snapshot import touch_active_snapshots
        touch_active_snapshots([source_id])

        duration = int(time.time() - start)
        _set_phase('done')
        _push_log(f'🎉 完成 · 耗时 {duration}s')
        return {
            'status': 'ok',
            'source_id': source_id,
            'name': src['name'],
            'items': len(items),
            'duration_s': duration,
        }
    except Exception as e:
        logger.error(f'Single product collection failed: source_id={source_id} error={e} [EVT:collection_failed]')
        try:
            from src.core.event_reporter import report_log_event
            report_log_event(
                'app.log', '采集错误', 'collection failed',
                context=f'Single product collection failed: source_id={source_id} error={e}',
                source='scheduler.single_product_collect')
        except Exception:
            pass
        _set_phase('error')
        _push_log(f'❌ 失败: {str(e)[:150]}')
        update_source_health(source_id, 'error')
        return {'status': 'error', 'reason': str(e)[:200], 'source_id': source_id}
    finally:
        _is_running = False
        duration_final = int(time.time() - start)
        finished_iso = datetime.utcnow().isoformat()
        with _single_product_lock:
            _single_product_state['active'] = False
            _single_product_state['finished_at'] = finished_iso
            _single_product_state['duration_s'] = duration_final


def is_full_scan_due() -> bool:
    """Check if full scan is due based on FULL_SCAN_INTERVAL.

    Persists last full scan time to DB so it survives restarts.

    ----
    状态(2026-07-23,pending re-evaluation):**显式禁用**

    本系统当前**不自动触发** full scan。`_smart_collect` 总是走
    `run_now(mode='quick')`(_collect_quick)路径。

    触发原因:full mode 通过 `_collect_full` 重爬产品目录树覆盖
    `_collect_quick` 工作(功能高度重叠),但网络压力翻倍 —
    用户已通过「🔍 自动发现」按钮 + 系统每 4h 自动 quick cycle 覆盖
    需求,无需再开 full。

    历史:commit `29ceefc`(2026-05-27,2026-05-27 20:21:39)"暂时禁用全量扫
    描自动触发"。2 个月内未重新评估,代码保留 kill-switch 入口以备
    未来启用。

    重新启用方式(三选一):
      1) 直接把整个 `return False` 块替换为:
         return elapsed >= interval   (参考 29ceefc^ 上一版的实现)
      2) DB: `UPDATE system_settings SET value='1' WHERE key='full_scan_enabled'`
         (本实现 line 915 会先拦截,需配合方案 1)
      3) 加 UI 入口(目前系统设置页未暴露 full_scan_interval)
    ----
    """
    return False  # explicit disable — 见函数 docstring,2026-07-23 决策


def _load_last_full_scan() -> Optional[datetime]:
    """Load last full scan timestamp from system_settings."""
    return _load_scan_ts('last_full_scan_at')


def _load_last_quick_scan() -> Optional[datetime]:
    """Load last quick scan timestamp from system_settings."""
    return _load_scan_ts('last_quick_scan_at')


def _load_scan_ts(key: str) -> Optional[datetime]:
    try:
        from src.models.database import query
        rows = query("SELECT value FROM system_settings WHERE key = ?", (key,))
        if rows and rows[0]['value']:
            return datetime.fromisoformat(rows[0]['value'])
    except Exception:
        pass
    return None


def _save_last_collect_at():
    """No-op — last_collect_at is now read from MAX(last_collected_at) in content_sources."""
    pass


def _save_last_full_scan():
    """Persist last full scan timestamp to DB."""
    try:
        from src.models.database import execute
        ts = _last_full_run.isoformat() if _last_full_run else ''
        execute(
            "INSERT OR REPLACE INTO system_settings (key, value, updated_at) VALUES ('last_full_scan_at', ?, datetime('now'))",
            (ts,)
        )
    except Exception:
        pass


def _save_last_quick_scan():
    """Persist last quick scan timestamp to DB (仪表盘 last_run 用,采集中不刷新,避免误导)."""
    try:
        from src.models.database import execute
        ts = _last_quick_run.isoformat() if _last_quick_run else ''
        execute(
            "INSERT OR REPLACE INTO system_settings (key, value, updated_at) VALUES ('last_quick_scan_at', ?, datetime('now'))",
            (ts,)
        )
    except Exception:
        pass


def _pkg_paths_signature(paths) -> set:
    """(chain, url) 指纹。

    只比较 chain 集合会漏掉 URL 变更 —— 2026-11-25 UTS R01F02 的链没变，
    但 URL 指向绿盟的空页，导致该分支永远采不到数据。
    """
    sig = set()
    for p in paths or []:
        if not isinstance(p, dict):
            continue
        sig.add((tuple(p.get('chain') or []), p.get('url') or ''))
    return sig


def _check_package_types_fresh(existing_sources: dict, cookie: str, emit):
    """Full scan 后检查各产品包类型是否有变化，写入 DB 供前端确认。

    流程: discover_package_types -> 对比 DB package_type
    - types 与 paths 都一致: 跳过
    - 变化: 写入 package_type_discovered；chain 结构变化才标记
      package_type_changed=1（仅 URL 修正不打扰用户）
    - 删减时: 查询受影响的订阅规则，存入 affected_rules 供前端警告
    """
    import json
    from src.models.snapshot import update_source
    from src.models.database import query

    _collector._set_cookie(cookie)
    changed_products = []

    for name, src in existing_sources.items():
        try:
            discovered = _collector.discover_package_types(src['id'], cookie)
            if not discovered:
                continue  # 空产品跳过

            current_raw = src.get('package_type') or ''
            # 兼容新旧格式，统一取 types 列表的集合
            try:
                current_obj = json.loads(current_raw)
            except Exception:
                current_obj = None
            if isinstance(current_obj, dict):
                current_types = set(current_obj.get('types', []))
                current_paths = current_obj.get('paths', []) or []
                modes = dict(current_obj.get('modes', {}))
            elif isinstance(current_obj, list):
                current_types = set(current_obj)
                current_paths = []
                modes = {}
            else:
                current_types = set()
                current_paths = []
                modes = {}

            new_types_list = discovered.get('types', [])
            new_types = set(new_types_list)
            new_paths = discovered.get('paths', []) or []

            old_chains = {tuple(p.get('chain') or []) for p in current_paths if isinstance(p, dict)}
            new_chains = {tuple(p.get('chain') or []) for p in new_paths if isinstance(p, dict)}
            chain_changed = old_chains != new_chains
            paths_changed = _pkg_paths_signature(current_paths) != _pkg_paths_signature(new_paths)

            if new_types != current_types or paths_changed:
                # 有变化: 构造新格式并存入 package_type_discovered
                # 复用现有 modes（如果当前有的话），新增的 type 默认 auto
                for t in new_types_list:
                    if t not in modes:
                        modes[t] = 'auto'

                # 删减检测：被删除且被订阅规则引用的包类型
                removed_types = [t for t in current_types if t not in new_types]
                affected_rules = []
                if removed_types:
                    # 按产品名查找规则（filter_conditions.products 匹配产品名）
                    rules = query(
                        "SELECT id, name, filter_conditions FROM subscription_rules WHERE enabled=1"
                    )
                    for rule in rules:
                        fc = rule.get('filter_conditions') or '{}'
                        try:
                            fc_obj = json.loads(fc) if isinstance(fc, str) else fc
                        except Exception:
                            fc_obj = {}
                        rule_products = fc_obj.get('products') or []
                        if rule_products and name not in rule_products:
                            continue  # 规则不订阅此产品，跳过
                        rule_pkg_types = fc_obj.get('package_types') or []
                        # 扁平化: ['rule,sys', 'av'] -> {'rule', 'sys', 'av'}
                        flat = set()
                        for pt in rule_pkg_types:
                            for t in pt.split(','):
                                t = t.strip()
                                if t:
                                    flat.add(t)
                        # 规则引用的且被删除的类型
                        impacted = flat & set(removed_types)
                        if impacted:
                            affected_rules.append({
                                'id': rule['id'],
                                'name': rule.get('name', ''),
                                'removed_types': list(impacted)
                            })

                disc_data = {
                    'types': new_types_list,
                    'paths': discovered.get('paths', []),
                    'modes': modes,
                }
                if affected_rules:
                    disc_data['affected_rules'] = affected_rules

                new_pkg = json.dumps(disc_data)
                update_source(src['id'],
                              package_type=new_pkg,
                              package_type_discovered=new_pkg,
                              package_type_changed=1 if chain_changed else 0)
                changed_products.append(name)
                logger.info(f'[pkg_refresh] {name}: types {current_types} -> {new_types}, '
                            f'paths_changed={paths_changed}, chain_changed={chain_changed}, '
                            f'affected_rules={len(affected_rules)}')
        except Exception as e:
            logger.warning(f'[pkg_refresh] {name}: {e}')

    if changed_products:
        logger.info(f'[pkg_refresh] {len(changed_products)} products changed: {changed_products}')


def refresh_pkg_type_single(source_id: int, session_cookie: str):
    """后台执行单个产品包类型刷新，同步更新 _pkg_refresh_state。

    由 ThreadPoolExecutor 调用，不阻塞 HTTP 请求。
    发现结果通过 scheduler._pkg_refresh_state 传递，HTTP handler 在 SSE 中轮询。
    """
    import json
    import threading
    from datetime import datetime
    from src.models.snapshot import get_source, update_source
    from src.collectors.nsfocus import NsfocusCollector

    collector = NsfocusCollector()

    def log_fn(msg: str):
        with _pkg_refresh_lock:
            _pkg_refresh_state['log_lines'].append(msg)

    src = get_source(source_id)
    if not src:
        with _pkg_refresh_lock:
            _pkg_refresh_state.update({
                'active': False, 'phase': 'error',
                'log_lines': _pkg_refresh_state['log_lines'] + [f'产品 {source_id} 不存在']
            })
        return

    with _pkg_refresh_lock:
        _pkg_refresh_state.update({
            'active': True, 'source_id': source_id,
            'source_name': src['name'],
            'phase': 'fetching_home',
            'log_lines': [f'开始刷新: {src["name"]}'],
            'started_at': datetime.utcnow().isoformat(),
            'finished_at': None,
        })

    def progress_fn(phase: str, current: int = 0, total: int = 0):
        """Called when starting each top-level branch to update phase."""
        label = f'{phase} ({current}/{total})'
        with _pkg_refresh_lock:
            _pkg_refresh_state['phase'] = label

    try:
        collector._set_cookie(session_cookie)
        log_fn('访问首页…')
        types_dict = collector.discover_package_types(source_id, session_cookie, log_fn, progress_fn)

        if types_dict and types_dict.get('types'):
            pkg_json = json.dumps(types_dict)

            # 检测 chain 集合是否变化 — 变化则标 package_type_changed=1
            # 否则链失效检测不会触发(订阅管理/产品页 ⚠️ 角标依赖此标志)
            # 之前硬编码 0 是隐藏 bug:用户刷新后即使路径变了,前端也看不到 ⚠️ 提示
            try:
                old_pkg = json.loads(src.get('package_type') or '{}') if isinstance(src.get('package_type'), str) else (src.get('package_type') or {})
            except (json.JSONDecodeError, TypeError):
                old_pkg = {}
            old_chains = {tuple(p.get('chain') or []) for p in old_pkg.get('paths', [])}
            new_chains = {tuple(p.get('chain') or []) for p in types_dict.get('paths', [])}
            has_chain_change = old_chains != new_chains

            update_source(source_id, package_type=pkg_json,
                           package_type_discovered=pkg_json,
                           package_type_changed=1 if has_chain_change else 0)
            chain_change_note = '(chain 有变化)' if has_chain_change else '(chain 无变化)'
            log_fn(f'✅ 已保存，共 {len(types_dict["types"])} 种包类型，{len(types_dict["paths"])} 条路径 {chain_change_note}')
            with _pkg_refresh_lock:
                _pkg_refresh_state['phase'] = 'done'
            update_source_health(source_id, 'ok', datetime.utcnow().isoformat())
        else:
            log_fn('⚠️ 未发现包类型（产品可能无独立升级页）')
            with _pkg_refresh_lock:
                _pkg_refresh_state['phase'] = 'done'
            update_source_health(source_id, 'ok', datetime.utcnow().isoformat())

    except Exception as e:
        log_fn(f'失败: {e}')
        with _pkg_refresh_lock:
            _pkg_refresh_state['phase'] = 'error'
        update_source_health(source_id, 'error')
    finally:
        with _pkg_refresh_lock:
            _pkg_refresh_state['active'] = False
            _pkg_refresh_state['finished_at'] = datetime.utcnow().isoformat()


def _clear_stale_collection_running(force=False):
    """Clear stale collection_running state on startup if it's older than threshold.

    Args:
        force: if True, unconditionally clear any collection_running record
               (used on process startup to handle crashed predecessor)
    """
    try:
        from src.models.database import query
        import json
        rows = query("SELECT value FROM system_settings WHERE key = 'collection_running'")
        if not rows or not rows[0]['value']:
            return
        try:
            data = json.loads(rows[0]['value'])
        except Exception:
            return
        if data.get('status') != '1':
            return
        started_str = data.get('started_at', '')
        if not started_str:
            return
        try:
            started = datetime.fromisoformat(started_str)
        except Exception:
            return

        if force:
            logger.warning(f'Auto-clearing collection_running on startup (force=true, '
                           f'started {started_str})')
            _clear_collection_running()
            return

        # Normal: only clear if elapsed exceeds threshold (handles in-process timeout)
        elapsed_hours = (datetime.utcnow() - started).total_seconds() / 3600
        threshold = COLLECT_INTERVAL * 2
        if elapsed_hours > threshold:
            logger.warning(f'Auto-clearing stale collection_running (started {elapsed_hours:.1f}h ago)')
            _clear_collection_running()
    except Exception:
        pass

def refresh_scheduler_jobs():
    """Add or remove all scheduled jobs based on scheduler_enabled setting."""
    global _scheduler
    if not _scheduler:
        return
    enabled = _get_setting('scheduler_enabled', '1') == '1'
    if enabled:
        interval_hours = int(_get_setting('collect_interval', '4'))
        hb_interval = int(_get_setting('heartbeat_interval', '30'))
        if not _scheduler.get_job('nsfocus_collect'):
            _scheduler.add_job(_smart_collect, 'interval', hours=interval_hours,
                               id='nsfocus_collect', name='NSFOCUS Smart Collection',
                               next_run_time=datetime.now() + timedelta(seconds=10))
            logger.info(f'Collection job added: every {interval_hours}h')
        else:
            _scheduler.reschedule_job('nsfocus_collect', trigger='interval', hours=interval_hours)
        # 心跳任务：仅在 heartbeat_enabled='1' 时启用
        heartbeat_enabled = _get_setting('heartbeat_enabled', '0') == '1'
        if heartbeat_enabled:
            hb_interval = int(_get_setting('heartbeat_interval', '30'))
            if not _scheduler.get_job('nsfocus_heartbeat'):
                _scheduler.add_job(_session_heartbeat, 'interval', minutes=hb_interval,
                                  id='nsfocus_heartbeat', name='Session Heartbeat',
                                  next_run_time=datetime.now())
                logger.info('[HEARTBEAT] nsfocus_heartbeat job ADDED, interval=%d min', hb_interval)
            else:
                _scheduler.reschedule_job('nsfocus_heartbeat', trigger='interval', minutes=hb_interval)
                logger.info('[HEARTBEAT] nsfocus_heartbeat job RESCHEDULED, interval=%d min', hb_interval)
        else:
            if _scheduler.get_job('nsfocus_heartbeat'):
                _scheduler.remove_job('nsfocus_heartbeat')
                logger.info('[HEARTBEAT] nsfocus_heartbeat job REMOVED (heartbeat_enabled=0)')
        # 15 分钟一轮:汇总规则可能配了很窄的发送窗口(如 09:00-12:00),
        # 6 小时一轮的固定相位会让窗口被整周跳过
        if not _scheduler.get_job('nsfocus_digest'):
            _scheduler.add_job(_digest_check, 'interval', minutes=15,
                                id='nsfocus_digest', name='Digest Summary Check',
                                next_run_time=datetime.now())
        else:
            _scheduler.reschedule_job('nsfocus_digest', trigger='interval', minutes=15)
        # 延迟队列独立轮询：否则只能等下一轮采集（默认 4h）才处理到期/重试项，
        # 重试退避也失去意义。5 分钟足够细，队列为空时开销仅一条 SQL。
        if not _scheduler.get_job('nsfocus_delivery_queue'):
            _scheduler.add_job(process_delayed_queue, 'interval', minutes=5,
                               id='nsfocus_delivery_queue', name='Delivery Queue Retry',
                               next_run_time=datetime.now() + timedelta(seconds=30))
        else:
            _scheduler.reschedule_job('nsfocus_delivery_queue', trigger='interval', minutes=5)
        # 数据库清理：每天凌晨 3 点执行
        if not _scheduler.get_job('nsfocus_db_cleanup'):
            _scheduler.add_job(_run_db_cleanup, 'cron', hour=3, minute=0,
                               id='nsfocus_db_cleanup', name='DB Cleanup',
                               next_run_time=_next_cleanup_run())
        else:
            _scheduler.reschedule_job('nsfocus_db_cleanup', trigger='cron',
                                      hour=3, minute=0)
        # 邮件渠道凭据体检：默认开启，每天 04:00（cron 按调度器时区解释，即服务器本地时间）
        channel_health_enabled = _get_setting('channel_health_enabled', '1') == '1'
        if channel_health_enabled:
            if not _scheduler.get_job('nsfocus_channel_health'):
                _scheduler.add_job(_channel_health_check, 'cron', hour=4, minute=0,
                                   id='nsfocus_channel_health',
                                   name='Email Channel Health Check')
                logger.info('[CHANNEL-HEALTH] job ADDED (daily 04:00)')
        elif _scheduler.get_job('nsfocus_channel_health'):
            _scheduler.remove_job('nsfocus_channel_health')
            logger.info('[CHANNEL-HEALTH] job REMOVED (channel_health_enabled=0)')
        # 发布节奏守护（升级包超期检测）：默认关闭，release_watch_enabled=1 才启用。
        # 关闭时移除任务，不检查、不写事件/日志，避免无用途的超期事件堆积。
        release_watch_enabled = _get_setting('release_watch_enabled', '0') == '1'
        if release_watch_enabled:
            if not _scheduler.get_job('nsfocus_release_watch'):
                _scheduler.add_job(_run_release_watch, 'interval', hours=6,
                                   id='nsfocus_release_watch',
                                   name='Release Cadence Watch',
                                   next_run_time=datetime.now() + timedelta(minutes=3))
                logger.info('[RELEASE-WATCH] job ADDED (every 6h)')
            else:
                _scheduler.reschedule_job('nsfocus_release_watch', trigger='interval', hours=6)
        elif _scheduler.get_job('nsfocus_release_watch'):
            _scheduler.remove_job('nsfocus_release_watch')
            logger.info('[RELEASE-WATCH] job REMOVED (release_watch_enabled=0)')
        # nsfocus_health removed: _health_check is disabled
    else:
        for job_id in ['nsfocus_collect', 'nsfocus_heartbeat', 'nsfocus_digest',
                       'nsfocus_delivery_queue', 'nsfocus_db_cleanup',
                       'nsfocus_channel_health', 'nsfocus_release_watch']:
            job = _scheduler.get_job(job_id)
            if job:
                _scheduler.remove_job(job_id)
                logger.info(f'Job removed: {job_id}')
    # 站点可用性独立于采集调度器：采集/自动投递关闭时仍然继续探测
    try:
        site_interval = max(1, int(_get_setting('site_check_interval', '5')))
    except (TypeError, ValueError):
        site_interval = 5
    if not _scheduler.get_job('nsfocus_site_check'):
        _scheduler.add_job(_site_availability_check, 'interval', minutes=site_interval,
                           id='nsfocus_site_check', name='Site Availability Check',
                           next_run_time=datetime.now() + timedelta(seconds=15))
        logger.info(f'Site availability job added: every {site_interval}m')
    else:
        _scheduler.reschedule_job('nsfocus_site_check', trigger='interval',
                                  minutes=site_interval)
    # 数据库写锁探针同样独立于采集调度器：DB 锁恢复后自动关闭历史告警
    if not _scheduler.get_job('nsfocus_db_health'):
        _scheduler.add_job(_run_db_health, 'interval', minutes=10,
                           id='nsfocus_db_health', name='Database Health Probe',
                           next_run_time=datetime.now() + timedelta(seconds=30))
        logger.info('Database health probe job added: every 10m')
    else:
        _scheduler.reschedule_job('nsfocus_db_health', trigger='interval', minutes=10)
    # 数据库备份同样独立于采集调度器：每天 03:30 检查一次是否到期，
    # 注册后先跑一次以便重启/改短间隔后及时补备份（未到期会自动跳过）
    if not _scheduler.get_job('nsfocus_db_backup'):
        _scheduler.add_job(_run_db_backup, 'cron', hour=3, minute=30,
                           id='nsfocus_db_backup', name='Database Backup',
                           next_run_time=datetime.now() + timedelta(seconds=45))
        logger.info('Database backup job added: daily 03:30 check')
    else:
        _scheduler.reschedule_job('nsfocus_db_backup', trigger='cron', hour=3, minute=30)
    # CVE 情报独立于采集开关：只读现有快照并补齐外部评分，不依赖本轮采集
    if not _scheduler.get_job('nsfocus_cve_extract'):
        _scheduler.add_job(_run_cve_extract, 'interval', minutes=10,
                           id='nsfocus_cve_extract', name='CVE Extraction',
                           next_run_time=datetime.now() + timedelta(seconds=20))
        logger.info('CVE extraction job added: every 10m')
    else:
        _scheduler.reschedule_job('nsfocus_cve_extract', trigger='interval', minutes=10)
    if not _scheduler.get_job('nsfocus_cve_extract_full'):
        _scheduler.add_job(_run_cve_extract_full, 'cron', hour=2, minute=45,
                           id='nsfocus_cve_extract_full', name='CVE Extraction (full)')
        logger.info('CVE full rescan job added: daily 02:45')
    else:
        _scheduler.reschedule_job('nsfocus_cve_extract_full', trigger='cron',
                                  hour=2, minute=45)
    if not _scheduler.get_job('nsfocus_cve_meta'):
        _scheduler.add_job(_run_cve_meta_sync, 'interval', minutes=5,
                           id='nsfocus_cve_meta', name='CVE Metadata Sync',
                           next_run_time=datetime.now() + timedelta(seconds=45))
        logger.info('CVE metadata sync job added: every 5m')
    else:
        _scheduler.reschedule_job('nsfocus_cve_meta', trigger='interval', minutes=5)
    # CNVD/CNNVD 中文名称只读本地导出目录；目录不存在时任务直接跳过
    if not _scheduler.get_job('nsfocus_cnvd_import'):
        _scheduler.add_job(_run_cnvd_import, 'interval', minutes=60,
                           id='nsfocus_cnvd_import', name='CNVD Import',
                           next_run_time=datetime.now() + timedelta(seconds=60))
        logger.info('CNVD import job added: every 60m')
    else:
        _scheduler.reschedule_job('nsfocus_cnvd_import', trigger='interval', minutes=60)
    logger.info(f'Scheduler jobs refreshed (enabled={enabled})')


def start_scheduler(app=None):
    """Start the APScheduler background scheduler."""
    try:
        from apscheduler.schedulers.background import BackgroundScheduler

        global _scheduler, _start_time
        _start_time = datetime.utcnow()
        sched = BackgroundScheduler(max_workers=1)
        sched.start()
        _scheduler = sched

        # WAL checkpoint removed (journal_mode=DELETE, no WAL file)

        _clear_stale_collection_running(force=True)
        # 强制复位 _is_running，避免上一个 crash 的进程遗留此标志
        global _is_running
        _is_running = False
        # 启动时执行一次数据库清理
        _run_db_cleanup()
        refresh_scheduler_jobs()

        # ── Clean shutdown: clear collection_running on SIGTERM/exit ──
        # APScheduler itself does shutdown() on atexit, we just clear the flag.
        def _shutdown_cleanup():
            global _scheduler
            try:
                if _scheduler and _scheduler.running:
                    _scheduler.shutdown(wait=False)
            except Exception:
                pass
            # 清理 collection_running 标记，避免重启后误判
            _clear_collection_running()

        atexit.register(_shutdown_cleanup)

        # 延迟5秒后执行首次运行检查（在主线程同步执行，避免与 health check 竞争 _is_running）
        import time as _time
        def _delayed_first_run():
            _time.sleep(5)
            _check_first_run()
        threading.Thread(target=_delayed_first_run, daemon=True).start()

        # Build URL→Chain cache for subscription chain matching
        _build_url_chain_cache()

        # Mark startup complete — now _smart_collect job is allowed to run
        global _startup_complete
        _startup_complete = True

        return sched
    except ImportError:
        logger.warning('APScheduler not installed; using manual trigger only')
        return None


def reschedule_collect():
    """Reschedule the collection job with current interval from DB."""
    global _scheduler
    if _scheduler:
        interval_hours = int(_get_setting('collect_interval', '4'))
        job = _scheduler.get_job('nsfocus_collect')
        if job:
            _scheduler.reschedule_job('nsfocus_collect', trigger='interval', hours=interval_hours)
            logger.info(f'Collection rescheduled: every {interval_hours}h')


def reschedule_heartbeat():
    """Reschedule the session heartbeat job. Delegates to refresh_scheduler_jobs for full logic."""
    refresh_scheduler_jobs()


def _smart_collect():
    """Smart collection: full scan if due, quick otherwise. Eliminates race condition."""
    if not _startup_complete:
        return
    if is_full_scan_due():
        logger.info('Full scan interval reached, running full collection')
        run_now(mode='full')
    else:
        run_now(mode='quick')


def _check_first_run():
    """Check if this is first run (no source_url populated) and trigger full scan."""
    try:
        from src.models.database import query
        rows = query("SELECT COUNT(*) as cnt FROM snapshots WHERE source_url != '' AND status = 'active'")
        if rows and rows[0]['cnt'] == 0:
            active = query("SELECT COUNT(*) as cnt FROM snapshots WHERE status = 'active'")
            if active and active[0]['cnt'] > 0:
                logger.info('First run detected: no source_url populated, scheduling immediate full scan')
                import threading
                t = threading.Thread(target=lambda: run_now(mode='full'), daemon=True)
                t.start()
    except Exception as e:
        logger.warning(f'First-run check failed: {e}')


def _session_heartbeat():
    """Send lightweight requests to keep all active PHPSESSID alive.

    PHP default session.gc_maxlifetime is 24 min, so 30 min heartbeat
    should prevent server-side session expiry between collection cycles.
    Skips heartbeat if collection is in progress to avoid cookie conflicts.

    Anti-detection: jitter + skip probability to break periodic patterns.

    All active sessions (collect + discover) get a heartbeat.
    Pollution detection (format check) only applies to collect sessions.
    """
    global _last_heartbeat_run, _last_heartbeat_success
    _last_heartbeat_run = datetime.utcnow()

    logger.info('[HEARTBEAT] _session_heartbeat invoked, _is_running=%s', _is_running)
    import time as _time

    # Anti-detection: random initial delay (0-30s) to break periodic pattern
    _time.sleep(random.uniform(0, 30))

    # Anti-detection: 5% skip probability — simulates human patrol gaps
    if random.random() < 0.05:
        logger.debug('Heartbeat skipped: random skip (anti-detection)')
        return
    import requests as _requests
    from src.models.user_session import update_heartbeat, log_heartbeat, update_status

    if _is_running:
        logger.info('[HEARTBEAT] skipped: collection in progress')
        return

    sessions = get_active_sessions()
    if not sessions:
        return

    # interval = int(_get_setting('heartbeat_interval', '30'))  # minutes — not used yet

    for sess in sessions:
        # Anti-detection: random delay between sessions (2-15s) to spread traffic
        _time.sleep(random.uniform(2, 15))

        cookie = sess['cookie_value']
        session_id = sess['id']
        purpose = sess.get('purpose', 'collect')

        start = _time.time()
        try:
            resp = _requests.get(
                join_url(_get_setting('heartbeat_url', '/update/listBvsV6/v/bvssys')),
                cookies={'PHPSESSID': cookie},
                timeout=10,
                allow_redirects=False
            )
            latency = int((_time.time() - start) * 1000)

            # Pollution detection: collect session only
            if purpose == 'collect':
                if 'downloadsVm/id' in resp.text:
                    try:
                        update_status(session_id, 'expired')
                        update_heartbeat(session_id, '污染')
                        log_heartbeat(session_id, '污染', latency_ms=latency,
                                      error_msg='collect session 返回 downloadsVm/id，说明上下文被 upLic/Vm 格式污染',
                                      purpose=purpose, collect_mode=sess.get('collect_mode', ''))
                    except Exception as ex:
                        logger.warning(f'Session {session_id} DB 更新失败（污染检测）: {ex}')
                    logger.warning(f'Session {session_id} 污染 (downloadsVm/id detected)')
                    from src.core.event_handler import emit_session_error
                    emit_session_error(
                        username=sess.get('username', ''),
                        product_name=sess.get('product_name', ''),
                        reason='Session 污染（上下文被 upLic/Vm 格式污染）'
                    )
                    continue

            # Session expiry: 302 redirect → expired (all sessions)
            if resp.status_code == 302:
                loc = resp.headers.get('Location', '')
                if '/portal/index' in loc:
                    try:
                        update_status(session_id, 'expired')
                        update_heartbeat(session_id, '过期')
                        log_heartbeat(session_id, '过期', latency_ms=latency,
                                      error_msg=f'302 跳转 {loc}，session 已失效',
                                      purpose=purpose, collect_mode=sess.get('collect_mode', ''))
                    except Exception as ex:
                        logger.warning(f'Session {session_id} DB 更新失败（过期检测）: {ex}')
                    logger.warning(f'Session {session_id} 过期 (redirect to {loc})')
                    from src.core.event_handler import emit_session_error
                    emit_session_error(
                        username=sess.get('username', ''),
                        product_name=sess.get('product_name', ''),
                        reason=f'Session 过期（302 跳转 {loc}）'
                    )
                    continue

            # 200 OK + no pollution + no portal redirect → session alive
            try:
                update_heartbeat(session_id, '正常')
                log_heartbeat(session_id, '正常', latency_ms=latency, error_msg='200 OK，session 存活', purpose=purpose, collect_mode=sess.get('collect_mode', ''))
            except Exception as ex:
                logger.warning(f'Session {session_id} DB 更新失败（正常心跳）: {ex}')
            logger.debug(f'Heartbeat OK session={session_id} purpose={purpose} ({latency}ms)')
            _last_heartbeat_success = datetime.utcnow()

        except _requests.RequestException as e:
            err_str = str(e)
            # Extract key error type for readability
            if 'ConnectionRefused' in err_str or 'refused' in err_str.lower():
                detail = '连接被拒绝（目标服务器未开放端口）'
            elif 'Timeout' in err_str or 'timed out' in err_str.lower():
                detail = '连接超时（目标服务器响应过慢）'
            elif 'SSLError' in err_str or 'SSL' in err_str:
                detail = 'SSL 证书错误'
            elif 'ConnectionError' in err_str or 'NewConnectionError' in err_str:
                detail = '网络连接失败（无法到达目标服务器）'
            elif 'DNS' in err_str or 'gaierror' in err_str.lower():
                detail = 'DNS 解析失败'
            else:
                detail = err_str[:200]
            try:
                update_heartbeat(session_id, '错误')
                log_heartbeat(session_id, '错误', latency_ms=int((_time.time() - start) * 1000),
                              error_msg=f'网络错误: {detail}',
                              purpose=purpose, collect_mode=sess.get('collect_mode', ''))
            except Exception as ex:
                logger.warning(f'Session {session_id} DB 更新失败（网络错误）: {ex}')
            logger.warning(f'Heartbeat failed session={session_id}: {detail}')
            from src.core.event_handler import emit_session_error
            emit_session_error(
                username=sess.get('username', ''),
                product_name=sess.get('product_name', ''),
                reason=f'网络错误: {detail}'
            )


def _digest_check():
    """Check for due digest summaries and send them."""
    from src.notifiers.router import process_digests
    try:
        process_digests()
    except Exception as e:
        logger.error(f'Digest check failed: {e}')


def _health_check():
    """Monitor scheduler health: heartbeat invocation and collection status.

    DISABLED: previously triggering concurrent run_now() calls that blocked collections.
    """
    return
    """Alerts if:
    - Heartbeat job hasn't run in > 2x interval (missing scheduler execution)
    - Collection hasn't succeeded in > 2x collection interval (stuck collection)
    - Both send via emit_session_error so the system_event notification handles delivery
    """
    global _last_health_alert_at
    import time as _time

    now = datetime.utcnow()
    hb_interval_min = int(_get_setting('heartbeat_interval', '10'))
    collect_interval_h = int(_get_setting('collect_interval', '4'))
    collect_interval_s = collect_interval_h * 3600

    # Grace period: skip alerts in first 15 minutes after startup
    if _start_time and (now - _start_time).total_seconds() < 900:
        return

    # Cooldown: at most one health alert per collection interval to avoid spam
    if _last_health_alert_at and (now - _last_health_alert_at).total_seconds() < collect_interval_s:
        return

    alerts = []

    # Check 1: heartbeat job invocation lag
    if _last_heartbeat_run:
        hb_lag_min = (now - _last_heartbeat_run).total_seconds() / 60
        if hb_lag_min > hb_interval_min * 2:
            alerts.append(f'心跳任务已有 {int(hb_lag_min)} 分钟未执行（间隔 {hb_interval_min} 分钟）')
            logger.warning('[HEALTH] Heartbeat job lag: %.0f min since last run', hb_lag_min)
    else:
        # Never run
        alerts.append(f'心跳任务从未执行（配置间隔 {hb_interval_min} 分钟）')
        logger.warning('[HEALTH] Heartbeat job has never run')

    # Check 2: heartbeat success lag (≥1 healthy session)
    if _last_heartbeat_success:
        hb_ok_lag_min = (now - _last_heartbeat_success).total_seconds() / 60
        hb_ok_lag_h = hb_ok_lag_min / 60
        if hb_ok_lag_min > hb_interval_min * 2:
            alerts.append(f'心跳健康检查已有 {hb_ok_lag_h:.1f} 小时未成功（Session 可能失效）')
            logger.warning('[HEALTH] Heartbeat success lag: %.1f hours since last healthy heartbeat', hb_ok_lag_h)
    else:
        # No successful heartbeat ever
        alerts.append('从未有成功的心跳健康检查')
        logger.warning('[HEALTH] No successful heartbeat ever recorded')

    # Check 3: collection stuck
    collect_interval_s = collect_interval_h * 3600
    last_collect = _get_setting('last_collect_at', '')
    if last_collect:
        try:
            from datetime import datetime as dt
            last_ts = dt.fromisoformat(last_collect.replace('Z', '+00:00'))
            collect_lag_h = (now - last_ts.replace(tzinfo=None)).total_seconds() / 3600
            if collect_lag_h > collect_interval_h * 2:
                alerts.append(f'采集任务已有 {collect_lag_h:.1f} 小时未成功（超过间隔 {collect_interval_h} 小时×2）')
                logger.warning('[HEALTH] Collection lag: %.1f hours since last success', collect_lag_h)
        except Exception:
            pass

    if alerts:
        reason = '；'.join(alerts)
        try:
            from src.core.event_handler import emit_session_error
            emit_session_error(
                username='scheduler',
                product_name='调度器健康检查',
                reason=reason,
                source='health_check'
            )
            _last_health_alert_at = now
            logger.info('[HEALTH] Health alert sent: %s', reason)
        except Exception as e:
            logger.error('[HEALTH] Failed to send health alert: %s', e)


# ── Channel health check ──────────────────────────────────────────────────────

def _channel_health_check():
    """每日邮件渠道凭据体检：只做 SMTP 连接 + 登录，不发邮件。

    背景：邮件发送失败只写进 delivery_log，若该期间没有新包发布就完全静默，
    邮箱密码/授权码过期往往要等客户投诉才被发现。这里主动探测并上报 channel_error。
    """
    try:
        from src.models.channel import list_active
        from src.notifiers.email import EmailNotifier
        from src.core.event_handler import emit_channel_error

        channels = [c for c in list_active() if c.get('type') == 'email']
        if not channels:
            logger.info('[CHANNEL-HEALTH] No active email channel, skip')
            return

        notifier = EmailNotifier()
        failures = []
        for ch in channels:
            cfg = dict(ch.get('config') or {})
            ok, reason = notifier.check_credentials(cfg)
            if ok:
                logger.info(f"[CHANNEL-HEALTH] channel {ch['id']} ({ch.get('name', '')}) OK")
            else:
                logger.warning(f"[CHANNEL-HEALTH] channel {ch['id']} ({ch.get('name', '')}) FAILED: {reason}")
                failures.append({
                    'channel_id': ch['id'],
                    'channel_name': ch.get('name', ''),
                    'channel_type': ch.get('type', 'email'),
                    'reason': reason,
                })

        if failures:
            emit_channel_error(failures, checked=len(channels))
        else:
            logger.info(f'[CHANNEL-HEALTH] All {len(channels)} email channel(s) authenticated OK')
    except Exception as e:
        logger.error(f'[CHANNEL-HEALTH] check failed: {e}')


# ── Release cadence watch ────────────────────────────────────────────────────

def _run_release_watch():
    """按历史发包节奏检查各升级包路径是否超期，异常只记日志不打断调度。

    默认关闭（release_watch_enabled != '1'）；配置在运行中被关闭时也直接跳过，
    避免定时任务移除前最后一次触发继续产生事件/日志。
    """
    try:
        if _get_setting('release_watch_enabled', '0') != '1':
            return
        from src.core.release_watch import check_release_cadence
        stats = check_release_cadence()
        logger.info('[RELEASE-WATCH] paths=%d checked=%d overdue=%d recovered=%d',
                    stats.get('paths', 0), stats.get('checked', 0),
                    stats.get('overdue', 0), stats.get('recovered', 0))
    except Exception as e:
        logger.error(f'[RELEASE-WATCH] check failed: {e}')


# ── Site availability check ───────────────────────────────────────────────────

def _site_availability_check():
    """探测 update.nsfocus.com 可用性；异常只记日志，不打断调度线程。"""
    try:
        from src.core.site_monitor import run_check
        state = run_check()
        if state['status'] == 'up':
            logger.debug('[SITE-CHECK] %s OK (%sms)', state['url'], state['latency_ms'])
        else:
            logger.warning('[SITE-CHECK] %s DOWN: %s (consecutive=%s)',
                           state['url'], state['error'], state['consecutive_failures'])
    except Exception as e:
        logger.error(f'[SITE-CHECK] check failed: {e}')


# ── Database backup ──────────────────────────────────────────────────────────

def _run_db_health():
    """数据库写锁健康探针；恢复后自动 resolve 历史 DB 锁告警。"""
    try:
        from src.core.db_health import check
        result = check()
        if result.get('skipped'):
            logger.debug('[DB-HEALTH] skipped: %s', result['error'])
        elif not result['ok']:
            logger.warning('[DB-HEALTH] probe failed: %s', result['error'])
    except Exception as e:
        logger.error(f'[DB-HEALTH] check failed: {e}')


def _run_db_backup():
    """按设置的间隔生成数据库备份；未到期直接跳过。"""
    try:
        from src.core.db_backup import run_if_due
        info = run_if_due()
        if info:
            logger.info('[DB-BACKUP] created %s (%.1f KB)', info['name'], info['size'] / 1024)
    except Exception as e:
        logger.error(f'[DB-BACKUP] run failed: {e}')


# ── CVE extraction / metadata sync ───────────────────────────────────────────

def _run_cve_extract():
    """增量提取快照描述中的 CVE；描述未变的快照由 SQL 预过滤跳过。"""
    try:
        from src.core.cve_extract import scan_pending
        result = scan_pending()
        if result['scanned']:
            logger.info('[CVE-EXTRACT] scanned=%d links=%d errors=%d',
                        result['scanned'], result['cves'], result['errors'])
    except Exception as e:
        logger.error(f'[CVE-EXTRACT] scan failed: {e}')


def _run_cve_extract_full():
    """每日强制重扫：用于解析器升级或历史数据修正。"""
    try:
        from src.core.cve_extract import scan_pending
        result = scan_pending(force=True)
        logger.info('[CVE-EXTRACT] full rescan: scanned=%d links=%d errors=%d',
                    result['scanned'], result['cves'], result['errors'])
    except Exception as e:
        logger.error(f'[CVE-EXTRACT] full rescan failed: {e}')


def _run_cve_meta_sync():
    """按 NVD 限速补齐缺失/到期的 CVE 评分。"""
    try:
        from src.core.cve_meta import sync_pending
        result = sync_pending()
        if result.get('skipped'):
            logger.debug('[CVE-META] skipped: %s', result.get('reason'))
        elif result.get('selected'):
            logger.info('[CVE-META] candidates=%d selected=%d ok=%d not_found=%d '
                        'rejected=%d errors=%d elapsed=%.2fs',
                        result['candidates'], result['selected'], result['ok'],
                        result['not_found'], result['rejected'], result['errors'],
                        result['elapsed_s'])
    except Exception as e:
        logger.error(f'[CVE-META] sync failed: {e}')


def _run_cnvd_import():
    """导入本地 CNVD/CNNVD 导出文件，补充中文名称与 CNVD 编号。"""
    try:
        from src.core.cnvd_import import import_cnvd_files
        result = import_cnvd_files()
        if result.get('reason') == 'dir_missing':
            logger.debug('[CNVD] import dir missing: %s', result.get('directory'))
        elif result.get('imported_files'):
            logger.info('[CNVD] imported files=%d records=%d cves=%d unmatched=%d errors=%d',
                        result['imported_files'], result['records'], result['cves'],
                        result['unmatched'], result['errors'])
    except Exception as e:
        logger.error(f'[CNVD] import failed: {e}')


# ── Database cleanup ──────────────────────────────────────────────────────────

def _next_cleanup_run():
    """返回下一个本地凌晨 3:00 的 datetime，用于 cron trigger 的 next_run_time。

    必须与调度器时区一致（BackgroundScheduler 默认使用本机时区，cron 的
    hour=3 同样按本机时间解释）；用 utcnow() 会偏 8 小时，启动时被 APScheduler
    判为「missed by ...」刷警告。
    """
    now = datetime.now()
    nxt = now.replace(hour=3, minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return nxt


def _delete_snapshots_with_children(ids):
    """按 id 删除快照，先删派生表。

    snapshot_cve / cve_scan_state 的外键没有 ON DELETE CASCADE，直接删快照会被
    FOREIGN KEY constraint 挡住，导致保留清理一条也删不掉。
    """
    from src.models.database import execute_rowcount
    deleted = 0
    ids = list(ids)
    for start in range(0, len(ids), 500):
        chunk = tuple(ids[start:start + 500])
        marks = ','.join('?' * len(chunk))
        execute_rowcount(f'DELETE FROM snapshot_cve WHERE snapshot_id IN ({marks})', chunk)
        execute_rowcount(f'DELETE FROM cve_scan_state WHERE snapshot_id IN ({marks})', chunk)
        deleted += execute_rowcount(f'DELETE FROM snapshots WHERE id IN ({marks})', chunk)
    return deleted


def cleanup_snapshots(per_group: Optional[int] = None) -> dict:
    """按 (source_id, path_id, version_branch, package_type) 每组保留最新 N 条快照。

    path_id 必须参与分组：NSFocus 多 chain（海光/飞腾/鲲鹏/…）共享同一升级文件，
    同一文件按 path_id 存多条；漏掉 path_id 会把跨 chain 行合并成一组，误删后
    下次采集重新入库形成 phantom-新增。
    """
    from src.models.database import query
    if per_group is None:
        cfg = query("SELECT value FROM system_settings WHERE key = 'snapshots_per_group'")
        per_group = int(cfg[0]['value']) if cfg else 5
    before = query("SELECT COUNT(*) AS c FROM snapshots")[0]['c']
    rows = query("""
        SELECT id FROM (
            SELECT id,
                   ROW_NUMBER() OVER (
                       PARTITION BY source_id, path_id, version_branch, package_type
                       ORDER BY published_at DESC
                   ) AS rn
            FROM snapshots
        ) ranked
        WHERE rn > ?
          AND id NOT IN (
              SELECT snapshot_id FROM delivery_log WHERE snapshot_id IS NOT NULL
          )
          AND id NOT IN (
              SELECT snapshot_id FROM digest_queue WHERE snapshot_id IS NOT NULL
          )
          AND id NOT IN (
              SELECT snapshot_id FROM delayed_queue WHERE snapshot_id IS NOT NULL
          )
    """, (per_group,))
    deleted = _delete_snapshots_with_children(r['id'] for r in rows)
    after = query("SELECT COUNT(*) AS c FROM snapshots")[0]['c']
    return {'before': before, 'deleted': deleted, 'after': after,
            'per_group': per_group}


def _run_db_cleanup():
    """清理过期数据：
      - heartbeat_log: 已废弃，全量清空
      - audit_log: 保留 30 天
      - delivery_log: 保留 90 天（失败记录 180 天）
      - system_event_log: 已解决/INFO 180 天，未解决告警 365 天
    仅清理，不抛异常，由 scheduler 启动和定时任务调用。

    每次执行结束（或异常）后通过 emit_cleanup_summary 发送一条系统事件，
    在 system_event_log 留痕 + 按系统事件配置通知渠道。"""
    from src.models.database import execute, query, execute_rowcount
    from src.models.audit import cleanup_old
    from src.models.subscription import clear_history
    logger = get_logger('cleanup')

    # 收集每步执行情况，最后统一发系统事件
    summary = {
        'started_at': datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S'),
        'steps': [],
        'errors': [],
    }

    def _record_step(name: str, ok: bool, detail: str, **extra):
        summary['steps'].append({
            'name': name,
            'ok': ok,
            'detail': detail,
            **extra,
        })

    try:
        # 1. heartbeat_log 已废弃，直接清空
        count = execute("DELETE FROM heartbeat_log") or 0
        if count > 0:
            logger.info('heartbeat_log 清空: %d 条', count)
        else:
            logger.debug('heartbeat_log 无数据')
        _record_step('heartbeat_log', True, f'清理 {count} 条', deleted=count)
    except Exception as e:
        logger.warning('heartbeat_log 清空失败: %s', e)
        summary['errors'].append(f'heartbeat_log: {e}')
        _record_step('heartbeat_log', False, str(e))

    try:
        # 2. audit_log 保留 30 天
        before = query("SELECT COUNT(*) as c FROM audit_log")[0]['c']
        cleanup_old(days=30)
        after = query("SELECT COUNT(*) as c FROM audit_log")[0]['c']
        logger.info('audit_log 清理完成: 清理前 %d 条，保留 %d 条（30天）', before, after)
        _record_step('audit_log', True, f'清理前 {before} 条，保留 {after} 条（30天）',
                     before=before, after=after, deleted=before - after)
    except Exception as e:
        logger.warning('audit_log 清理失败: %s', e)
        summary['errors'].append(f'audit_log: {e}')
        _record_step('audit_log', False, str(e))

    try:
        # 3. delivery_log 保留 90 天
        before = query("SELECT COUNT(*) as c FROM delivery_log")[0]['c']
        cleared = clear_history(older_than_days=90)
        after = query("SELECT COUNT(*) as c FROM delivery_log")[0]['c']
        logger.info('delivery_log 清理完成: 清理前 %d 条，删除 %d 条，保留 %d 条（90天）',
                     before, cleared, after)
        _record_step('delivery_log', True,
                     f'清理前 {before} 条，删除 {cleared} 条，保留 {after} 条（90天）',
                     before=before, after=after, deleted=cleared)
    except Exception as e:
        logger.warning('delivery_log 清理失败: %s', e)
        summary['errors'].append(f'delivery_log: {e}')
        _record_step('delivery_log', False, str(e))

    try:
        # 3b. delivery_log 失败行保留 180 天（没有 created_at 的历史行不动）
        from src.models.subscription import cleanup_failed_delivery_log
        removed_failed = cleanup_failed_delivery_log(older_than_days=180)
        logger.info('delivery_log 失败行清理完成: 删除 %d 条（180天）', removed_failed)
        _record_step('delivery_failed', True,
                     f'删除 {removed_failed} 条（180天，仅 failed）',
                     deleted=removed_failed)
    except Exception as e:
        logger.warning('delivery_log 失败行清理失败: %s', e)
        summary['errors'].append(f'delivery_failed: {e}')
        _record_step('delivery_failed', False, str(e))

    try:
        # 4. digest_queue 只清已发送/已取消的 90 天前记录。
        #    pending 是未投递包的 outbox,不能删。
        from src.models.subscription import cleanup_digest_queue
        before = query("SELECT COUNT(*) as c FROM digest_queue")[0]['c']
        removed = cleanup_digest_queue(older_than_days=90)
        after = query("SELECT COUNT(*) as c FROM digest_queue")[0]['c']
        logger.info('digest_queue 清理完成: 清理前 %d 条，删除 %d 条（90天，仅 sent/cancelled）',
                     before, removed)
        _record_step('digest_queue', True,
                     f'清理前 {before} 条，删除 {removed} 条（90天，仅 sent/cancelled）',
                     before=before, after=after, deleted=removed)
    except Exception as e:
        logger.warning('digest_queue 清理失败: %s', e)
        summary['errors'].append(f'digest_queue: {e}')
        _record_step('digest_queue', False, str(e))

    try:
        # 5. system_event_log 保留：已解决 / INFO 180 天，未解决告警 365 天。
        #    未解决告警给足处理窗口，避免老事件无限增长或静默丢失。
        from src.models.event_log import cleanup_old_events
        before = query("SELECT COUNT(*) as c FROM system_event_log")[0]['c']
        removed = cleanup_old_events(resolved_days=180, info_days=180,
                                     unresolved_days=365)
        after = query("SELECT COUNT(*) as c FROM system_event_log")[0]['c']
        logger.info('system_event_log 清理完成: 清理前 %d 条，删除 %d 条'
                    '（已解决/INFO 180天，未解决 365天）', before, removed)
        _record_step('event_log', True,
                     f'清理前 {before} 条，删除 {removed} 条'
                     '（已解决/INFO 180天，未解决 365天）',
                     before=before, after=after, deleted=removed)
    except Exception as e:
        logger.warning('system_event_log 清理失败: %s', e)
        summary['errors'].append(f'event_log: {e}')
        _record_step('event_log', False, str(e))

    try:
        # 6. snapshots: 按 (source_id, path_id, version_branch, package_type) 分组，
        #    每组保留 N 条最新快照。
        stats = cleanup_snapshots()
        logger.info('snapshots 清理完成: 清理前 %d 条，删除 %d 条，保留 %d 条，每组上限 %d',
                    stats['before'], stats['deleted'], stats['after'], stats['per_group'])
        _record_step('snapshots', True,
                     f"清理前 {stats['before']} 条，删除 {stats['deleted']} 条，"
                     f"保留 {stats['after']} 条，每组上限 {stats['per_group']}",
                     before=stats['before'],
                     after=stats['after'],
                     deleted=stats['deleted'], per_group=stats['per_group'])
    except Exception as e:
        logger.warning('snapshots 清理失败: %s', e)
        summary['errors'].append(f'snapshots: {e}')
        _record_step('snapshots', False, str(e))

    try:
        # 7. CVE 关联与扫描状态跟随快照：快照被分组清理后，孤儿行不能残留。
        #    否则 snapshot_cve 会持续把已删快照里的 CVE 算进仪表盘候选。
        orphan_links = execute_rowcount(
            "DELETE FROM snapshot_cve "
            "WHERE NOT EXISTS (SELECT 1 FROM snapshots s WHERE s.id = snapshot_id)")
        orphan_scans = execute_rowcount(
            "DELETE FROM cve_scan_state "
            "WHERE NOT EXISTS (SELECT 1 FROM snapshots s WHERE s.id = snapshot_id)")
        logger.info('CVE 孤儿数据清理完成: snapshot_cve %d 条，cve_scan_state %d 条',
                    orphan_links, orphan_scans)
        _record_step('cve_orphans', True,
                     f'snapshot_cve {orphan_links} 条，cve_scan_state {orphan_scans} 条',
                     deleted=orphan_links + orphan_scans)
    except Exception as e:
        logger.warning('CVE 孤儿数据清理失败: %s', e)
        summary['errors'].append(f'cve_orphans: {e}')
        _record_step('cve_orphans', False, str(e))

    try:
        # 8. 附件缓存：按有效期和容量上限清理
        from src.notifiers import attachment_cache
        cache_result = attachment_cache.cleanup()
        logger.info('附件缓存清理完成: 删除 %d 个文件，释放 %d KB',
                    cache_result['removed'], cache_result['freed'] // 1024)
        _record_step('attachment_cache', True,
                     f"删除 {cache_result['removed']} 个文件，释放 {cache_result['freed'] // 1024}KB",
                     deleted=cache_result['removed'], freed=cache_result['freed'])
    except Exception as e:
        logger.warning('附件缓存清理失败: %s', e)
        summary['errors'].append(f'attachment_cache: {e}')
        _record_step('attachment_cache', False, str(e))

    # ── 发送清理汇总系统事件 ──
    try:
        from src.core.event_handler import emit_cleanup_summary
        summary['finished_at'] = datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S')
        summary['ok'] = len(summary['errors']) == 0
        emit_cleanup_summary(summary)
    except Exception as e:
        logger.warning(f'清理汇总事件发送失败: {e}')




# ── 0-items 诊断:对比 url→hash 与 DB 中上次记录的 ──────────────────
def _build_zero_items_diag(summary: dict, existing_sources: dict,
                            zero_hashes_by_name: dict) -> None:
    """填充 summary['zero_items'] + UPDATE content_sources.config(仅 hash 变化时)。

    zero_hashes_by_name: {name: {url: hash}}   本次扫描 0 items 产品的 url→hash
    existing_sources:    {name: src_row}      从 list_content_sources 来
    summary:             dict                  会被原地修改 zero_items

    写入策略:仅当 current_hashes != stored_hashes 时 UPDATE content_sources.config,
    减少不必要的写。用 WHERE id=? AND json_extract(config,'$.quick_zero_hashes') != ?
    让 SQLite 自己判断。"""
    import json as _json
    from src.models.database import query as _db_q, execute as _db_e

    diag_list = []
    for name, curr_hashes in zero_hashes_by_name.items():
        if name not in existing_sources:
            continue
        src_id = existing_sources[name]['id']

        # 始终从 DB 读最新 config(existing_sources 里的可能 stale)
        stored = {}
        cfg = {}
        try:
            row = _db_q("SELECT config FROM content_sources WHERE id = ?", (src_id,))
            if row:
                cfg_raw = row[0].get('config') or '{}'
                cfg = _json.loads(cfg_raw) if cfg_raw.strip() else {}
                stored = cfg.get('quick_zero_hashes', {})
        except Exception:
            stored = {}

        changed = []
        stable = []
        first_seen = False
        for url, h in curr_hashes.items():
            prev = stored.get(url)
            if prev is None:
                first_seen = True
                changed.append({'url': url, 'hash': h, 'prev': None, 'first_seen': True})
            elif prev != h:
                changed.append({'url': url, 'hash': h, 'prev': prev, 'first_seen': False})
            else:
                stable.append(url)

        # 仅当本次 hash 集合与上次不同才写 DB(避免无意义 UPDATE)
        curr_key = sorted(curr_hashes.items())
        stored_key = sorted(stored.items())
        if curr_key != stored_key:
            new_cfg = dict(cfg) if isinstance(cfg, dict) else {}
            new_cfg['quick_zero_hashes'] = curr_hashes
            try:
                _db_e(
                    "UPDATE content_sources SET config = ? WHERE id = ?",
                    (_json.dumps(new_cfg, ensure_ascii=False), src_id)
                )
            except Exception as e:
                logger.warning(f'zero_items diag write fail for {name}: {e}')

        diag_list.append({
            'name': name,
            'changed_urls': changed,
            'stable_count': len(stable),
            'first_seen': first_seen and not stored,
        })

    summary['zero_items'] = diag_list
    n_changed = sum(1 for d in diag_list if d['changed_urls'])
    logger.info(f'Zero-items diagnostic: {len(diag_list)} products, '
                f'{n_changed} have hash changes, '
                f'{sum(1 for d in diag_list if d["first_seen"])} first-time records')
