"""邮件附件的本地临时缓存。

同一个升级包通常在一天内发给多个客户。开启缓存后，第一次发送把文件写到
data/attachment_cache/，后续发送直接读本地，避免重复从官网下载。

安全边界：
- 只缓存「不超过客户附件上限」的文件（由调用方通过 max_size 传入）；
- 命中时按快照 MD5 + 文件大小校验，不匹配直接丢弃重下；
- 缓存目录剩余空间低于 MIN_FREE_BYTES 时拒绝写入，避免写满磁盘；
- 过期文件按 mtime 清理，总占用超过上限时按最旧优先淘汰。
"""

import hashlib
import json
import os
import shutil
import threading
import time
from contextlib import contextmanager

from src.core.logger import get_logger

logger = get_logger('attachment_cache')

DEFAULT_TTL_HOURS = 24
DEFAULT_MAX_MB = 100
MIN_FREE_BYTES = 1024 ** 3
CACHE_DIR_ENV = 'MONITOR_ATTACHMENT_CACHE_DIR'

_KEY_LOCKS = {}
_KEY_LOCKS_GUARD = threading.Lock()
_LOCK = threading.RLock()


def _read_setting(key: str, default: str) -> str:
    try:
        from src.models import database
        rows = database.query("SELECT value FROM system_settings WHERE key = ?", (key,))
        if rows:
            return str(rows[0]['value'])
    except Exception as e:
        logger.debug(f'read setting {key} failed: {e}')
    return default


