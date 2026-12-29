"""System routes: log viewer, log level control, manual collection trigger."""

from src.core.logger import get_log_dir, log_audit
import glob
import hashlib
import json
import os
import re
import sqlite3
import threading
from datetime import datetime
from flask import Blueprint, request, jsonify, g

from src.web.auth import require_auth
from src.collectors.nsfocus import PRODUCTS

bp = Blueprint('system', __name__, url_prefix='/api/system')
_refresh_pool = None  # ThreadPoolExecutor for pkg-type refresh, lazy init
# Stage 2 (discover_package_types) 并发 worker 数 — 保守起步,后续按绿盟风控观察调整
DISCOVER_STAGE2_WORKERS = 3
_auto_discover_state = None  # {active, phase, progress, total, log_lines, result}
_auto_discover_lock = None
_confirm_state = None  # {active, phase, log_lines, result, error}
_confirm_lock = None

# ── Temp file for discover result persistence ─────────────────────────
# Compute project root from this module's location (src/web/routes/)
# Need 3 levels up to reach project root from src/web/routes/
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
_PENDING_FILE = os.path.join(_PROJECT_ROOT, 'data', 'discover_pending.json')

# ── Dedicated discover/confirm log file ──────────────────────────────
# 用 RotatingFileHandler(10MB/份 × 5 份备份),与 _audit 同款模式。
# 老实现是 open('a') 追加,跑久了会膨胀到几十 MB 还无法清理。
_disc_logger = None
_DISC_LOG_FILE = os.path.join(_PROJECT_ROOT, 'data', 'discover.log')

# app.log 实际格式: "2026-11-10 16:54:24 [ERROR] monitor.detector: ..."
# 兼容可能带 ISO 'T' 分隔符的外部日志
_LOG_ALERT_RE = re.compile(
    r'^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})\s+\[(ERROR|WARNING)\]\s?(.*)$'
)
_LOG_TAIL_BYTES = 1024 * 1024
# 生产 app.log 约 950 行/小时, 4000 行≈4h, 覆盖面板的 2h 口径且留余量
_LOG_TAIL_LINES = 4000


def _tail_lines(log_file: str, max_lines: int = _LOG_TAIL_LINES) -> list:
    """只读文件尾部,避免把整个 10MB app.log readlines 进内存。"""
    try:
        with open(log_file, 'r', encoding='utf-8', errors='replace') as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - _LOG_TAIL_BYTES))
            return f.read().splitlines()[-max_lines:]
    except OSError:
        return []


def _scan_recent_log_alerts(log_file: str, cutoff, tail_lines: int = _LOG_TAIL_LINES, limit: int = 20) -> list:
    """从 app.log 尾部聚合 cutoff 之后的 WARNING/ERROR,供仪表盘运维健康卡使用。"""
    alerts = []
    for line in _tail_lines(log_file, tail_lines):
        m = _LOG_ALERT_RE.match(line)
        if not m:
            continue
        try:
            if datetime.fromisoformat(m.group(1)) < cutoff:
                continue
        except (ValueError, TypeError):
            pass
        level = m.group(2)
        msg = line.strip()
        if '关键字段' in msg or '字段缺失' in msg or 'empty' in msg.lower() or 'null' in msg.lower():
            kind = 'field_missing'
        elif '采集失败' in msg or 'Collection failed' in msg:
            kind = 'collection_failed'
        elif 'Session' in msg and ('expired' in msg or 'exhausted' in msg):
            kind = 'session_error'
        elif '解析' in msg or 'parse' in msg.lower():
            kind = 'parse_error'
        else:
            kind = 'other'
        alerts.append({'level': level, 'kind': kind, 'msg': msg[-200:]})
    return alerts[-limit:]


def _disc_log_path():
    """返回当前 discover.log 文件路径(供 _disc_log lazy init 用)。"""
    return _DISC_LOG_FILE

def _disc_log(msg, prefix='[auto_discover]'):
    """Append a timestamped line to data/discover.log (rotating, max 10MB × 5 backups)."""
    global _disc_logger
    try:
        if _disc_logger is None:
            import logging as _logging
            from logging.handlers import RotatingFileHandler
            _disc_logger = _logging.getLogger('disc.file')
            _disc_logger.setLevel(_logging.INFO)
            _disc_logger.propagate = False  # 避免冒泡到 root logger
            handler = RotatingFileHandler(_DISC_LOG_FILE, maxBytes=10_000_000, backupCount=5, encoding='utf-8')
            handler.setFormatter(_logging.Formatter('%(asctime)s %(message)s', datefmt='%Y-%m-%d %H:%M:%S'))
            _disc_logger.addHandler(handler)
        _disc_logger.info(f'{prefix} {msg}')
    except Exception:
        pass

def _load_pending():
    """Load pending discover result from temp file, or None."""
    try:
        import json as _json
        if os.path.exists(_PENDING_FILE):
            with open(_PENDING_FILE, 'r', encoding='utf-8') as f:
                d = _json.load(f)
            if isinstance(d, dict) and 'result' in d:
                return d
    except Exception:
        pass
    return None

