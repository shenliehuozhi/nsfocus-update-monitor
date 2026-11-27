"""附件本地缓存测试。"""
import hashlib
import os
import sqlite3
import time
from email.mime.multipart import MIMEMultipart
from unittest.mock import MagicMock, patch

import pytest

from src.notifiers import attachment_cache
from src.notifiers.base import NotificationMessage
from src.notifiers.email import EmailNotifier


@pytest.fixture
def cache_env(monkeypatch, tmp_path):
    db_file = tmp_path / 'cache.db'
    import src.models.database as db_mod
    # 关闭上一个测试可能残留的连接，避免缓存目录/DB 指向已删除的临时文件
    db_mod.close_db()
    monkeypatch.setattr(db_mod, 'DB_PATH', str(db_file))
    monkeypatch.delenv(attachment_cache.CACHE_DIR_ENV, raising=False)
    monkeypatch.setattr(attachment_cache, 'MIN_FREE_BYTES', 0)

    con = sqlite3.connect(str(db_file))
    con.execute("CREATE TABLE system_settings (key TEXT PRIMARY KEY, value TEXT)")
    con.commit()
    con.close()
    yield db_file
    # 不让连接跨测试指向已删除的临时库；monkeypatch 只恢复 DB_PATH
    db_mod.close_db()


def _set(db_file, key, value):
    with sqlite3.connect(str(db_file)) as con:
        con.execute("INSERT OR REPLACE INTO system_settings (key, value) VALUES (?, ?)",
                    (key, str(value)))


def _enable(db_file, ttl=24, max_mb=100):
    _set(db_file, 'attachment_cache_enabled', '1')
    _set(db_file, 'attachment_cache_ttl_hours', str(ttl))
    _set(db_file, 'attachment_cache_max_mb', str(max_mb))


def _msg(content=b'hello world', name='sig.zip', md5=None, size=None, url='https://x/sig.zip'):
    return NotificationMessage(
        product_name='IPS',
        file_name=name,
        md5_hash=md5 if md5 is not None else hashlib.md5(content).hexdigest(),
        file_size=len(content) if size is None else size,
        download_url=url,
    )


def test_default_disabled(cache_env):
    cfg = attachment_cache.get_settings()
    assert cfg == {'enabled': False, 'ttl_hours': 24, 'max_mb': 100}
    m = _msg()
    assert attachment_cache.lookup(m, 10 * 1024 * 1024) is None
    assert attachment_cache.store(m, b'hello world', 'sig.zip', 10 * 1024 * 1024) is False


def test_store_and_lookup_hit(cache_env):
    _enable(cache_env)
    content = b'hello world'
    m = _msg(content)
    assert attachment_cache.store(m, content, 'sig.zip', 10 * 1024 * 1024) is True

    hit = attachment_cache.lookup(m, 10 * 1024 * 1024)
    assert hit is not None
    assert hit[0] == content
    assert hit[1] == 'sig.zip'
    assert os.path.exists(os.path.join(attachment_cache.cache_dir(),
                                       attachment_cache.message_key(m) + '.bin'))


def test_md5_mismatch_not_cached(cache_env):
    _enable(cache_env)
    m = _msg(md5='0' * 32)
    assert attachment_cache.store(m, b'hello world', 'sig.zip', 10 * 1024 * 1024) is False
    assert attachment_cache.stats()['count'] == 0


def test_size_mismatch_not_cached(cache_env):
    _enable(cache_env)
    m = _msg(size=999)
    assert attachment_cache.store(m, b'hello world', 'sig.zip', 10 * 1024 * 1024) is False
    assert attachment_cache.stats()['count'] == 0


def test_over_attachment_limit_not_cached(cache_env):
    _enable(cache_env)
    m = _msg()
    assert attachment_cache.store(m, b'hello world', 'sig.zip', 5) is False
    assert attachment_cache.stats()['count'] == 0


def test_expired_entry_removed(cache_env):
    _enable(cache_env)
    content = b'hello world'
    m = _msg(content)
    assert attachment_cache.store(m, content, 'sig.zip', 10 * 1024 * 1024) is True
    path = os.path.join(attachment_cache.cache_dir(),
                        attachment_cache.message_key(m) + '.bin')
    old = time.time() - 25 * 3600
    os.utime(path, (old, old))

    assert attachment_cache.lookup(m, 10 * 1024 * 1024) is None
    assert not os.path.exists(path)


def test_disk_guard_skips_store(cache_env, monkeypatch):
    _enable(cache_env)
    monkeypatch.setattr(attachment_cache, '_disk_free', lambda path: 0)
    assert attachment_cache.store(_msg(), b'hello world', 'sig.zip', 10 * 1024 * 1024) is False


def test_capacity_evicts_oldest(cache_env, monkeypatch):
    _enable(cache_env)
    monkeypatch.setattr(attachment_cache, 'get_settings',
                        lambda: {'enabled': True, 'ttl_hours': 24, 'max_mb': 1})
    blob = b'x' * (600 * 1024)
    m1 = _msg(blob, name='a.zip')
    m2 = _msg(blob, name='b.zip')
    assert attachment_cache.store(m1, blob, 'a.zip', 2 * 1024 * 1024) is True
    assert attachment_cache.store(m2, blob, 'b.zip', 2 * 1024 * 1024) is True

    assert attachment_cache.stats()['count'] == 1
    assert attachment_cache.lookup(m1, 2 * 1024 * 1024) is None
    assert attachment_cache.lookup(m2, 2 * 1024 * 1024) is not None


def test_disk_info_reports_free_and_threshold(cache_env, monkeypatch):
    monkeypatch.setattr(attachment_cache, 'MIN_FREE_BYTES', 1024 ** 3)
    monkeypatch.setattr(attachment_cache, '_disk_free', lambda _path: 512 * 1024 ** 2)
    info = attachment_cache.disk_info()
    assert info['free_bytes'] == 512 * 1024 ** 2
    assert info['min_free_bytes'] == 1024 ** 3
    assert info['writable'] is False

    monkeypatch.setattr(attachment_cache, '_disk_free', lambda _path: 2 * 1024 ** 3)
    assert attachment_cache.disk_info()['writable'] is True


def test_clear_removes_files(cache_env):
    _enable(cache_env)
    m = _msg()
    assert attachment_cache.store(m, b'hello world', 'sig.zip', 10 * 1024 * 1024) is True
    result = attachment_cache.clear()
    assert result['removed'] == 1
    assert attachment_cache.stats() == {'count': 0, 'bytes': 0}


def test_attach_file_uses_cache_on_second_send(cache_env):
    _enable(cache_env)
    content = b'cached-content'
    m = _msg(content)
    notifier = EmailNotifier()
    resp = MagicMock()
    resp.status_code = 200
    resp.headers = {}
    resp.content = content

    with patch('src.notifiers.email.requests.get', return_value=resp) as mock_get:
        first = MIMEMultipart()
        second = MIMEMultipart()
        assert notifier._attach_file(first, m, 10 * 1024 * 1024) is True
        assert notifier._attach_file(second, m, 10 * 1024 * 1024) is True

    assert mock_get.call_count == 1
    assert len(first.get_payload()) == 1
    assert len(second.get_payload()) == 1


def test_attach_file_skips_download_over_limit(cache_env):
    m = _msg(size=100)
    notifier = EmailNotifier()
    with patch('src.notifiers.email.requests.get') as mock_get:
        assert notifier._attach_file(MIMEMultipart(), m, 10) is False
    mock_get.assert_not_called()