def _as_bool(value: str) -> bool:
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _clamp_int(value, default: int, low: int, high: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        num = default
    return max(low, min(num, high))


def get_settings() -> dict:
    """返回当前生效的缓存配置（未配置时使用安全默认值）。"""
    return {
        'enabled': _as_bool(_read_setting('attachment_cache_enabled', '0')),
        'ttl_hours': _clamp_int(
            _read_setting('attachment_cache_ttl_hours', str(DEFAULT_TTL_HOURS)),
            DEFAULT_TTL_HOURS, 1, 720,
        ),
        'max_mb': _clamp_int(
            _read_setting('attachment_cache_max_mb', str(DEFAULT_MAX_MB)),
            DEFAULT_MAX_MB, 10, 4096,
        ),
    }


def cache_dir() -> str:
    override = os.getenv(CACHE_DIR_ENV)
    if override:
        return override
    try:
        from src.models import database
        if database.DB_PATH:
            return os.path.join(os.path.dirname(database.DB_PATH), 'attachment_cache')
    except Exception:
        pass
    return os.path.join(os.getcwd(), 'data', 'attachment_cache')


def message_key(message) -> str:
    """同一升级包得到稳定 key：MD5 + 文件名 + 大小；缺 MD5 时退回 URL。"""
    md5 = (getattr(message, 'md5_hash', '') or '').strip().lower()
    name = getattr(message, 'file_name', '') or ''
    size = int(getattr(message, 'file_size', 0) or 0)
    if md5:
        seed = f'{md5}|{name}|{size}'
    else:
        seed = f'url|{getattr(message, "download_url", "") or ""}|{name}|{size}'
    return hashlib.sha256(seed.encode('utf-8')).hexdigest()[:32]


@contextmanager
def key_lock(key: str):
    """同一个包并发发送时只让一个线程下载，其余等它落盘后直接命中。"""
    with _KEY_LOCKS_GUARD:
        lock = _KEY_LOCKS.setdefault(key, threading.Lock())
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


def _data_path(key: str) -> str:
    return os.path.join(cache_dir(), key + '.bin')


def _meta_path(key: str) -> str:
    return os.path.join(cache_dir(), key + '.json')


def _read_meta(key: str) -> dict:
    try:
        with open(_meta_path(key), 'r', encoding='utf-8') as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _safe_filename(value) -> str:
    name = os.path.basename(str(value or '').replace('\\', '/'))
    name = name.replace('"', '').replace('\r', '').replace('\n', '')
    return name or 'attachment.bin'


def invalidate(key: str) -> None:
    """丢弃指定 key 的缓存条目。"""
    with _LOCK:
        _remove_entry(key)


def _remove_entry(key: str) -> None:
    for path in (_data_path(key), _meta_path(key)):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except Exception as e:
            logger.warning(f'Failed to remove cache file {path}: {e}')


def _check_content(message, content: bytes, max_size: int, log=None) -> bool:
    expected_size = int(getattr(message, 'file_size', 0) or 0)
    if expected_size <= 0 or expected_size > max_size:
        return False
    if not content or len(content) != expected_size:
        if log:
            log.warn(f'⚠️ 附件大小校验失败: 实际 {len(content)}B, 预期 {expected_size}B，不缓存')
        return False
    expected_md5 = (getattr(message, 'md5_hash', '') or '').strip().lower()
    if expected_md5:
        actual = hashlib.md5(content).hexdigest()
        if actual != expected_md5:
            if log:
                log.warn(f'⚠️ 附件 MD5 校验失败: 实际 {actual}, 预期 {expected_md5}，不缓存')
            return False
    return True


def lookup(message, max_size: int, log=None):
    """命中返回 (content_bytes, filename)，未命中/失效返回 None。"""
    cfg = get_settings()
    if not cfg['enabled']:
        return None
    if not _check_content_meta(message, max_size):
        return None

    key = message_key(message)
    data_path = _data_path(key)
    ttl_seconds = cfg['ttl_hours'] * 3600
    with _LOCK:
        try:
            st = os.stat(data_path)
        except OSError:
            return None
        if time.time() - st.st_mtime > ttl_seconds:
            _remove_entry(key)
            if log:
                log.info('  🕒 附件缓存已过期，删除后重新下载')
            return None
        if st.st_size != int(message.file_size):
            _remove_entry(key)
            return None
        try:
            with open(data_path, 'rb') as f:
                content = f.read()
        except OSError as e:
            logger.warning(f'Failed to read attachment cache {data_path}: {e}')
            return None

    expected_md5 = (getattr(message, 'md5_hash', '') or '').strip().lower()
    if expected_md5 and hashlib.md5(content).hexdigest() != expected_md5:
        with _LOCK:
            _remove_entry(key)
        if log:
            log.warn('⚠️ 附件缓存 MD5 不匹配，已丢弃')
        return None

    filename = _safe_filename(_read_meta(key).get('filename') or
                              getattr(message, 'file_name', ''))
    if log:
        log.ok(f'⚡ 附件缓存命中: {filename} ({len(content)}B)')
    return content, filename


def _check_content_meta(message, max_size: int) -> bool:
    size = int(getattr(message, 'file_size', 0) or 0)
    return 0 < size <= max_size


def _disk_free(path: str) -> int:
    probe = path
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    try:
        return shutil.disk_usage(probe or '.').free
    except OSError:
        return 0


def _purge_expired(max_bytes: int, ttl_seconds: int) -> tuple[int, int]:
    """删除过期文件并按总容量淘汰最旧文件。调用方需持有 _LOCK。"""
    now = time.time()
    entries = []
    removed = 0
    freed = 0
    directory = cache_dir()
    try:
        names = os.listdir(directory)
    except OSError:
        return 0, 0

    for name in names:
        if not name.endswith('.bin'):
            continue
        path = os.path.join(directory, name)
        try:
            st = os.stat(path)
        except OSError:
            continue
        key = name[:-4]
        if now - st.st_mtime > ttl_seconds:
            _remove_entry(key)
            removed += 1
            freed += st.st_size
            continue
        entries.append((st.st_mtime, path, st.st_size, key))

    total = sum(item[2] for item in entries)
    for _mtime, path, size, key in sorted(entries):
        if total <= max_bytes:
            break
        try:
            os.remove(path)
        except OSError:
            continue
        try:
            os.remove(_meta_path(key))
        except OSError:
            pass
        total -= size
        removed += 1
        freed += size
    return removed, freed


def store(message, content: bytes, filename: str, max_size: int, log=None) -> bool:
    """把已下载内容写入缓存。写入失败不影响本次发送。"""
    cfg = get_settings()
    if not cfg['enabled']:
        return False
    if not _check_content(message, content, max_size, log=log):
        return False
    max_bytes = cfg['max_mb'] * 1024 * 1024
    if len(content) > max_bytes:
        if log:
            log.warn(f'⚠️ 文件超过缓存上限 {cfg["max_mb"]}MB，不缓存')
        return False

    key = message_key(message)
    directory = cache_dir()
    with _LOCK:
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError as e:
            logger.warning(f'Failed to create attachment cache dir {directory}: {e}')
            return False
        if _disk_free(directory) - len(content) < MIN_FREE_BYTES:
            if log:
                log.warn('⚠️ 磁盘剩余空间不足 1GB，跳过附件缓存')
            return False

        data_path = _data_path(key)
        tmp_path = f'{data_path}.part.{os.getpid()}.{threading.get_ident()}'
        try:
            with open(tmp_path, 'wb') as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, data_path)
            meta = {
                'url': getattr(message, 'download_url', '') or '',
                'filename': _safe_filename(filename),
                'size': len(content),
                'md5': hashlib.md5(content).hexdigest(),
                'stored_at': int(time.time()),
            }
            with open(_meta_path(key), 'w', encoding='utf-8') as f:
                json.dump(meta, f, ensure_ascii=False)
        except OSError as e:
            logger.warning(f'Failed to write attachment cache {data_path}: {e}')
            for path in (tmp_path, data_path, _meta_path(key)):
                try:
                    os.remove(path)
                except OSError:
                    pass
            return False

        removed, freed = _purge_expired(max_bytes, cfg['ttl_hours'] * 3600)
        if log:
            log.ok(f'💾 附件已缓存: {meta["filename"]} ({len(content)}B)')
            if removed:
                log.info(f'  🧹 缓存清理: 删除 {removed} 个文件，释放 {freed // 1024}KB')
    return True