def _save_pending(result):
    """Write discover result to temp file for service-restart resilience."""
    try:
        import json as _json
        os.makedirs(os.path.dirname(_PENDING_FILE), exist_ok=True)
        with open(_PENDING_FILE, 'w', encoding='utf-8') as f:
            _json.dump({'saved_at': __import__('datetime').datetime.utcnow().isoformat() + 'Z',
                        'result': result}, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def _clear_pending():
    """Remove pending file after successful confirm or discard."""
    try:
        if os.path.exists(_PENDING_FILE):
            os.remove(_PENDING_FILE)
    except Exception:
        pass

# ── Service-startup recovery ─────────────────────────────────────────
# _auto_discover_lock is lazy-initialized in route handlers (POST /products/discover).
# No module-level Lock() here — would mask the lazy-init contract and leave the
# DELETE /products/discover/confirm route unprotected if service starts and
# immediately receives a DELETE before any POST.
_pending = _load_pending()
if _pending:
    _auto_discover_state = {
        'active': False,
        'phase': 'done',
        'result': _pending['result'],
        'progress': 0,
        'total': 0,
        'log_lines': ['[已从临时文件恢复发现结果，服务重启前未执行确认]'],
        'is_stale': True,  # mark as stale so UI can show banner
    }
    _disc_log('service started: restored pending result from temp file', '[auto_discover]')


def _get_refresh_pool():
    global _refresh_pool
    if _refresh_pool is None:
        from concurrent.futures import ThreadPoolExecutor
        _refresh_pool = ThreadPoolExecutor(max_workers=1)
    return _refresh_pool


def _audit(action: str, details: dict = None):
    """委托统一审计实现（src.core.logger.log_audit），不再各自维护审计 handler。"""
    ip = request.headers.get('X-Forwarded-For', request.remote_addr) or ''
    log_audit(action, user_id=getattr(g, 'user_id', '?'), ip=ip, details=details)


# ── Log file listing ──────────────────────────────────────────────

@bp.route('/log-files', methods=['GET'])
@require_auth
def list_log_files():
    """List available log files with size and modification time."""
    from src.core.logger import get_log_dir
    import os
    log_dir = get_log_dir()
    files = []
    seen = set()
    # 活跃日志及其轮转备份（当前文件在前，按文件名排序）
    patterns = ['app.log', 'access.log', 'audit.log', 'heartbeat.log', 'log_scanner.log',
                'service.log', 'service_error.log',
                'app.log.*', 'access.log.*', 'audit.log.*', 'heartbeat.log.*',
                'log_scanner.log.*', 'service.log.*', 'service_error.log.*']
    for pat in patterns:
        for path in sorted(glob.glob(os.path.join(log_dir, pat))):
            name = os.path.basename(path)
            if name in seen:
                continue
            seen.add(name)
            base = name[:-3] if name.endswith('.gz') else name
            base = re.sub(r'\.\d+$', '', base)
            try:
                st = os.stat(path)
                files.append({
                    'name': name,
                    'base': base,
                    'kind': 'active' if name == base else 'rotated',
                    'size': st.st_size,
                    'size_human': _fmt_size(st.st_size),
                    'modified': _fmt_time(st.st_mtime),
                })
            except OSError:
                pass
    return {'code': 0, 'data': {'files': files, 'log_dir': log_dir}}


# ── Log tail ──────────────────────────────────────────────────────

@bp.route('/logs', methods=['GET'])
@require_auth
def tail_logs():
    """Tail the last N matching lines of a log file.

    Query params:
        file      - log file name (default: app.log); rotated backups such as
                    app.log.1 or service_error.log.3.gz are readable too
        lines     - matched lines to return (default: 200, max: 5000)
        level     - filter level: DEBUG, INFO, WARNING, ERROR (default: all)
        q         - case-insensitive keyword include filter
        exclude   - case-insensitive keyword exclude filter
        order     - asc (oldest first, for log viewer) | desc (newest first, default)
        since_ts  - ISO timestamp cursor; since_inclusive=1 includes lines at the timestamp
        source_id - only return lines mentioning this source_id (single-product banner)
        mask      - 1 (default) masks tokens/cookies/emails, 0 returns raw text

    Filtering happens while scanning backwards, so a level/keyword filter does not
    return a misleading empty result just because the last N lines had no match.
    """
    from src.core.logger import get_log_dir, get_current_level, get_debug_restore_info
    filename = request.args.get('file', 'app.log')
    if not _is_valid_log_filename(filename):
        return {'code': 400, 'message': 'Invalid filename'}, 400
    try:
        n = int(request.args.get('lines', 200))
    except (TypeError, ValueError):
        n = 200
    n = max(1, min(n, 5000))
    level_filter = request.args.get('level', '').upper()
    if level_filter not in ('DEBUG', 'INFO', 'WARNING', 'ERROR'):
        level_filter = ''
    q = request.args.get('q', '').strip()[:200]
    exclude = request.args.get('exclude', '').strip()[:200]
    since_ts = request.args.get('since_ts', '').strip()[:32]
    since_inclusive = request.args.get('since_inclusive', '').lower() in ('1', 'true', 'yes')
    source_id = request.args.get('source_id', '').strip()[:32]
    order = 'asc' if request.args.get('order', 'desc').lower() == 'asc' else 'desc'
    mask = request.args.get('mask', '1').lower() not in ('0', 'false', 'no')

    filepath = os.path.join(get_log_dir(), filename)
    if not os.path.exists(filepath):
        return {'code': 404, 'message': f'Log file not found: {filename}'}, 404

    result = _query_log_lines(
        filepath, filename, n=n, level_filter=level_filter,
        q=q, exclude=exclude, since_ts=since_ts,
        since_inclusive=since_inclusive, source_id=source_id,
        order=order, mask=mask,
    )

    debug_info = get_debug_restore_info() or {}
    return {
        'code': 0,
        'data': {
            'file': filename,
            'lines': result['lines'],
            'total': len(result['lines']),
            'matched': result['matched'],
            'scanned': result['scanned'],
            'scan_limited': result['scan_limited'],
            'requested': n,
            'level': level_filter or 'ALL',
            'current_log_level': get_current_level(),
            'auto_restore_at': debug_info.get('auto_restore_at'),
            'seconds_remaining': debug_info.get('seconds_remaining'),
            'source_id': source_id or None,
            'since_ts': since_ts or None,
            'order': order,
            'masked': mask,
        }
    }


@bp.route('/logs/download', methods=['GET'])
@require_auth
def download_log():
    """Download a masked log file, or the current filtered view (view=1)."""
    from flask import Response
    from src.core.logger import get_log_dir

    filename = request.args.get('file', 'app.log')
    if not _is_valid_log_filename(filename):
        return {'code': 400, 'message': 'Invalid filename'}, 400
    filepath = os.path.join(get_log_dir(), filename)
    if not os.path.exists(filepath):
        return {'code': 404, 'message': f'Log file not found: {filename}'}, 404

    view = request.args.get('view', '0').lower() in ('1', 'true', 'yes')
    if view:
        try:
            n = max(1, min(int(request.args.get('lines', 200)), 5000))
        except (TypeError, ValueError):
            n = 200
        level_filter = request.args.get('level', '').upper()
        if level_filter not in ('DEBUG', 'INFO', 'WARNING', 'ERROR'):
            level_filter = ''
        result = _query_log_lines(
            filepath, filename, n=n, level_filter=level_filter,
            q=request.args.get('q', '').strip()[:200],
            exclude=request.args.get('exclude', '').strip()[:200],
            since_ts=request.args.get('since_ts', '').strip()[:32],
            since_inclusive=False,
            source_id=request.args.get('source_id', '').strip()[:32],
            order='asc' if request.args.get('order', 'asc').lower() == 'asc' else 'desc',
            mask=True,
        )
        content = '\n'.join(result['lines']) + ('\n' if result['lines'] else '')
        download_name = filename
    else:
        # Full file: plain text, always masked. .gz is expanded so the browser
        # receives a readable .log download rather than an opaque archive.
        try:
            if filename.endswith('.gz'):
                import gzip
                with gzip.open(filepath, 'rt', encoding='utf-8', errors='replace') as f:
                    raw_lines = f.read().splitlines()
            else:
                with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
                    raw_lines = f.read().splitlines()
        except (OSError, EOFError):
            return {'code': 500, 'message': 'Failed to read log file'}, 500
        content = '\n'.join(_mask_sensitive_log_line(l) for l in raw_lines)
        if content:
            content += '\n'
        download_name = filename[:-3] if filename.endswith('.gz') else filename

    _audit('log_download', {'file': filename, 'view': view})
    resp = Response(content.encode('utf-8'), content_type='text/plain; charset=utf-8')
    resp.headers['Content-Disposition'] = f'attachment; filename="{download_name}"'
    resp.headers['Cache-Control'] = 'no-store'
    return resp


# ── Log level control ─────────────────────────────────────────────

@bp.route('/log-level', methods=['GET', 'POST'])
@require_auth
def control_log_level():
    """GET: return current log level. POST: set log level.
    
    POST body: {"level": "DEBUG", "auto_restore_minutes": 30}
    """
    from src.core.logger import get_current_level, get_debug_restore_info, set_log_level

    if request.method == 'GET':
        debug_info = get_debug_restore_info() or {}
        return {'code': 0, 'data': {
            'level': get_current_level(),
            'auto_restore_at': debug_info.get('auto_restore_at'),
            'seconds_remaining': debug_info.get('seconds_remaining'),
        }}

    body = request.get_json(silent=True) or {}
    level = body.get('level', 'INFO').upper()
    if level not in ('DEBUG', 'INFO', 'WARNING', 'ERROR'):
        return {'code': 400, 'message': 'Invalid level. Use: DEBUG, INFO, WARNING, ERROR'}, 400

    auto_restore = int(body.get('auto_restore_minutes', 30))
    new_level = set_log_level(level, auto_restore_minutes=auto_restore)
    _audit('log_level_change', {'level': new_level, 'auto_restore': auto_restore})
    debug_info = get_debug_restore_info() or {}

    return {
        'code': 0,
        'data': {
            'level': new_level,
            'auto_restore_minutes': auto_restore if new_level == 'DEBUG' else None,
            'auto_restore_at': debug_info.get('auto_restore_at'),
            'seconds_remaining': debug_info.get('seconds_remaining'),
        },
        'message': f'Log level set to {new_level}' +
                   (f' (auto-restore INFO in {auto_restore}min)' if new_level == 'DEBUG' else ''),
    }


# ── Manual collection trigger ─────────────────────────────────────

import threading

_collect_thread = None


@bp.route('/restart', methods=['POST'])
@require_auth
def restart_service():
    """Request a systemd restart only when the fixed unit owns this process."""
    import logging
    import subprocess
    import time as _time

    unit = 'nsfocus-monitor.service'
    logger = logging.getLogger('system_routes')
    try:
        result = subprocess.run(
            ['systemctl', 'show', '--property=MainPID', '--value', unit],
            capture_output=True, text=True, check=True, timeout=5, shell=False,
        )
    except (OSError, subprocess.SubprocessError):
        logger.warning('Unable to verify systemd service ownership')
        return {'code': 503, 'message': '无法确认 systemd 服务状态，未提交重启请求'}, 503

    if result.stdout.strip() != str(os.getpid()):
        return {'code': 409, 'message': '当前进程不由目标 systemd 服务管理，无法重启'}, 409

    def _delayed_restart():
        _time.sleep(0.5)
        try:
            subprocess.run(
                ['systemctl', '--no-block', 'restart', unit],
                capture_output=True, text=True, check=True, timeout=10, shell=False,
            )
        except (OSError, subprocess.SubprocessError):
            # Never expose subprocess output or exception text in logs/responses.
            logger.error('Failed to submit systemd service restart request')

    try:
        t = threading.Thread(target=_delayed_restart, daemon=True)
        t.start()
    except RuntimeError:
        logger.error('Unable to schedule systemd service restart request')
        return {'code': 503, 'message': '无法安排服务重启，请稍后重试'}, 503
    return {'code': 0, 'message': '重启请求已接受，服务将尝试重启…'}


@bp.route('/collect', methods=['POST'])
@require_auth
def trigger_collect():
    """Manually trigger collection. Runs in background, returns immediately.
    
    Body: {"mode": "delta"|"full"}  (default: "delta")
    Poll /collect/progress for status updates.
    """
    global _collect_thread
    from src.core.scheduler import run_now, _is_running

    if _is_running:
        return {'code': 409, 'message': '采集正在进行中，请等待完成'}, 409

    body = request.get_json(silent=True) or {}
    mode = body.get('mode', 'delta')
    if mode not in ('delta', 'full', 'quick'):
        return {'code': 400, 'message': 'mode must be delta, full, or quick'}, 400

    _audit('manual_collect', {'mode': mode})

    # Run in background thread
    def _bg_run():
        from src.core.scheduler import run_now
        run_now(mode=mode)

    _collect_thread = threading.Thread(target=_bg_run, daemon=True)
    _collect_thread.start()

    return {
        'code': 0,
        'message': f'{mode} 采集已触发，请轮询 /collect/progress 查看进度',
        'data': {'mode': mode},
    }


@bp.route('/collect/progress', methods=['GET'])
@require_auth
def collect_progress():
    """Get real-time collection progress."""
    from src.core.scheduler import get_progress, get_status as sched_status
    progress = get_progress()
    status = sched_status()
    return {
        'code': 0,
        'data': {
            'progress': progress,
            'scheduler': status,
        }
    }


@bp.route('/collect/status', methods=['GET'])
@require_auth
def collect_status():
    """Get current scheduler/collector status."""
    from src.core.scheduler import get_status as sched_status
    return {'code': 0, 'data': sched_status()}


# ── Rate Limit Admin ──────────────────────────────────────────────

@bp.route('/rate-limits', methods=['GET'])
@require_auth
def list_rate_limits():
    """List all currently banned keys with remaining time."""
    from src.core.rate_limiter import get_all_bans
    bans = get_all_bans()
    return {'code': 0, 'data': {'bans': bans, 'total': len(bans)}}


@bp.route('/rate-limits/reset', methods=['POST'])
@require_auth
def reset_rate_limit():
    """Reset rate limit ban for a specific key, or all keys.

    Body: {"key": "email@example.com"}  — reset specific key
          {}                             — reset all
    """
    data = request.get_json() or {}
    key = data.get('key', None)
    from src.core.rate_limiter import clear_ban
    affected = clear_ban(key)
    _audit('rate_limit_reset', {'key': key, 'affected': affected})
    if key:
        return {'code': 0, 'message': f'已重置 {key} 的频率限制'}
    else:
        return {'code': 0, 'message': f'已重置全部频率限制 ({affected} 条)'}


@bp.route('/events', methods=['GET'])
@require_auth
def list_events():
    """事件中心 — 返回 system_event_log 事件列表

    支持过滤:severity / event_type / since_hours / unacked / state / limit / offset
    since_hours=0 表示不限时间；unacked=1 只看未确认(未读且未解决)事件
    state: open / acked / resolved（缺省返回全部）
    2026-09-01: 加 offset + total 用于弹窗表格分页
    """
    from src.models.database import query
    from src.models.event_log import EVENT_STATE_SQL
    # 先确保生命周期列存在(migration),否则后续 SQL 查询会失败
    _ensure_event_lifecycle_columns()

    severity = request.args.get('severity', '').strip()
    event_type = request.args.get('event_type', '').strip()
    q = request.args.get('q', '').strip()[:100]
    state = request.args.get('state', '').strip().lower()
    if state not in ('open', 'acked', 'resolved'):
        state = ''
    try:
        since_hours = int(request.args.get('since_hours', '24'))
    except (TypeError, ValueError):
        since_hours = 24
    unacked_only = request.args.get('unacked', '').lower() in ('1', 'true', 'yes')
    limit = min(int(request.args.get('limit', '50')), 500)
    offset = max(int(request.args.get('offset', '0')), 0)

    where = []
    params = []
    if since_hours > 0:
        where.append("datetime(created_at) >= datetime('now', ? || ' hours')")
        params.append(f'-{since_hours}')
    if unacked_only:
        where.append('acked_at IS NULL AND resolved_at IS NULL')
    if state == 'open':
        where.append('acked_at IS NULL AND resolved_at IS NULL')
    elif state == 'acked':
        where.append('acked_at IS NOT NULL AND resolved_at IS NULL')
    elif state == 'resolved':
        where.append('resolved_at IS NOT NULL')
    if severity:
        where.append('severity = ?')
        params.append(severity)
    if event_type:
        where.append('event_type = ?')
        params.append(event_type)
    if q:
        like = '%' + q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        where.append(
            "(message LIKE ? ESCAPE '\\' OR event_type LIKE ? ESCAPE '\\' "
            "OR COALESCE(product_name, '') LIKE ? ESCAPE '\\' "
            "OR COALESCE(source_url, '') LIKE ? ESCAPE '\\')"
        )
        params.extend([like, like, like, like])
    where_sql = ' AND '.join(where) or '1=1'

    sql = f"""SELECT id, event_type, severity, product_name, source_url,
                      rule_id, channel_id, channel_type, customer_id,
                      is_rollback, message, created_at, acked_at,
                      resolved_at, resolved_by,
                      {EVENT_STATE_SQL} AS state
               FROM system_event_log
               WHERE {where_sql}
               ORDER BY id DESC
               LIMIT {limit} OFFSET {offset}"""
    rows = query(sql, tuple(params))

    # 2026-09-01: 当前过滤条件下的总数(分页用)
    count_sql = f"""SELECT COUNT(*) AS cnt FROM system_event_log
                   WHERE {where_sql}"""
    total_row = query(count_sql, tuple(params))
    total = total_row[0]['cnt'] if total_row else 0

    counts_sql = """SELECT severity, COUNT(*) as cnt
                    FROM system_event_log
                    WHERE datetime(created_at) >= datetime('now', '-24 hours')
                      AND severity IN ('CRITICAL', 'ERROR', 'WARNING')
                      AND acked_at IS NULL
                      AND resolved_at IS NULL
                    GROUP BY severity"""
    counts_rows = query(counts_sql)
    counts = {'CRITICAL': 0, 'ERROR': 0, 'WARNING': 0, 'unread_total': 0}
    for r in counts_rows:
        sev = r['severity']
        cnt = r['cnt']
        if sev in counts:
            counts[sev] = cnt
            counts['unread_total'] += cnt
    type_rows = query("SELECT DISTINCT event_type FROM system_event_log "
                      "WHERE event_type IS NOT NULL AND event_type != '' ORDER BY event_type")
    event_types = [r['event_type'] for r in type_rows]

    return jsonify({
        'code': 0,
        'data': {
            'events': [dict(r) for r in rows],
            'unread_counts': counts,
            'event_types': event_types,
            'total': total,
            'limit': limit,
            'offset': offset,
        }
    })


@bp.route('/events/<int:event_id>/ack', methods=['POST'])
@require_auth
def ack_event(event_id):
    """标记单个事件已确认（已读不等于已解决）"""
    from src.models.database import execute
    from src.core.timeutil import utc_now_str
    if not _ensure_event_lifecycle_columns():
        return {'code': 500, 'message': '数据库迁移失败'}, 500
    execute(
        "UPDATE system_event_log SET acked_at = ? "
        "WHERE id = ? AND acked_at IS NULL AND resolved_at IS NULL",
        (utc_now_str(), event_id)
    )
    return {'code': 0, 'data': {'acked_id': event_id}}


@bp.route('/events/<int:event_id>/resolve', methods=['POST'])
@require_auth
def resolve_event_route(event_id):
    """标记单个事件已解决（已解决同时视为已读）"""
    from src.models.event_log import resolve_event
    if not _ensure_event_lifecycle_columns():
        return {'code': 500, 'message': '数据库迁移失败'}, 500
    resolved = resolve_event(event_id, resolved_by=f'user:{g.user_id}')
    _audit('event_resolve', {'event_id': event_id, 'resolved': resolved})
    return {'code': 0, 'data': {'resolved_id': event_id, 'resolved': resolved}}


@bp.route('/events/ack-all', methods=['POST'])
@require_auth
def ack_all_events():
    """批量标记未确认事件，支持 severity + since_hours 过滤（与列表视图一致）。"""
    from src.models.database import execute
    payload = request.get_json(silent=True) or {}
    severity_filter = payload.get('severity') or ''
    if not isinstance(severity_filter, str):
        severity_filter = ''
    severity_filter = severity_filter.strip()
    try:
        since_hours = int(payload.get('since_hours', 0))
    except (TypeError, ValueError):
        since_hours = 0
    since_hours = max(since_hours, 0)

    if not _ensure_event_lifecycle_columns():
        return {'code': 500, 'message': '数据库迁移失败'}, 500

    from src.core.timeutil import utc_now_str
    where = ['acked_at IS NULL', 'resolved_at IS NULL']
    params = []
    if severity_filter:
        where.append('severity = ?')
        params.append(severity_filter)
    if since_hours > 0:
        where.append("datetime(created_at) >= datetime('now', ? || ' hours')")
        params.append(f'-{since_hours}')

    execute(
        "UPDATE system_event_log SET acked_at = ? "
        "WHERE " + ' AND '.join(where),
        tuple([utc_now_str()] + params)
    )
    return {'code': 0, 'data': {
        'message': 'all acked',
        'severity': severity_filter or None,
        'since_hours': since_hours,
    }}


@bp.route('/events/resolve-all', methods=['POST'])
@require_auth
def resolve_all_events():
    """批量标记已解决，支持 severity / event_type / since_hours 过滤。"""
    from src.models.event_log import resolve_events
    payload = request.get_json(silent=True) or {}
    severity_filter = payload.get('severity') or ''
    if not isinstance(severity_filter, str):
        severity_filter = ''
    severity_filter = severity_filter.strip()
    event_type_filter = payload.get('event_type') or ''
    if not isinstance(event_type_filter, str):
        event_type_filter = ''
    event_type_filter = event_type_filter.strip()
    try:
        since_hours = int(payload.get('since_hours', 0))
    except (TypeError, ValueError):
        since_hours = 0
    since_hours = max(since_hours, 0)

    if not _ensure_event_lifecycle_columns():
        return {'code': 500, 'message': '数据库迁移失败'}, 500

    resolved = resolve_events(
        event_type=event_type_filter or None,
        severity=severity_filter or None,
        since_hours=since_hours or None,
        resolved_by=f'user:{g.user_id}',
    )
    _audit('event_resolve_all', {
        'severity': severity_filter or None,
        'event_type': event_type_filter or None,
        'since_hours': since_hours,
        'resolved': resolved,
    })
    return {'code': 0, 'data': {
        'message': 'all resolved',
        'resolved': resolved,
        'severity': severity_filter or None,
        'event_type': event_type_filter or None,
        'since_hours': since_hours,
    }}


_LIFECYCLE_COLUMNS = ('acked_at', 'resolved_at', 'resolved_by')


def _ensure_event_lifecycle_columns() -> bool:
    """确保 system_event_log 有 acked_at / resolved_at / resolved_by 列(轻量 migration)"""
    try:
        from src.models.database import query, execute
        for col in _LIFECYCLE_COLUMNS:
            cols = query("PRAGMA table_info(system_event_log)")
            # 2026-08-26: query() 返回 [dict(row)] 格式,字段名 'name' (不是 tuple 索引 1)
            if any(c.get('name') == col for c in cols):
                continue
            execute(f"ALTER TABLE system_event_log ADD COLUMN {col} TEXT")
        cols = {c.get('name') for c in query("PRAGMA table_info(system_event_log)")}
        missing = [c for c in _LIFECYCLE_COLUMNS if c not in cols]
        if missing:
            import logging
            logging.getLogger('api.events').warning(
                f'event lifecycle columns not visible after ALTER: {missing}')
            return False
        return True
    except Exception as e:
        import logging
        logging.getLogger('api.events').warning(
            f'add event lifecycle columns failed: {e}', exc_info=True)
        return False


def _ensure_event_ack_column() -> bool:
    """向后兼容旧调用方：确保生命周期列存在。"""
    return _ensure_event_lifecycle_columns()


@bp.route('/version', methods=['GET'])
@require_auth
def version_info():
    """Return version/build identification for the running process.

    返回的数据足够唯一标识当前实例:
    - git commit + branch + dirty 标志(开发环境)
    - 或 exe mtime/size hash + 路径(PyInstaller onefile 兜底)
    - Python version / platform / frozen 标志 / data_dir / 进程启动时间

    前端"关于"按钮消费此端点。
    """
    from flask import current_app
    info = current_app.config.get('VERSION_INFO') or {}
    if not info:
        # Fallback if app.config wasn't populated (shouldn't happen in normal boot)
        from src.core.version import get_version_info
        info = get_version_info()
    return {'code': 0, 'data': info}


@bp.route('/health', methods=['GET'])
@require_auth
def health_check():
    """一站式运维健康视图：Session状态 / 采集结果 / 队列积压 / 限流 / 异常摘要"""
    from src.models.user_session import count_by_status, get_expired_active_count
    from src.models.database import query
    from src.core.scheduler import get_status as sched_status
    from src.core.rate_limiter import get_all_bans
    import logging, re
    from datetime import datetime, timedelta

    # ── 1. Session 状态 ─────────────────────────────────────
    active = count_by_status('active')
    total_sessions = active + count_by_status('expired') + count_by_status('unknown')
    expired_active = get_expired_active_count()

    session_detail = query(
        "SELECT id, status, heartbeat_status, last_heartbeat_at, heartbeat_count "
        "FROM user_sessions ORDER BY last_heartbeat_at DESC LIMIT 5"
    )

    # ── 2. 调度器状态 ───────────────────────────────────────
    sch = sched_status()

    # last_run = 最近一次 cycle 完成时间(quick 优先,full 兜底)
    # 注意:不再从 content_sources.last_collected_at 取,那是"任意产品最近被采集时间",
    # 采集中会被当前产品刷新,会让用户误以为"刚刚跑完了一次 cycle"
    # 采集中时(sch.is_running=true 且没完成)= None → 前端仪表盘显示"采集中…"

    scheduler = {
        'enabled': sch.get('enabled', False),
        'is_running': sch.get('is_running', False),
        'current_mode': sch.get('current_mode', ''),
        'last_run': sch.get('last_run'),  # None if never ran OR collection in progress
        'last_full_run': sch.get('last_full_run'),
        'last_quick_run': sch.get('last_quick_run'),
        'next_run': sch.get('next_run'),
        'interval_hours': sch.get('interval_hours', 4),
    }

    # ── 3. 推送队列积压（delayed_queue pending 数量）────────
    queue_rows = query(
        "SELECT COUNT(*) as cnt FROM delayed_queue WHERE status = 'pending'"
    )
    queue_pending = queue_rows[0]['cnt'] if queue_rows else 0

    # push_after 一律存 UTC（compute_push_time() 用 utc_now()），与 datetime('now') 比较。
    queue_overdue = query(
        "SELECT COUNT(*) as cnt FROM delayed_queue "
        "WHERE status = 'pending' AND datetime(push_after) < datetime('now')"
    )
    queue_overdue_count = queue_overdue[0]['cnt'] if queue_overdue else 0

    # ── 4. 限流状态 ──────────────────────────────────────────
    bans = get_all_bans()

    # email_rate_counters 当前使用量（今日桶）
    from datetime import datetime as dt
    today_bucket = dt.utcnow().strftime('%Y-%m-%d')
    email_counts = query(
        "SELECT key, count FROM email_rate_counters WHERE bucket = ?",
        (today_bucket,)
    )
    email_rates = [{'key': r['key'], 'count': r['count']} for r in email_counts]

    # last_collect_at 从 content_sources 表读取（最准确，不依赖内存）
    product_health = query("""
        SELECT c.name, c.id,
               c.last_collected_at,
               c.health_status,
               c.is_active,
               COUNT(s.id) as snap_count
        FROM content_sources c
        LEFT JOIN snapshots s ON s.source_id = c.id AND s.status = 'active'
        WHERE c.source_type = 'nsfocus'
        GROUP BY c.id
        ORDER BY c.last_collected_at DESC
        LIMIT 20
    """)
    product_health_list = [dict(row) for row in product_health] if product_health else []
 
    # ── 5. 采集异常摘要（从 app.log 聚合最近2小时的 WARNING/ERROR）────────
    异常日志 = []
    try:
        log_file = os.path.join(get_log_dir(), 'app.log')
        if os.path.exists(log_file):
            cutoff = datetime.utcnow() - timedelta(hours=2)
            异常日志 = _scan_recent_log_alerts(log_file, cutoff)
    except Exception:
        pass

    # 今日推送统计
    today_push = query(
        "SELECT COUNT(*) as total, "
        "SUM(CASE WHEN delivery_status='sent' THEN 1 ELSE 0 END) as success, "
        "SUM(CASE WHEN delivery_status='failed' THEN 1 ELSE 0 END) as failed "
        "FROM delivery_log WHERE date(sent_at) = date('now')"
    )
    push_today = {
        'total': today_push[0]['total'] or 0,
        'success': today_push[0]['success'] or 0,
        'failed': today_push[0]['failed'] or 0,
    } if today_push else {'total': 0, 'success': 0, 'failed': 0}

    # 活跃快照数
    snap_count = query("SELECT COUNT(*) as cnt FROM snapshots WHERE status='active'")
    active_snapshots = snap_count[0]['cnt'] if snap_count else 0

    return {'code': 0, 'data': {
        'session': {
            'active': active,
            'total': total_sessions,
            'expired_active': expired_active,   # 活跃但已过期（保活失败）
            'detail': [dict(s) for s in session_detail],
        },
        'scheduler': scheduler,
        'queue': {
            'pending': queue_pending,
            'overdue': queue_overdue_count,      # 应发未发（超过 push_after 时间）
        },
        'rate_limits': {
            'bans': bans,                         # 当前被封禁的 key
            'email_rates': email_rates,           # 今日邮件计数
        },
        'push_today': push_today,
        'push_success_rate': round(push_today['success'] / push_today['total'] * 100) if push_today['total'] > 0 else 0,
        'active_snapshots': active_snapshots,
        'product_health': product_health_list,
        '异常日志': 异常日志[-20:],              # 最近2小时内最多20条
    }}


# ── Product Management ────────────────────────────────────────

VALID_STRATEGIES = ('standard', 'recursive')


@bp.route('/products', methods=['GET'])
@require_auth
def list_products():
    """List all nsfocus products from DB with full metadata."""
    from src.models.snapshot import list_sources
    products = list_sources('nsfocus')
    return {
        'code': 0,
        'data': {
            'products': [_product_safe(p) for p in products],
            'total': len(products),
            # Also include the hardcoded fallback PRODUCTS for reference
            'builtin_products': [p['name'] for p in products if p.get('is_active')],
        }
    }


@bp.route('/products', methods=['POST'])
@require_auth
def create_product():
    """Manually register a new product.

    Body: {"name": "WAF", "entry_url": "/update/wafIndex", "strategy": "standard"}
    """
    body = request.get_json() or {}
    name = (body.get('name') or '').strip()
    entry_url = (body.get('entry_url') or '').strip()
    strategy = body.get('strategy', 'standard')
    category = body.get('category', '安全')
    display_name = (body.get('display_name') or '').strip() or name

    if not name:
        return {'code': 400, 'message': '产品名称不能为空'}, 400
    if not entry_url:
        return {'code': 400, 'message': '入口URL不能为空'}, 400
    if not entry_url.startswith('/'):
        return {'code': 400, 'message': '入口URL必须以 / 开头'}, 400
    if strategy not in VALID_STRATEGIES:
        return {'code': 400, 'message': f'strategy 必须是 {VALID_STRATEGIES} 之一'}, 400

    from src.models.snapshot import upsert_source, get_source_by_name
    # Check duplicate
    existing = get_source_by_name(name)
    if existing:
        return {'code': 409, 'message': f'产品「{name}」已存在，请使用编辑功能'}, 409

    source_id = upsert_source(name, 'nsfocus', entry_url, strategy, created_by=g.user_id, category=category, display_name=display_name, is_active=True, is_manual=True)
    _audit('product_create', {'name': name, 'entry_url': entry_url, 'strategy': strategy})
    return {'code': 0, 'message': f'产品「{name}」已添加', 'data': {'id': source_id}}, 201


@bp.route('/products/<int:source_id>', methods=['GET'])
@require_auth
def get_product(source_id: int):
    """Get a single product by id."""
    from src.models.snapshot import get_source
    src = get_source(source_id)
    if not src:
        return {'code': 404, 'message': '产品不存在'}, 404
    return {'code': 0, 'data': _product_safe(src)}


@bp.route('/products/<int:source_id>', methods=['PUT'])
@require_auth
def update_product(source_id: int):
    """Update a product (name, entry_url, strategy, is_active, category).

    Body: partial — any of the fields above.
    """
    from src.models.snapshot import get_source, update_source

    src = get_source(source_id)
    if not src:
        return {'code': 404, 'message': '产品不存在'}, 404

    body = request.get_json() or {}
    # Auto-discovered products (is_manual=0) can only change strategy
    is_manual = bool(src.get('is_manual', 1))
    if not is_manual:
        if body.get('name') is not None or body.get('entry_url') is not None:
            return {'code': 403, 'message': '自动发现的产品仅允许修改采集策略'}, 403

    name = body.get('name')
    entry_url = body.get('entry_url')
    strategy = body.get('strategy')
    is_active = body.get('is_active')
    category = body.get('category')
    display_name = body.get('display_name')
    package_type = body.get('package_type')
    force_type = body.get('force_type')
    package_type_discovered = body.get('package_type_discovered')
    package_type_changed = body.get('package_type_changed')

    if name is not None and not name.strip():
        return {'code': 400, 'message': '产品名称不能为空'}, 400
    if entry_url is not None:
        if not entry_url.startswith('/'):
            return {'code': 400, 'message': '入口URL必须以 / 开头'}, 400
        entry_url = entry_url.strip()
    if strategy is not None and strategy not in VALID_STRATEGIES:
        return {'code': 400, 'message': f'strategy 必须是 {VALID_STRATEGIES} 之一'}, 400

    update_source(source_id,
                  name=name.strip() if name else None,
                  entry_url=entry_url,
                  strategy=strategy,
                  is_active=bool(is_active) if is_active is not None else None,
                  category=category,
                  display_name=display_name,
                  package_type=package_type,
                  force_type=force_type,
                  package_type_discovered=package_type_discovered if package_type_discovered is not None else None,
                  package_type_changed=int(package_type_changed) if package_type_changed is not None else None)
    # 产品信息变更后失效 chain 缓存
    from src.core.scheduler import invalidate_chain_cache
    invalidate_chain_cache()

    _audit('product_update', {'source_id': source_id, 'fields': list(body.keys())})
    return {'code': 0, 'message': '已更新'}


@bp.route('/products/<int:source_id>', methods=['DELETE'])
@require_auth
def delete_product(source_id: int):
    """Delete a product and all its snapshots."""
    from src.models.snapshot import get_source, delete_source
    src = get_source(source_id)
    if not src:
        return {'code': 404, 'message': '产品不存在'}, 404

    # Check if any snapshots reference this source in active subscription rules
    from src.models.database import query
    refs = query(
        "SELECT COUNT(*) AS cnt FROM snapshots WHERE source_id = ? AND status = 'active'",
        (source_id,)
    )
    # Log warning if active snapshots exist (but still allow deletion)
    if refs and refs[0]['cnt'] > 0:
        import logging
        logging.warning(f"Deleting product {source_id} which has {refs[0]['cnt']} active snapshots")

    name = src['name']
    delete_source(source_id)
    _audit('product_delete', {'source_id': source_id, 'name': name})
    return {'code': 0, 'message': f'产品「{name}」已删除'}


@bp.route('/products/discover', methods=['POST'])
@require_auth
def discover_products():
    """Auto-discover: scan products + discover package types + compare changes.

    Two-stage flow:
    1. Stage 1 (products): scan index → product-level added/removed (immediate, no DB write)
    2. Stage 2 (pkg-types): for each product call discover_package_types → diff
       → package-type added/deleted/modified (held in memory, no DB write)

    Client polls GET /products/discover/status for progress.
    After review, client calls POST /products/discover/confirm to apply.
    """
    global _auto_discover_state, _auto_discover_lock
    import threading, json
    from src.models.snapshot import list_sources, discover_products_from_index
    from src.models.user_session import get_active_sessions, get_active_sessions_by_purpose
    from src.collectors.nsfocus import NsfocusCollector
    from src.core.logger import get_logger as _get_logger
    logger = _get_logger('system_routes')

    # Lazy-init lock
    if _auto_discover_lock is None:
        import threading
        _auto_discover_lock = threading.Lock()

    with _auto_discover_lock:
        if _auto_discover_state and _auto_discover_state.get('active'):
            return {'code': 409, 'message': '自动发现已在运行中'}, 409

        sessions = get_active_sessions_by_purpose('discover')
        if not sessions:
            return {'code': 400, 'message': '无发现用途 Session，请先添加"发现"类型的 PHPSESSID'}, 400
        cookie = sessions[0]['cookie_value']

        _auto_discover_state = {
            'active': True,
            'phase': 'scanning_products',   # scanning_products | discovering_pkg_types | done | error
            'progress': 0,
            'total': 0,
            'current': '',
            'log_lines': [],
            'result': None,   # set when done/error
            'cancel_requested': False,  # 用户通过 /discover/cancel 主动中止
        }

    def _log(msg, *, level=None, product=None):
        """结构化日志条目(level: info/warn/error/success;product: 当前产品名)。
        后端用 emoji 前缀分类(🔍/📦→info, ⚠️→warn, ❌→error, ✅/✔→success);
        也可显式传 level 覆盖默认推断。"""
        msg_str = str(msg)
        if level is None:
            # emoji 前缀 → level 推断
            if msg_str.startswith('❌') or '失败' in msg_str[:20] or msg_str.startswith('ERROR'):
                level = 'error'
            elif msg_str.startswith('⚠️'):
                level = 'warn'
            elif msg_str.startswith('✅') or msg_str.startswith('✔'):
                level = 'success'
            elif msg_str.startswith('⏹'):
                level = 'warn'  # cancel
            else:
                level = 'info'
        entry = {'ts': __import__('datetime').datetime.utcnow().isoformat() + 'Z', 'level': level, 'product': product, 'msg': msg_str}
        with _auto_discover_lock:
            if _auto_discover_state:
                _auto_discover_state['log_lines'].append(entry)
        _disc_log(msg_str, '[auto_discover]')

    def _run():
        global _auto_discover_state, _auto_discover_lock
        collector = NsfocusCollector()
        collector._set_cookie(cookie)

        try:
            # ── Stage 1: product-level scan ─────────────────────────
            _log('开始扫描产品列表...')
            with _auto_discover_lock:
                _auto_discover_state['phase'] = 'scanning_products'
                _auto_discover_state['current'] = '扫描产品列表'

            discovered = discover_products_from_index()
            existing_map = {s['entry_url']: s for s in list_sources()}
            disc_urls = {p['entry_url'] for p in discovered}

            prod_added, prod_unchanged, prod_removed = [], [], []
            for p in discovered:
                url = p['entry_url']
                if url not in existing_map:
                    prod_added.append({**p, 'status': 'added'})
                else:
                    prod_unchanged.append({**p, **existing_map[url], 'status': 'unchanged'})

            for url, s in existing_map.items():
                if url not in disc_urls:
                    prod_removed.append({
                        'name': s['name'],
                        'entry_url': url,
                        'display_name': s.get('display_name', s['name']),
                        'status': 'removed',
                    })

            _log(f'产品扫描完成: 新增={len(prod_added)} 移除={len(prod_removed)} 未变={len(prod_unchanged)}')

            # ── Stage 2: package-type discovery for ALL products ─────
            all_products = prod_added + prod_unchanged
            total = len(all_products)

            with _auto_discover_lock:
                _auto_discover_state['phase'] = 'discovering_pkg_types'
                _auto_discover_state['total'] = total
                _auto_discover_state['progress'] = 0  # 已完成数(并发场景语义)
                _auto_discover_state['running_products'] = []  # 当前并发做的产品名列表
                _auto_discover_state['failed_products'] = []  # 失败的产品 {name, error}

            pkg_changes = {}   # {source_id or temp_id: {added_paths, deleted_paths, modified_paths}}
            # 进度计数器(atomic),用独立 lock 保护避免与 _auto_discover_lock 互相等待
            _progress_counter = [0]  # 用 list 包装实现闭包内修改
            _progress_lock = threading.Lock()
            failed_products = []  # 主线程汇总,worker 不直接改

            # ── Stage 2: 并发跑每个产品的 discover_package_types ──
            # DB 只读(get_source) + 纯计算 diff + 网络请求,无写操作,无 _write_lock 风险。
            # 每个 worker 独立 NsfocusCollector 实例 + 独立 captured_lines 列表,
            # 返回 (entry_url, source_id, product_name, current_pkg, discovered_pkg, error)。
            def _discover_one(p):
                """worker 单产品发现。抛异常时返回 (error=...) 由主线程记入 failed_products。"""
                source_id = p.get('id')
                current_pkg = None
                if source_id:
                    try:
                        from src.models.snapshot import get_source
                        src = get_source(source_id)
                        if src and src.get('package_type'):
                            current_pkg = json.loads(src['package_type'])
                    except Exception as e:
                        return {
                            'entry_url': p['entry_url'],
                            'source_id': source_id,
                            'product_name': p['name'],
                            'error': f'读 DB 失败: {e}',
                        }

                if source_id:
                    captured_lines = []
                    def capture_log(msg):
                        if msg:
                            captured_lines.append(str(msg))
                            _log(msg)
                    def on_progress(phase, current, total_p):
                        _log(f'  → 版本 {current}/{total_p}: {phase}')
                    try:
                        # 每个 worker 用独立的 collector + cookie,避免共享状态
                        local_collector = NsfocusCollector()
                        local_collector._set_cookie(cookie)
                        # 注册到 running_products(在 lock 内)
                        with _auto_discover_lock:
                            if _auto_discover_state:
                                _auto_discover_state['running_products'].append(p['name'])
                        try:
                            discovered_pkg = local_collector.discover_package_types(
                                source_id, cookie,
                                log_fn=capture_log, progress_fn=on_progress
                            )
                        finally:
                            # 移除出 running_products(无论成败)
                            with _auto_discover_lock:
                                if _auto_discover_state:
                                    try:
                                        _auto_discover_state['running_products'].remove(p['name'])
                                    except ValueError:
                                        pass
                    except Exception as e:
                        return {
                            'entry_url': p['entry_url'],
                            'source_id': source_id,
                            'product_name': p['name'],
                            'error': str(e),
                        }
                else:
                    # New product — no source_id,confirm 时再处理
                    discovered_pkg = {'types': [], 'paths': [], 'modes': {}}

                return {
                    'entry_url': p['entry_url'],
                    'source_id': source_id,
                    'product_name': p['name'],
                    'current_pkg': current_pkg,
                    'discovered_pkg': discovered_pkg,
                }

            # 用 ThreadPoolExecutor 并发跑,as_completed() 主线程串行收结果
            from concurrent.futures import ThreadPoolExecutor, as_completed
            workers = min(DISCOVER_STAGE2_WORKERS, total) if total else 1
            _log(f'开始并发 Stage 2 (workers={workers}/{total})')
            cancelled_midway = False
            # 手管理 ThreadPoolExecutor: cancel 时直接 shutdown(wait=False),不阻塞
            # 等剩余 worker(它们还会跑完,但结果我们不收;网络请求中断不了,5-15s 后自然结束)
            pool = ThreadPoolExecutor(max_workers=workers)
            try:
                futures = {pool.submit(_discover_one, p): p for p in all_products}
                for fut in as_completed(futures):
                    # 每收一个结果都检查 cancel — 简单取消策略:
                    # 当前已 submit 的 worker 会跑完,但不再处理后续结果;
                    # 已完成的产品也不进 pkg_changes(等于全部丢弃,跟用户预期一致)
                    if _auto_discover_state and _auto_discover_state.get('cancel_requested'):
                        _log(f'⏹ 收到取消请求,已停止接收结果 (剩余 {len(futures) - _progress_counter[0]} 个未跑)')
                        cancelled_midway = True
                        break
                    r = fut.result()
                    # 进度累加(atomic)
                    with _progress_lock:
                        _progress_counter[0] += 1
                        done_count = _progress_counter[0]
                    with _auto_discover_lock:
                        if _auto_discover_state:
                            _auto_discover_state['progress'] = done_count
                    if r.get('error'):
                        failed_products.append({'name': r['product_name'], 'error': r['error']})
                        _log(f"  ❌ [{done_count}/{total}] {r['product_name']} 失败: {r['error']}")
                        continue
                    # Diff(主线程串行)
                    diff = NsfocusCollector.diff_package_types(r['current_pkg'], r['discovered_pkg'])
                    if diff['added_paths'] or diff['deleted_paths'] or diff['modified_paths']:
                        pkg_changes[r.get('source_id') or r['entry_url']] = {
                            **diff,
                            'product_name': r['product_name'],
                            'entry_url': r['entry_url'],
                        }
                    _log(f"  ✅ [{done_count}/{total}] 完成: {r['product_name']}")
            finally:
                # cancel 时不等剩余 worker,直接退出;正常完成时 wait=True 等 worker 自然结束
                pool.shutdown(wait=not cancelled_midway)

            # ── cancel 路径:丢弃所有结果,设 phase='cancelled',不写 pending ──
            if cancelled_midway:
                with _auto_discover_lock:
                    if _auto_discover_state:
                        _auto_discover_state['phase'] = 'cancelled'
                        _auto_discover_state['active'] = False
                        _auto_discover_state['failed_products'] = []
                _log('⏹ 自动发现已取消,本次结果已丢弃')
                # 不写 _save_pending,不让用户 confirm 部分结果
                return  # 直接退出 _run(),跳过 done 分支

            # failed_products 写回 state 给前端 banner 显示
            with _auto_discover_lock:
                if _auto_discover_state:
                    _auto_discover_state['failed_products'] = failed_products

            fail_msg = f'失败 {len(failed_products)} 个' if failed_products else ''
            _log(f'包类型发现完成，共 {len(pkg_changes)} 个产品有变更 {fail_msg}'.rstrip())

            result = {
                'products': {
                    'added': prod_added,
                    'removed': prod_removed,
                    'unchanged': prod_unchanged,
                    'total': len(discovered),
                },
                'pkg_changes': pkg_changes,
            }

            with _auto_discover_lock:
                _auto_discover_state['result'] = result
                _auto_discover_state['phase'] = 'done'
                _auto_discover_state['active'] = False

            _save_pending(result)
            _log('自动发现完成，请确认变更')

        except Exception as e:
            import traceback
            _disc_log(f'ERROR: {e}', '[auto_discover]')
            cat, friendly = _classify_error(e)
            _log(f'❌ {friendly}', level='error')
            with _auto_discover_lock:
                if _auto_discover_state:
                    _auto_discover_state['phase'] = 'error'
                    _auto_discover_state['active'] = False
                    _auto_discover_state['result'] = {'error': str(e), 'error_category': cat, 'error_message': friendly}
            _clear_pending()

    t = threading.Thread(target=_run, daemon=True)
    t.start()

    return {'code': 0, 'message': '自动发现已启动，请轮询状态'}


# ── 错误分类 helper(自动发现 + 确认应用流程共用) ──
# 给前端 toast/弹窗提供可读的修复建议,而不是只看原始 str(e)。
def _classify_error(e):
    """返回 (category, message) 元组。
    category ∈ {'session','network','db','vendor','internal'} 用于前端可分类处理。"""
    msg = str(e) or type(e).__name__
    s = msg.lower()
    if 'session' in s or '无有效会话' in msg or 'cookie' in s or 'phpsessid' in s:
        return 'session', f'{msg} — 请检查发现 Session 是否有效或添加新的 PHPSESSID'
    if '网络' in msg or 'network' in s or 'timeout' in s or 'connection' in s or 'redirect' in s:
        return 'network', f'{msg} — 请检查网络/绿盟站点可达性,稍后重试'
    if 'database' in s or 'sqlite' in s or 'lock' in s or 'is locked' in s:
        return 'db', f'{msg} — 数据库锁/连接异常,稍后重试或重启服务'
    if 'parse' in s or 'json' in s or 'decode' in s or 'encoding' in s:
        return 'vendor', f'{msg} — 绿盟页面结构可能变更,需更新解析器'
    return 'internal', f'{msg} — 内部错误,查看日志或联系维护者'


@bp.route('/products/discover/status', methods=['GET'])
@require_auth
def discover_products_status():
    """Poll auto-discover progress. Returns current state + log_lines."""
    global _auto_discover_state, _auto_discover_lock
    if _auto_discover_lock is None:
        # Service just started: check pending file for stale result
        pending = _load_pending()
        if pending and 'result' in pending:
            return {'code': 0, 'data': {'active': False, 'phase': 'done', 'result': pending['result'], 'is_stale': True}}
        return {'code': 0, 'data': {'active': False}}
    with _auto_discover_lock:
        if not _auto_discover_state:
            # Memory empty: check pending file for stale result
            pending = _load_pending()
            if pending and 'result' in pending:
                return {'code': 0, 'data': {'active': False, 'phase': 'done', 'result': pending['result'], 'is_stale': True}}
            return {'code': 0, 'data': {'active': False}}
        state = dict(_auto_discover_state)
    # Don't expose lock in response
    state.pop('_lock', None)
    return {'code': 0, 'data': state}


@bp.route('/products/discover/cancel', methods=['POST'])
@require_auth
def discover_products_cancel():
    """Cancel a running auto-discover. Worker pool will drain in-flight tasks
    but no further results will be aggregated. Phase transitions to 'cancelled'."""
    global _auto_discover_lock
    if _auto_discover_lock is None:
        return {'code': 400, 'message': '没有正在运行的自动发现任务'}, 400
    with _auto_discover_lock:
        if not _auto_discover_state or not _auto_discover_state.get('active'):
            return {'code': 400, 'message': '没有正在运行的自动发现任务'}, 400
        _auto_discover_state['cancel_requested'] = True
    _disc_log('cancel requested by user', '[auto_discover]')
    return {'code': 0, 'message': '取消请求已提交,正在停止…'}


@bp.route('/products/discover/confirm', methods=['POST'])
@require_auth
def discover_products_confirm():
    """Apply the discovered changes via background thread + SSE log stream.
    POST /products/discover/confirm           → starts background task, returns immediately
    GET  /products/discover/confirm/status    → SSE stream of progress/log_lines
    """
    global _auto_discover_state, _auto_discover_lock, _confirm_state, _confirm_lock
    from src.models.snapshot import upsert_source, delete_source, get_source_by_url, get_source, update_source
    from src.models.user_session import get_active_sessions, get_active_sessions_by_purpose
    from src.core.logger import get_logger as _get_logger
    import threading, json

    logger = _get_logger('system_routes')

    # Try memory first, then fall back to temp file (service-restart resilience)
    result = None
    stale = False
    if _auto_discover_lock is not None:
        with _auto_discover_lock:
            if _auto_discover_state and _auto_discover_state.get('result') and \
               'error' not in _auto_discover_state.get('result', {}):
                result = _auto_discover_state['result']

    if result is None:
        pending = _load_pending()
        if pending and 'error' not in pending.get('result', {}):
            result = pending['result']
            stale = True
            _disc_log('restored result from pending file (stale=True)', '[confirm]')
        else:
            return {'code': 400, 'message': '无待确认的发现结果，请先运行自动发现'}, 400

    if 'error' in result:
        return {'code': 400, 'message': f'上次发现有错误: {result["error"]}'}, 400

    body = request.get_json() or {}
    prod_added = body.get('products', {}).get('added', result['products']['added'])
    prod_removed = body.get('products', {}).get('removed', result['products']['removed'])
    pkg_changes = body.get('pkg_changes', result['pkg_changes'])

    # Lazy-init locks + state
    if _confirm_lock is None:
        _confirm_lock = threading.Lock()
    if _confirm_state is None:
        _confirm_state = {'active': False, 'phase': '', 'log_lines': [], 'result': None, 'error': None}

    with _confirm_lock:
        if _confirm_state.get('active'):
            return {'code': 409, 'message': '确认应用任务已在运行中'}, 409
        _confirm_state.update({
            'active': True, 'phase': 'applying',
            'log_lines': [], 'result': None, 'error': None,
        })

    def _log(msg):
        with _confirm_lock:
            if _confirm_state:
                _confirm_state['log_lines'].append(str(msg))
        _disc_log(msg, '[confirm]')

    # Capture user_id before entering background thread (g is not accessible there)
    user_id = g.user_id

    def _run():
        global _confirm_state, _confirm_lock
        saved_prods, deleted_prods = [], []
        pkg_updated_prods = []
        import traceback as _tb
        _disc_log(f'thread started: user_id={user_id}, prod_added={len(prod_added)}, prod_removed={len(prod_removed)}, pkg_changes={len(pkg_changes) if pkg_changes else "None"}', '[confirm]')

        # ── 应用前备份:把将要变更的产品当前状态写到 data/discover_backups/ ──
        # 备份文件包含:prod_added(新增)/ prod_removed(删除)/ pkg_changes 各自影响的产品当前 content_sources 行。
        # 应用出错或误操作后,运维可读 backup 文件手动恢复(sqlite3 直连 update/delete)。
        # 暂不做自动 rollback endpoint,降低风险;本地单机场景,运维可控。
        try:
            from src.models.database import query
            affected_entry_urls = set()
            affected_entry_urls.update(p.get('entry_url', '') for p in prod_added if p.get('entry_url'))
            affected_entry_urls.update(p.get('entry_url', '') for p in prod_removed if p.get('entry_url'))
            affected_entry_urls.update(p.get('entry_url', '') for k, p in (pkg_changes or {}).items() if p.get('entry_url'))
            backup_rows = []
            if affected_entry_urls:
                placeholders = ','.join('?' * len(affected_entry_urls))
                backup_rows = query(f'SELECT * FROM content_sources WHERE entry_url IN ({placeholders})', tuple(affected_entry_urls))
            backup_dir = os.path.join(_PROJECT_ROOT, 'data', 'discover_backups')
            os.makedirs(backup_dir, exist_ok=True)
            backup_ts = __import__('datetime').datetime.utcnow().strftime('%Y%m%d_%H%M%S')
            backup_path = os.path.join(backup_dir, f'discover_{backup_ts}.json')
            with open(backup_path, 'w', encoding='utf-8') as f:
                import json as _json_bak
                _json_bak.dump({
                    'saved_at_utc': __import__('datetime').datetime.utcnow().isoformat() + 'Z',
                    'prod_added_count': len(prod_added),
                    'prod_removed_count': len(prod_removed),
                    'pkg_changes_count': len(pkg_changes or {}),
                    'content_sources': backup_rows,
                }, f, ensure_ascii=False, indent=2)
            _disc_log(f'[confirm] backup saved: {backup_path} ({len(backup_rows)} rows)', '[confirm]')
        except Exception as e:
            _disc_log(f'[confirm] backup failed (non-fatal,继续应用): {e}', '[confirm]')

        def _audit_in_thread(action: str, details: dict = None):
            """Thread-safe audit to file (no g/request access)."""
            log_audit(action, user_id=user_id, details=details)

        try:
            # ── Insert added products ────────────────────────────────
            for p in prod_added:
                name = p.get('name', '').strip()
                entry_url = p.get('entry_url', '').strip()
                display_name = p.get('display_name', name)
                if not name or not entry_url:
                    continue
                strategy = _auto_detect_strategy(entry_url)
                sid = upsert_source(name, 'nsfocus', entry_url, strategy,
                                   created_by=user_id, display_name=display_name,
                                   is_active=False, is_manual=False)
                saved_prods.append({'id': sid, 'name': name, 'entry_url': entry_url})
                _log(f'[confirm] 新增产品: {name} (id={sid})')

            # ── Remove deleted products ──────────────────────────────
            for p in prod_removed:
                entry_url = p.get('entry_url', '').strip()
                if not entry_url:
                    continue
                src = get_source_by_url(entry_url)
                if src:
                    delete_source(src['id'])
                    deleted_prods.append(entry_url)
                    _log(f'[confirm] 删除产品: {entry_url}')

            # ── Update package_type for all products with changes ────
            sessions = get_active_sessions()
            if not sessions:
                raise Exception('无有效会话')

            cookie = sessions[0]['cookie_value']

            # ── Apply pkg-type changes via local JSON diff (fast path) ───
            # 之前每个产品重跑一次 vendor 全量爬虫 (discover_package_types),
            # 73 个产品 ≈ 70+ 分钟。discover 阶段已经把 diff 算好了 (added/deleted/modified
            # paths),只需要对每产品:
            #   1. 从 DB 读 package_type JSON
            #   2. 按 chain 删 deleted,追加 added,按 url 替换 modified
            #   3. update_source 写回
            # vendor 重跑(原行为)只在下面 LOCAL_APPLY_ONLY=False 时启用,留作回退/手动校对。
            LOCAL_APPLY_ONLY = True

            from src.collectors.nsfocus import NsfocusCollector
            collector = NsfocusCollector() if not LOCAL_APPLY_ONLY else None
            if collector:
                collector._set_cookie(cookie)

            total = len(pkg_changes)
            for idx, (key, change) in enumerate(pkg_changes.items()):
                product_name = change.get('product_name')
                entry_url = change.get('entry_url')
                if not entry_url:
                    continue
                src = get_source_by_url(entry_url)
                if not src:
                    continue
                source_id = src['id']

                _log(f'[confirm] [{idx+1}/{total}] 更新包类型: {product_name}')
                with _confirm_lock:
                    _confirm_state['phase'] = f'updating_pkg ({idx+1}/{total})'

                added = change.get('added_paths', []) or []
                deleted = change.get('deleted_paths', []) or []
                modified = change.get('modified_paths', []) or []
                has_changes = bool(added or deleted or modified)

                if LOCAL_APPLY_ONLY:
                    # 快路径: 本地 JSON diff, 不联网
                    cur_pkg_str = (src.get('package_type') or '').strip()
                    if cur_pkg_str:
                        try:
                            cur_pkg = json.loads(cur_pkg_str)
                        except (ValueError, TypeError):
                            _log(f'  ⚠️ 当前 package_type JSON 解析失败, 走 vendor 重跑路径')
                            cur_pkg = {'types': [], 'paths': [], 'modes': {}}
                    else:
                        cur_pkg = {'types': [], 'paths': [], 'modes': {}}
                    cur_paths = list(cur_pkg.get('paths', []))

                    # ── 防御: chain 字面变化产物检测(commit 8c41709 砍 sec 段后常见)
                    # 原判定只检查 n_added_already == len(added),漏判"删 5 在 cur + 加 4 字面变化"的混合 case。
                    # 新判定:deleted 中没真删 + added 中没真加 → 全部字面变化,cur.paths 已是最终态,跳过。
                    #   n_real_deleted = deleted ∩ cur.chains
                    #   n_real_added   = added - cur.chains(cur 已有算字面,cur 没有才是真新加)
                    cur_chains_set = {tuple(p.get('chain') or []) for p in cur_paths}
                    deleted_chain_keys = {tuple(p.get('chain') or []) for p in deleted}
                    added_chain_keys = {tuple(p.get('chain') or []) for p in added}
                    n_real_deleted = len(deleted_chain_keys & cur_chains_set)
                    n_real_added = len(added_chain_keys - cur_chains_set)
                    if has_changes and n_real_deleted == 0 and n_real_added == 0:
                        _log(f'  ⚠️ diff 全是 chain 字面变化产物 (无真删/真加), cur.paths 已是最终态, 跳过更新')
                        _log(f'  skipped: deleted={len(deleted)} added={len(added)} modified={len(modified)} cur_paths={len(cur_paths)}')
                        has_changes = False  # 不算变更, 不写 package_type_changed=1
                        new_pkg_json = cur_pkg_str  # no-op
                    else:
                        # 1. 按 chain 完全匹配删除 deleted_paths
                        deleted_chains = {tuple(p.get('chain') or []): p for p in deleted}
                        before = len(cur_paths)
                        cur_paths = [p for p in cur_paths if tuple(p.get('chain') or []) not in deleted_chains]
                        n_deleted = before - len(cur_paths)

                        # 2. 按 url 替换 modified_paths (modified data 为空时跳过)
                        modified_by_url = {p.get('url'): p for p in modified if p.get('url')}
                        n_modified = 0
                        for i, p in enumerate(cur_paths):
                            u = p.get('url')
                            if u and u in modified_by_url:
                                cur_paths[i] = modified_by_url[u]
                                n_modified += 1

                        # 3. 追加 added_paths (按 chain 唯一, 防御性去重)
                        existing_chains = {tuple(p.get('chain') or []) for p in cur_paths}
                        n_added = 0
                        for p in added:
                            ck = tuple(p.get('chain') or [])
                            if ck and ck not in existing_chains:
                                cur_paths.append(p)
                                existing_chains.add(ck)
                                n_added += 1

                        # 4. 重算 types (去重 + 排序)
                        all_types = sorted({t for p in cur_paths for t in (p.get('types') or []) if t})

                        # 5. 保留旧 modes, 没有的 type 补 'auto'
                        cur_modes = dict(cur_pkg.get('modes') or {})
                        for t in all_types:
                            cur_modes.setdefault(t, 'auto')
                        # 删了 paths 对应的 modes 一起清 (防止遗留)
                        kept_types = set(all_types)
                        cur_modes = {k: v for k, v in cur_modes.items() if k in kept_types}

                        new_pkg_json = json.dumps({
                            'types': all_types,
                            'paths': cur_paths,
                            'modes': cur_modes,
                        }, ensure_ascii=False)
                        _log(f'  本地 diff: -{n_deleted} +{n_added} ~{n_modified} → paths={len(cur_paths)} types={len(all_types)}')
                    new_pkg = None
                else:
                        # 慢路径: vendor 重跑 (留作回退)
                        captured_lines = []
                        def capture_log(msg):
                            if msg:
                                captured_lines.append(str(msg))
                                _log(f'  {msg}')
                        def on_progress(phase, current, total_p):
                            _log(f'  → 版本 {current}/{total_p}: {phase}')

                        new_pkg = collector.discover_package_types(
                            source_id, cookie,
                            log_fn=capture_log,
                            progress_fn=on_progress
                        )
                        new_pkg_json = json.dumps({
                            'types': new_pkg.get('types', []),
                            'paths': new_pkg.get('paths', []),
                            'modes': new_pkg.get('modes', {}),
                        }, ensure_ascii=False)

                update_source(source_id,
                    package_type=new_pkg_json,
                    package_type_discovered=new_pkg_json,
                    package_type_changed=1 if has_changes else 0)
                pkg_updated_prods.append(product_name)

            # 所有产品 update 完后, 一次性失效 chain 缓存
            from src.core.scheduler import invalidate_chain_cache
            invalidate_chain_cache()

            _audit_in_thread('product_discover_save', {
                'added': len(saved_prods), 'removed': len(deleted_prods),
                'pkg_updated': len(pkg_updated_prods),
            })

            _disc_log(f'[confirm] ✅ 应用完成: 新增产品{len(saved_prods)} 删除{len(deleted_prods)} 包类型更新{len(pkg_updated_prods)}', '[confirm]')

            # ── 计算"应用变更影响了哪些订阅" ──
            # 改 package_type 后,某些订阅的 chain 可能失效 — 找出受影响订阅数,
            # 给前端 toast 一个"查看影响详情"的可点链接。规则只用 chain[0](产品名)
            # 和 products[](产品名列表)做匹配 — 这两处引用了本次变更产品的订阅都会列出。
            affected_subs = []  # [{product_name, count, rule_ids: [...]}]
            if pkg_updated_prods:
                try:
                    from src.models.subscription import list_rules
                    import json as _json
                    all_rules = list_rules()
                    # name → rule_ids 聚合
                    name_to_rules = {p: [] for p in pkg_updated_prods}
                    for rule in all_rules:
                        try:
                            fc = rule.get('filter_conditions') or {}
                            if isinstance(fc, str):
                                fc = _json.loads(fc)
                        except Exception:
                            continue
                        # 1. chain[0] 引用
                        for c in (fc.get('chains') or []):
                            ch = c.get('chain') or []
                            if ch and isinstance(ch, list) and ch[0] in name_to_rules:
                                name_to_rules[ch[0]].append(rule['id'])
                        # 2. products[] 引用(按 display_name/name)
                        rule_prods = set(fc.get('products') or [])
                        # rule 是 name, 跟 product 的 display_name 或 name 比对
                        for pname in pkg_updated_prods:
                            if pname in rule_prods:
                                name_to_rules[pname].append(rule['id'])
                    for pname, rids in name_to_rules.items():
                        if rids:
                            affected_subs.append({
                                'product_name': pname,
                                'count': len(set(rids)),
                                'rule_ids': sorted(set(rids)),
                            })
                except Exception as e:
                    _disc_log(f'calc affected subs failed: {e}', '[confirm]')

            with _confirm_lock:
                _confirm_state['result'] = {
                    'saved': saved_prods, 'deleted': deleted_prods,
                    'pkg_updated': pkg_updated_prods,
                    'affected_subscriptions': affected_subs,
                }
                _confirm_state['active'] = False
                _confirm_state['phase'] = 'done'
            _log(f'✅ 确认应用完成 — 受影响订阅 {len(affected_subs)} 个产品')
            _clear_pending()
            # Clear in-memory state so service restart doesn't restore stale pending
            global _auto_discover_state
            _auto_discover_state = {'active': False, 'phase': 'cleared', 'result': None, 'log_lines': [], 'is_stale': False}

        except Exception as e:
            import traceback
            _disc_log(f'ERROR: {e}', '[confirm]')
            cat, friendly = _classify_error(e)
            _log(f'❌ {friendly}', level='error')
            with _confirm_lock:
                _confirm_state['active'] = False
                _confirm_state['phase'] = 'error'
                _confirm_state['error'] = str(e)
                _confirm_state['error_category'] = cat
                _confirm_state['error_message'] = friendly

    t = threading.Thread(target=_run, daemon=True)
    t.start()

    return {'code': 0, 'message': '确认应用已启动，请轮询状态'}


@bp.route('/products/discover/confirm', methods=['DELETE'])
@require_auth
def discover_confirm_discard():
    """Discard pending discover result and clear temp file."""
    global _auto_discover_lock, _confirm_lock
    _clear_pending()
    # Explicit lazy init: service may receive DELETE before any POST, in which
    # case _auto_discover_lock is still None (we removed the module-level Lock()
    # to keep the lazy-init contract consistent). Skipping with `if` would
    # leak the stale pending state forever.
    if _auto_discover_lock is None:
        _auto_discover_lock = threading.Lock()
    with _auto_discover_lock:
        if _auto_discover_state:
            _auto_discover_state.update({'active': False, 'phase': 'done', 'error': 'discarded'})
            _auto_discover_state.pop('result', None)
    if _confirm_lock is None:
        _confirm_lock = threading.Lock()
    with _confirm_lock:
        if _confirm_state:
            _confirm_state.update({'active': False, 'phase': 'done', 'error': 'discarded'})
    _disc_log('discarded pending discover result', '[confirm]')
    return {'code': 0, 'message': '已丢弃'}


@bp.route('/products/discover/confirm/status', methods=['GET'])
@require_auth
def discover_confirm_status():
    """SSE stream for confirm progress."""
    from flask import Response, stream_with_context
    import json, time

    # Lazy-init like POST endpoint does
    global _confirm_lock
    if _confirm_lock is None:
        import threading
        _confirm_lock = threading.Lock()

    def generate():
        last_count = 0
        for _ in range(600):  # 600 * 0.5s = 5min max
            time.sleep(0.5)
            with _confirm_lock:
                state = dict(_confirm_state) if _confirm_state else {}
            yield f"data: {json.dumps(state)}\n\n"
            log_count = len(state.get('log_lines', []))
            if log_count > last_count:
                last_count = log_count
            if not state.get('active') or state.get('phase') in ('done', 'error'):
                break
        with _confirm_lock:
            final = dict(_confirm_state) if _confirm_state else {}
        yield f"data: {json.dumps(final)}\n\n"
        yield "event: close\ndata: {}\n\n"

    return Response(
        stream_with_context(generate()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
        }
    )


@bp.route('/products/discover/save', methods=['PUT'])
@require_auth
def save_discovered_products():
    """Save discovered products: insert added, remove deleted, ignore unchanged."""
    from src.models.snapshot import upsert_source, delete_source
    body = request.get_json() or {}
    added = body.get('added', [])
    removed = body.get('removed', [])

    saved, deleted = [], []
    for p in added:
        name = p.get('name', '').strip()
        entry_url = p.get('entry_url', '').strip()
        display_name = p.get('display_name', name)
        pkg_type = p.get('package_type')  # may be a JSON string or list
        if not name or not entry_url:
            continue
        strategy = _auto_detect_strategy(entry_url)
        sid = upsert_source(name, 'nsfocus', entry_url, strategy,
                           created_by=g.user_id, display_name=display_name,
                           is_active=False, is_manual=False, package_type=pkg_type)
        saved.append({'id': sid, 'name': name, 'entry_url': entry_url,
                      'strategy': strategy, 'display_name': display_name,
                      'package_type': pkg_type})

    for p in removed:
        entry_url = p.get('entry_url', '').strip()
        if not entry_url:
            continue
        from src.models.snapshot import get_source_by_url
        src = get_source_by_url(entry_url)
        if src:
            delete_source(src['id'])
            deleted.append(entry_url)

    _audit('product_discover_save', {'added': len(saved), 'removed': len(deleted)})
    return {'code': 0, 'message': f'新增 {len(saved)} | 删除 {len(deleted)}',
            'data': {'saved': saved, 'deleted': deleted}}


@bp.route('/products/discover-pkg-types', methods=['POST'])
@require_auth
def discover_pkg_types_batch():
    """批量为指定产品发现包类型（轻量采集，只访问首页+版本页）。

    Body: {"source_ids": [1,2,3]}
    Returns: {"code":0,"data":{"updated":N,"failed":[]}}
    """
    import json
    body = request.get_json() or {}
    source_ids = body.get('source_ids', [])
    if not source_ids:
        return {'code': 0, 'data': {'updated': 0, 'failed': []}}

    from src.collectors.nsfocus import discover_package_types
    from src.models.snapshot import update_source

    session = _get_session_cookie()
    updated, failed = 0, []

    for sid in source_ids:
        src = get_source(sid)
        if not src or not src.get('entry_url'):
            failed.append(sid)
            continue
        try:
            types_dict = discover_package_types(sid, session)
            if types_dict:
                pkg_json = json.dumps(types_dict)
                update_source(sid, package_type=pkg_json, package_type_discovered=pkg_json)
                updated += 1
                # 包类型刷新后失效 chain 缓存
                from src.core.scheduler import invalidate_chain_cache
                invalidate_chain_cache()
            else:
                failed.append(sid)
        except Exception:
            failed.append(sid)

    return {'code': 0, 'data': {'updated': updated, 'failed': failed}}


@bp.route('/products/<int:source_id>/refresh-pkg-types', methods=['GET'])
def sse_pkg_refresh_progress(source_id: int):
    """SSE stream for package-type refresh progress of a single product.

    Auth: session cookie (browser) or token via query param ?token=xxx
    (for EventSource clients that cannot send headers).
    Returns server-sent events with log lines as they are produced.
    """
    from flask import request, Response, stream_with_context
    from src.web.auth import SESSION_COOKIE, decode_token

    token = request.args.get('token', '') or request.cookies.get(SESSION_COOKIE, '')
    payload = decode_token(token) if token else None
    if not payload:
        return {'code': 401, 'message': '请先登录'}, 401

    from src.core.scheduler import get_pkg_refresh_progress, _pkg_refresh_state, _pkg_refresh_lock

    def generate():
        import json, time
        # Send initial state
        with _pkg_refresh_lock:
            state = dict(_pkg_refresh_state)
        yield f"data: {json.dumps(state)}\n\n"

        last_log_count = len(state.get('log_lines', []))

        # Poll until done or error (max 90s)
        for _ in range(180):  # 180 * 0.5s = 90s
            time.sleep(0.5)
            with _pkg_refresh_lock:
                s = dict(_pkg_refresh_state)
            yield f"data: {json.dumps(s)}\n\n"
            if not s.get('active'):
                break
            # If new logs appeared, send immediately
            if len(s.get('log_lines', [])) > last_log_count:
                last_log_count = len(s.get('log_lines', []))
            # If done, send final and stop
            if s.get('phase') in ('done', 'error'):
                break

        # Final state
        with _pkg_refresh_lock:
            s = dict(_pkg_refresh_state)
        yield f"data: {json.dumps(s)}\n\n"
        yield "event: close\ndata: {}\n\n"

    return Response(
        stream_with_context(generate()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
        }
    )


@bp.route('/products/<int:source_id>/refresh-pkg-status', methods=['GET'])
@require_auth
def get_pkg_refresh_status(source_id: int):
    """返回当前包类型刷新的 JSON 状态（供前端轮询）。"""
    from src.core.scheduler import get_pkg_refresh_progress
    state = get_pkg_refresh_progress()
    return {'code': 0, 'data': state}


@bp.route('/products/<int:source_id>/refresh-pkg-type', methods=['POST'])
@require_auth
def trigger_pkg_refresh(source_id: int):
    """触发单个产品包类型后台刷新，返回是否成功启动。"""
    from src.core.scheduler import refresh_pkg_type_single, _pkg_refresh_state, _pkg_refresh_lock
    from src.models.user_session import get_active_sessions, get_active_sessions_by_purpose
    from concurrent.futures import ThreadPoolExecutor

    # 检查是否已有任务在运行
    with _pkg_refresh_lock:
        if _pkg_refresh_state.get('active') and _pkg_refresh_state.get('source_id') == source_id:
            return {'code': 409, 'message': '该产品正在刷新中'}, 409

    sessions = get_active_sessions_by_purpose('discover')
    if not sessions:
        return {'code': 400, 'message': '无发现用途 Session，请先添加"发现"类型的 PHPSESSID'}, 400
    cookie = sessions[0]['cookie_value']

    # 启动后台任务
    _get_refresh_pool().submit(refresh_pkg_type_single, source_id, cookie)

    return {'code': 0, 'message': '刷新任务已启动', 'data': {'source_id': source_id}}


def _auto_detect_strategy(entry_url: str) -> str:
    """Auto-detect standard vs recursive based on URL pattern heuristics."""
    path = entry_url.lower()
    # Recursive products tend to have specific URL patterns
    recursive_patterns = ('aurora', 'listnf', 'nf', 'rsa')
    for pat in recursive_patterns:
        if pat in path:
            return 'recursive'
    return 'standard'


@bp.route('/products/<int:source_id>/collect', methods=['POST'])
@require_auth
def collect_single_product(source_id: int):
    """Trigger collection for a single product (runs in background).

    Body: {"mode": "quick"}  — only quick mode is supported.
    Delegates to scheduler.run_for_source() which actually only collects
    this source_id (not the full system).
    """
    from src.models.snapshot import get_source
    from src.core.scheduler import run_for_source, _single_product_state, _single_product_lock

    src = get_source(source_id)
    if not src:
        return {'code': 404, 'message': '产品不存在'}, 404

    body = request.get_json() or {}
    mode = body.get('mode', 'quick')
    if mode not in ('quick', 'full'):
        return {'code': 400, 'message': 'mode must be quick or full'}, 400

    # Reject if a single-product collection is already running for ANY source
    with _single_product_lock:
        if _single_product_state.get('active'):
            return {'code': 409, 'message': '已有单产品采集中，请等待完成'}, 409

    # Run in background — just trigger and return
    def _bg():
        run_for_source(source_id, mode=mode)

    import threading
    t = threading.Thread(target=_bg, daemon=True)
    t.start()

    _audit('product_collect', {'source_id': source_id, 'name': src['name'], 'mode': mode})
    return {
        'code': 0,
        'message': f'「{src["name"]}」采集已触发 ({mode})',
        'data': {'source_id': source_id, 'mode': mode},
    }


@bp.route('/products/<int:source_id>/collect-status', methods=['GET'])
@require_auth
def get_collect_status(source_id: int):
    """Return current single-product collection progress for polling.

    Always returns the actual single_product_state (no fake idle masking).
    Caller distinguishes: active=True → show banner; active=False → hide banner.
    """
    from src.core.scheduler import get_single_product_progress
    return {'code': 0, 'data': get_single_product_progress()}


def _product_safe(p: dict) -> dict:
    """Strip internal config from product dict for API response."""
    return {
        'id': p['id'],
        'name': p['name'],
        'display_name': p.get('display_name') or p['name'],
        'entry_url': p.get('entry_url', ''),
        'strategy': p.get('strategy', 'standard'),
        'category': p.get('category', ''),
        'is_active': bool(p.get('is_active', 1)),
        'is_manual': bool(p.get('is_manual', 1)),
        'package_type': p.get('package_type') or '',
        # 发现到新包类型但尚未确认：产品列表「待确认」筛选/标签依赖该字段
        'package_type_changed': int(p.get('package_type_changed') or 0),
        'force_type': p.get('force_type') or '',
        'health_status': p.get('health_status', 'unknown'),
        'last_collected_at': p.get('last_collected_at'),
        'created_at': p.get('created_at'),
        # DIFF 工具 picker 需要从 /api/products 拿到 paths/url/chain (避免再发 /api/products/<id> 请求)
        # package_type_discovered 是发现时存的 JSON,前端 picker 直接读 .paths
        'package_type_discovered': _safe_json_load(p.get('package_type_discovered')),
    }


def _safe_json_load(s):
    """Parse JSON string, return None on empty / invalid input (for picker / API responses)."""
    if not s:
        return None
    try:
        return json.loads(s)
    except (ValueError, TypeError):
        return None


# ── Helpers ───────────────────────────────────────────────────────

def _tail_file_gz(filepath: str, n: int) -> list:
    """Read last N lines of a gzip-compressed rotated log (sequential stream)."""
    import gzip
    from collections import deque
    try:
        with gzip.open(filepath, 'rt', encoding='utf-8', errors='replace') as f:
            return [line.rstrip('\r\n') for line in deque(f, maxlen=n)]
    except (OSError, EOFError):
        return []


def _tail_file(filepath: str, n: int) -> list:
    """Read last N complete lines of a file by seeking backwards in chunks."""
    if n <= 0:
        return []
    with open(filepath, 'rb') as f:
        f.seek(0, 2)
        size = f.tell()
        if size == 0:
            return []
        pos = size
        data = b''
        step = max(65536, min(size, n * 128))
        while pos > 0 and data.count(b'\n') <= n:
            read_size = min(pos, step)
            pos -= read_size
            f.seek(pos)
            data = f.read(read_size) + data
    lines = data.decode('utf-8', errors='replace').splitlines()
    if pos > 0 and lines:
        # The chunk started in the middle of a line; drop that partial line.
        lines = lines[1:]
    return lines[-n:]


def _is_valid_log_filename(filename: str) -> bool:
    """Allow active logs and rotated backups only; reject separators/traversal."""
    if not isinstance(filename, str):
        return False
    if '..' in filename or '/' in filename or '\\' in filename:
        return False
    return bool(re.match(r'^[A-Za-z0-9_][A-Za-z0-9_.-]*\.log(\.\d+)?(\.gz)?$', filename))


_LOG_SECRET_RE = re.compile(
    r'(?i)\b(session(?:id)?|jsessionid|cookie|token|password|passwd|secret|authorization|x-api-key)\b(\s*[=:]\s*)([^\s;,]+)'
)
_LOG_BEARER_RE = re.compile(r'(?i)\bBearer\s+[A-Za-z0-9._~+/\-=]+')
_LOG_EMAIL_RE = re.compile(r'([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})')


def _mask_sensitive_log_line(line: str) -> str:
    """Redact credentials and email addresses before exposing logs to the UI."""
    s = str(line)
    s = _LOG_BEARER_RE.sub('Bearer ***', s)
    s = _LOG_SECRET_RE.sub(lambda m: m.group(1) + m.group(2) + '***', s)
    s = _LOG_EMAIL_RE.sub(r'\1***@\2', s)
    return s


def _query_log_lines(filepath: str, filename: str, *, n: int, level_filter: str = '',
                     q: str = '', exclude: str = '', since_ts: str = '',
                     since_inclusive: bool = False, source_id: str = '',
                     order: str = 'desc', mask: bool = True) -> dict:
    """Read + filter log lines, scanning enough history to satisfy filters."""
    need_scan = any((level_filter, q, exclude))
    scan_cap = min(max(n * 5, 2000), 20000) if need_scan else n
    if filename.endswith('.gz'):
        candidates = _tail_file_gz(filepath, scan_cap)
    else:
        candidates = _tail_file(filepath, scan_cap)
    scanned = len(candidates)
    lines = list(candidates)

    # access.log / service*.log 是裸文本（无 [LEVEL] 标记），忽略级别过滤；
    # audit.log / heartbeat.log 旧行无 [LEVEL] 标记，按 INFO 对待。
    _level_less = ('access.log', 'service.log', 'service_error.log')
    if level_filter in ('DEBUG', 'INFO', 'WARNING', 'ERROR') and \
            not filename.startswith(_level_less):
        if level_filter == 'INFO':
            marker_re = re.compile(r'\[(?:DEBUG|INFO|WARNING|ERROR)\]')
            lines = [l for l in lines if '[INFO]' in l or not marker_re.search(l)]
        else:
            lines = [l for l in lines if f'[{level_filter}]' in l]

    if q:
        ql = q.lower()
        lines = [l for l in lines if ql in l.lower()]
    if exclude:
        exl = exclude.lower()
        lines = [l for l in lines if exl not in l.lower()]

    if source_id:
        sid_filter = f'source_id={source_id}'
        name_filter = ''
        try:
            from src.models.snapshot import get_source
            src = get_source(int(source_id))
            if src:
                name_filter = f"【{src['name']}】"
        except Exception:
            pass
        filtered = []
        for l in lines:
            if sid_filter in l or (name_filter and name_filter in l):
                filtered.append(l)
            elif 'Single product' in l and source_id in l:
                filtered.append(l)
        lines = filtered

    if since_ts:
        if since_inclusive:
            lines = [l for l in lines if l[:19] >= since_ts]
        else:
            lines = [l for l in lines if l[:19] > since_ts]

    matched = len(lines)
    lines = lines[-n:]
    scan_limited = bool(need_scan and scanned >= scan_cap and matched < n)
    if order == 'desc':
        lines.reverse()
    if mask:
        lines = [_mask_sensitive_log_line(l) for l in lines]
    return {
        'lines': lines,
        'matched': matched,
        'scanned': scanned,
        'scan_limited': scan_limited,
    }


def _fmt_size(size: int) -> str:
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size < 1024:
            return f'{size:.1f} {unit}'
        size /= 1024
    return f'{size:.1f} TB'


def _fmt_time(ts: float) -> str:
    from datetime import datetime
    return datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S')


# ── Log Scan Alert Ingestion (DB-independent, for log_scanner) ─────────────────

# In-memory ring buffer: remember last-N alerts so we don't spam duplicates
# Key: (log_file, keyword, error_type) → last_seen timestamp
_log_alert_dedup: dict[tuple, float] = {}
_dedup_lock = threading.Lock()
_DEDUP_TTL = 300  # 5 minutes — don't re-alert for same error within 5 min


@bp.route('/events/ingest', methods=['POST'])
def ingest_log_alert():
    """HTTP callback for log_scanner to report critical errors.
    
    This endpoint is intentionally DB-independent — it reads channel config
    directly from the channel DB file (bypassing the main app's DB connection
    pool) so it works even when the main DB is locked.

    Request body:
      {
        "log_file": "app.log",
        "error_type": "DB错误",
        "keyword": "database is lock",
        "context": "...",
        "line_number": 1234
      }

    Response: 200 OK or 202 Accepted (even if notification fails, log is noted)
    """
    try:
        body = request.get_json(force=True)
    except Exception:
        return jsonify({'code': 1, 'message': 'invalid JSON'}), 400

    log_file = body.get('log_file', '')
    error_type = body.get('error_type', '')
    keyword = body.get('keyword', '')
    context = body.get('context', '')
    line_number = body.get('line_number')

    # 本地访问日志的预期客户端错误降噪：未登录探测/参数校验/静态图标 404
    # 不应生成 WARNING 事件，也不应触发外部渠道通知。
    if error_type == 'HTTP错误' and log_file == 'access.log':
        kw = str(keyword).strip()
        ctx = str(context or '')
        if kw in ('HTTP 400', 'HTTP 401', 'HTTP 403', 'HTTP 405', 'HTTP 422'):
            return jsonify({'code': 0, 'message': 'ignored benign access error', 'skipped': True}), 200
        if kw == 'HTTP 404' and '/api/' not in ctx:
            return jsonify({'code': 0, 'message': 'ignored benign access error', 'skipped': True}), 200

    # Deduplicate within 5 min. app.log 与 service_error.log 记录同一条 WARNING，
    # 按 context 去重可避免同一错误在事件中心出现两遍；context 为空时退回按文件去重。
    ctx = (context or '').strip()
    if ctx:
        ctx_key = hashlib.sha1(ctx.encode('utf-8', 'replace')).hexdigest()
        key = (error_type, keyword, ctx_key)
    else:
        key = (log_file, error_type, keyword)
    now = datetime.utcnow().timestamp()
    with _dedup_lock:
        last_seen = _log_alert_dedup.get(key, 0)
        if now - last_seen < _DEDUP_TTL:
            return jsonify({'code': 0, 'message': 'deduped', 'skipped': True}), 200
        _log_alert_dedup[key] = now

    from src.core.timeutil import cst_now as _cst_now
    cst_now = _cst_now().strftime('%Y-%m-%d %H:%M:%S')

    # 2026-08-26: log_scanner 的事件也要进 system_event_log 事件面板
    # 之前只发通知不写 DB,用户看不到。severity 跟 ERROR_PATTERNS 字典对齐
    try:
        from src.models.event_log import log_event
        _severity_map = {
            'DB错误': 'CRITICAL',
            'Python异常': 'CRITICAL',
            '网络错误': 'WARNING',
            'HTTP错误': 'WARNING',
        }
        _sev = _severity_map.get(error_type, 'WARNING')
        log_event(
            event_type='log_error',
            severity=_sev,
            message={
                'log_file': log_file,
                'error_type': error_type,
                'keyword': keyword,
                'context': context[:500] if context else '',
                'line_number': line_number,
            }
        )
    except Exception as _e:
        try:
            from flask import current_app
            current_app.logger.warning(f'ingest_log_alert: log_event failed: {_e}')
        except Exception:
            pass

    message_text = '\n'.join([
        "【日志异常检测】",
        f"扫描时间：{cst_now}",
        f"异常类型：{error_type}",
        f"关键词：{keyword}",
        f"日志文件：{log_file}",
        "",
        "上下文：",
        context[:500] if context else '—',
    ])

    # ── Direct channel lookup without going through main DB execute() ──
    # Read channel config directly from DB file (avoids connection pool lock)
    channel = _load_notify_channel_direct()
    if not channel:
        return jsonify({'code': 2, 'message': 'no channel configured'}), 200

    webhook_url = channel.get('config', {}).get('webhook_url', '')
    if not webhook_url:
        return jsonify({'code': 3, 'message': 'no webhook URL'}), 200

    # ── Send notification ──
    # 统一走 event_handler._deliver_event：企微/钉钉/飞书自适应（原裸 POST 只有企微
    # markdown 格式，渠道换飞书/钉钉即全部失败），并复用 IM 节流与失败重试一次。
    try:
        from src.core.event_handler import _deliver_event
        result = _deliver_event(channel, '绿盟监控 - 日志异常', message_text,
                                tag='Log alert ingest')
        if result is None:
            return jsonify({'code': 3, 'message': 'channel not supported'}), 200
        if result.success:
            return jsonify({'code': 0, 'message': 'notified'}), 200
        return jsonify({'code': 4, 'message': result.error_message or 'notify failed',
                        'skipped': False}), 200
    except Exception as e:
        return jsonify({'code': 5, 'message': f'notification failed: {e}', 'skipped': False}), 200


def _load_notify_channel_direct() -> dict | None:
    """Load the configured notify channel by reading the DB file directly.
    
    This bypasses the app's main DB connection to avoid lock contention
    when the main DB is in a bad state.
    
    NOTE: config is stored encrypted, so we need to decrypt it here
    just like get_by_id() does via _decrypt_config().
    """
    import os as _os
    from src.models.database import DB_PATH
    
    # Ensure DB_PATH is initialized (init_db() may not have been called
    # in this context, leaving DB_PATH='' and get_db() auto-inits it)
    if not DB_PATH:
        import sys as _sys
        if getattr(_sys, 'frozen', False):
            _env = _os.environ.get('MONITOR_DATA_DIR')
            if _env:
                data_dir = _env
            else:
                _exe_dir = _os.path.dirname(_sys.executable)
                _probe = _os.path.join(_exe_dir, 'data')
                try:
                    _os.makedirs(_probe, exist_ok=True)
                    with open(_os.path.join(_probe, '.probe'), 'w') as _f:
                        _f.write('')
                    _os.remove(_os.path.join(_probe, '.probe'))
                    data_dir = _probe
                except Exception:
                    data_dir = (_os.environ.get('LOCALAPPDATA', _os.path.expanduser('~/AppData/Local')) + '\\nsfocus-monitor-data' if _sys.platform == 'win32'
                               else _os.path.join(_os.path.expanduser('~/.local'), 'share', 'nsfocus-monitor-data'))
        else:
            data_dir = _os.getenv('MONITOR_DATA_DIR', _os.path.join(_os.path.dirname(__file__), '..', '..', '..', 'data'))
        data_dir = _os.path.abspath(data_dir)
        _os.makedirs(data_dir, exist_ok=True)
        from src.models import database as _db
        _db.DB_PATH = _os.path.join(data_dir, 'nsfocus_monitor.db')
        DB_PATH = _db.DB_PATH
    
    try:
        conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=5.0)
        conn.row_factory = sqlite3.Row
        # Get channel_id from system_event_config
        cfg_row = conn.execute(
            "SELECT channel_id FROM system_event_config LIMIT 1"
        ).fetchone()
        if not cfg_row or not cfg_row['channel_id']:
            conn.close()
            return None
        channel_id = cfg_row['channel_id']
        # Get channel config
        chan_row = conn.execute(
            "SELECT * FROM channels WHERE id = ?", (channel_id,)
        ).fetchone()
        conn.close()
        if not chan_row:
            return None
        # Decrypt config (same as _decrypt_config in channel.py)
        from src.core.crypto import decrypt
        import json as _json
        row = dict(chan_row)
        if row.get('config'):
            try:
                row['config'] = _json.loads(decrypt(row['config']))
            except Exception:
                row['config'] = {}
        return row
    except Exception:
        return None



