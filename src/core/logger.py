"""Structured logging configuration with runtime level control."""

import os
import sys
import time
import logging
import logging.handlers
import threading
from typing import Optional

from src.core.log_patterns import BRIDGE_CODES, BRIDGE_PATTERNS

_logger = None
_file_handler: Optional[logging.FileHandler] = None
_console_handler: Optional[logging.StreamHandler] = None
_debug_restore_timer: Optional[threading.Timer] = None
_debug_restore_deadline: Optional[float] = None
_log_dir = None

# Shared rotation config (10 MB per file, keep 10 backups)
_ROTATE_MAX_BYTES = 10 * 1024 * 1024
_ROTATE_BACKUP_COUNT = 10

# Canonical log formats. All active log files use local time (%Y-%m-%d %H:%M:%S)
# and the same "[LEVEL] <name>: <message>" shape, except access.log whose
# compact level-less line (ip method path status duration) is its own format.
LOG_FORMAT = '%(asctime)s [%(levelname)s] %(name)s: %(message)s'
LOG_DATETIME_FMT = '%Y-%m-%d %H:%M:%S'
ACCESS_LOG_FORMAT = '%(asctime)s %(message)s'


def resolve_log_dir() -> str:
    """Resolve the active log directory: $MONITOR_LOG_DIR or <project>/logs.

    Cached on first call. Replaces the old per-module defaults (/tmp,
    hard-coded /root/nsfocus-monitor/logs) so every log file lands together.
    """
    global _log_dir
    if _log_dir:
        return _log_dir
    d = os.getenv('MONITOR_LOG_DIR', '').strip()
    if not d:
        # src/core/logger.py -> project root
        d = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            'logs',
        )
    os.makedirs(d, exist_ok=True)
    _log_dir = d
    return _log_dir



def _resolve_level(name: str) -> int:
    """Resolve log level from env or string."""
    level_map = {
        'DEBUG': logging.DEBUG,
        'INFO': logging.INFO,
        'WARNING': logging.WARNING,
        'ERROR': logging.ERROR,
    }
    return level_map.get(name.upper(), logging.INFO)


def _console_log_level() -> int:
    """stderr 在 systemd 下被无轮转追加到文件，全量 INFO 会持续膨胀（曾达 390M）。

    交互终端保留 INFO 方便调试；stderr 被重定向到文件/管道时只留 WARNING+。
    MONITOR_CONSOLE_LOG_LEVEL 可显式覆盖。
    """
    name = os.getenv('MONITOR_CONSOLE_LOG_LEVEL', '').strip().upper()
    if name:
        return _resolve_level(name)
    try:
        interactive = sys.stderr.isatty()
    except Exception:
        interactive = False
    return logging.INFO if interactive else logging.WARNING


class _LegacyErrorBridge(logging.Filter):
    """把尚未迁移的文本错误在日志写入瞬间转成结构化事件。

    命中 BRIDGE_PATTERNS 的记录会追加 [EVT:bridge_<code>] 标记并调用
    event_reporter.report_log_event（后台队列、5 分钟内按上下文去重）；
    后续 log_scanner 轮询看到标记即忽略，不会重复告警。
    监听器装饰在 handler 上，monitor.* 子 logger 与 werkzeug 等共用
    同一 handler 的记录都会经过这里。
    """

    _SKIP_LOGGERS = ('monitor.event_reporter', 'monitor.log_scanner')

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            name = record.name or ''
            if name.startswith(self._SKIP_LOGGERS):
                return True
            msg = record.getMessage()
            if '[EVT:' in msg:
                return True
            for error_type, patterns in BRIDGE_PATTERNS.items():
                for pattern in patterns:
                    if not pattern.search(msg):
                        continue
                    code = BRIDGE_CODES.get(error_type, 'legacy')
                    record.msg = f'{msg} [EVT:bridge_{code}]'
                    record.args = ()
                    try:
                        from src.core.event_reporter import report_log_event
                        report_log_event('app.log', error_type, pattern.pattern,
                                         context=msg, source='logger.bridge')
                    except Exception:
                        pass
                    return True
            return True
        except Exception:
            # 桥接自身异常绝不能影响正常写日志
            return True


def get_logger(name: str = 'monitor') -> logging.Logger:
    global _logger, _file_handler, _console_handler, _log_dir
    if _logger is not None:
        return _logger.getChild(name)

    _log_dir = resolve_log_dir()

    # Default level from env, fallback INFO
    default_level = _resolve_level(os.getenv('MONITOR_LOG_LEVEL', 'INFO'))

    fmt = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATETIME_FMT)

    # File handler with rotation (10 MB, keep 10)
    _file_handler = logging.handlers.RotatingFileHandler(
        os.path.join(_log_dir, 'app.log'),
        maxBytes=_ROTATE_MAX_BYTES,
        backupCount=_ROTATE_BACKUP_COUNT,
        encoding='utf-8'
    )
    _file_handler.setLevel(default_level)
    _file_handler.setFormatter(fmt)

    # Console handler — force UTF-8 on Windows (default GBK can't encode Unicode symbols like ►)
    _console_handler = logging.StreamHandler()
    try:
        import sys as _sys
        if _sys.platform == 'win32':
            _console_handler.stream.reconfigure(encoding='utf-8')
    except Exception:
        pass
    _console_handler.setLevel(_console_log_level())
    _console_handler.setFormatter(fmt)

    # 未迁移文本 → 结构化事件的写入时兜底（handler 级过滤器，覆盖所有子 logger）
    _bridge = _LegacyErrorBridge()
    _file_handler.addFilter(_bridge)
    _console_handler.addFilter(_bridge)

    _logger = logging.getLogger('monitor')
    _logger.setLevel(logging.DEBUG)  # Root logger DEBUG; handlers control actual output
    _logger.addHandler(_file_handler)
    _logger.addHandler(_console_handler)

    return _logger.getChild(name)