def stats() -> dict:
    """返回 {count, bytes}；目录不存在时返回 0。"""
    directory = cache_dir()
    count = 0
    total = 0
    try:
        names = os.listdir(directory)
    except OSError:
        return {'count': 0, 'bytes': 0}
    for name in names:
        if not name.endswith('.bin'):
            continue
        try:
            total += os.path.getsize(os.path.join(directory, name))
            count += 1
        except OSError:
            pass
    return {'count': count, 'bytes': total}


def disk_info() -> dict:
    """缓存目录所在磁盘的剩余空间与写入安全阈值。"""
    free = _disk_free(cache_dir())
    return {
        'free_bytes': free,
        'min_free_bytes': MIN_FREE_BYTES,
        'writable': free >= MIN_FREE_BYTES,
    }


def cleanup() -> dict:
    """按有效期和容量上限清理一次，返回 {removed, freed}。"""
    cfg = get_settings()
    with _LOCK:
        removed, freed = _purge_expired(cfg['max_mb'] * 1024 * 1024, cfg['ttl_hours'] * 3600)
    return {'removed': removed, 'freed': freed}


def clear() -> dict:
    """删除全部缓存文件，返回 {removed, freed}。"""
    with _LOCK:
        directory = cache_dir()
        removed = 0
        freed = 0
        try:
            names = os.listdir(directory)
        except OSError:
            return {'removed': 0, 'freed': 0}
        for name in names:
            if not (name.endswith('.bin') or name.endswith('.json') or '.part.' in name):
                continue
            path = os.path.join(directory, name)
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
            try:
                os.remove(path)
            except OSError:
                continue
            if name.endswith('.bin'):
                removed += 1
            freed += size
        return {'removed': removed, 'freed': freed}