def get_log_dir() -> str:
    """Return the log directory path."""
    return resolve_log_dir()


def new_rotating_file_handler(filename: str, level: int = logging.INFO,
                              formatter: Optional[logging.Formatter] = None,
                              max_bytes: int = _ROTATE_MAX_BYTES,
                              backup_count: int = _ROTATE_BACKUP_COUNT
                              ) -> logging.handlers.RotatingFileHandler:
    """Create a RotatingFileHandler under the resolved log directory.

    Use this instead of plain FileHandler for all log files so they all
    get automatic rotation and cleanup.
    """
    log_dir = resolve_log_dir()
    handler = logging.handlers.RotatingFileHandler(
        os.path.join(log_dir, filename),
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding='utf-8'
    )
    handler.setLevel(level)
    if formatter is not None:
        handler.setFormatter(formatter)
    return handler


def get_file_logger(name: str, filename: str, *,
                    level: int = logging.INFO,
                    formatter: Optional[logging.Formatter] = None,
                    default_format: str = LOG_FORMAT,
                    max_bytes: int = _ROTATE_MAX_BYTES,
                    backup_count: int = _ROTATE_BACKUP_COUNT) -> logging.Logger:
    """Return a dedicated, non-propagating logger writing to <log_dir>/<filename>.

    Idempotent: once a logger has handlers it is returned as-is, so all call
    sites share one handler per file (no duplicate rotation on the same file).
    """
    lg = logging.getLogger(name)
    if lg.handlers:
        return lg
    lg.setLevel(level)
    lg.propagate = False
    if formatter is None:
        formatter = logging.Formatter(default_format, datefmt=LOG_DATETIME_FMT)
    lg.addHandler(new_rotating_file_handler(
        filename, level=level, formatter=formatter,
        max_bytes=max_bytes, backup_count=backup_count))
    return lg


def get_audit_logger() -> logging.Logger:
    """Shared security-audit logger (audit.log, 10 MB × 10, canonical format)."""
    return get_file_logger('audit', 'audit.log')


def log_audit(action: str, user_id='?', ip: Optional[str] = None,
              details: Optional[dict] = None) -> None:
    """Best-effort audit entry to audit.log (never raises).

    Line: 2026-12-27 12:00:00 [INFO] audit: [action] user_id=1 ip=1.2.3.4 details={...}
    ip is omitted when not in a request context (e.g. background thread).
    """
    try:
        ip_part = f' ip={ip}' if ip is not None else ''
        get_audit_logger().info(
            f'[{action}] user_id={user_id}{ip_part} details={details or {}}')
    except Exception:
        pass


def get_current_level() -> str:
    """Return current file handler level as string."""
    global _file_handler
    if _file_handler is None:
        return 'INFO'
    level_map = {
        logging.DEBUG: 'DEBUG',
        logging.INFO: 'INFO',
        logging.WARNING: 'WARNING',
        logging.ERROR: 'ERROR',
    }
    return level_map.get(_file_handler.level, 'INFO')


def set_log_level(level: str, auto_restore_minutes: int = 30) -> str:
    """Set log level at runtime. If DEBUG, auto-restore to INFO after N minutes.
    
    Args:
        level: 'DEBUG', 'INFO', 'WARNING', 'ERROR'
        auto_restore_minutes: auto-restore timeout (only for DEBUG)
    
    Returns:
        New level string (e.g. 'DEBUG')
    """
    global _file_handler, _console_handler, _debug_restore_timer, _debug_restore_deadline
    level_value = _resolve_level(level)

    if _file_handler:
        _file_handler.setLevel(level_value)

    # Cancel any pending restore timer
    if _debug_restore_timer:
        _debug_restore_timer.cancel()
        _debug_restore_timer = None
    _debug_restore_deadline = None

    # Auto-restore DEBUG to INFO after timeout
    if level_value == logging.DEBUG and auto_restore_minutes > 0:
        lg = get_logger('logger')
        lg.info(f'Debug mode enabled, auto-restore to INFO in {auto_restore_minutes}min')
        _debug_restore_deadline = time.time() + auto_restore_minutes * 60
        _debug_restore_timer = threading.Timer(
            auto_restore_minutes * 60,
            _auto_restore_info
        )
        _debug_restore_timer.daemon = True
        _debug_restore_timer.start()
    elif level_value != logging.DEBUG:
        lg = get_logger('logger')
        lg.info(f'Log level changed to {level}')

    return level.upper()


def get_debug_restore_info() -> Optional[dict]:
    """Return remaining auto-restore window while DEBUG is active, else None."""
    if get_current_level() != 'DEBUG' or not _debug_restore_deadline:
        return None
    remaining = max(0, int(round(_debug_restore_deadline - time.time())))
    if remaining <= 0:
        return None
    from datetime import datetime
    restore_at = datetime.fromtimestamp(_debug_restore_deadline).astimezone().isoformat(timespec='seconds')
    return {'auto_restore_at': restore_at, 'seconds_remaining': remaining}


def _auto_restore_info():
    """Timer callback: restore log level to INFO."""
    global _file_handler, _debug_restore_timer, _debug_restore_deadline
    if _file_handler:
        _file_handler.setLevel(logging.INFO)
    _debug_restore_timer = None
    _debug_restore_deadline = None
    lg = logging.getLogger('monitor.logger')
    lg.info('Debug mode auto-restored to INFO')
