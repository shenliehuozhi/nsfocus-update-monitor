"""站点域名（绿盟更新站基础地址）配置回归测试。"""
import hashlib

from src.core import site_url as su


def test_normalize_base_url_accepts_host_without_scheme_and_trims_slash():
    assert su.normalize_base_url('update.nsfocus.com') == 'https://update.nsfocus.com'
    assert su.normalize_base_url(' https://update.nsfocus.com/ ') == 'https://update.nsfocus.com'
    assert su.normalize_base_url('http://10.0.0.8:8080/update/') == 'http://10.0.0.8:8080/update'
    assert su.normalize_base_url('') == ''
    assert su.normalize_base_url('ftp://example.com') == ''
    assert su.normalize_base_url('not a url') == ''


def test_get_base_url_env_overrides_db_and_default(monkeypatch):
    monkeypatch.setattr(su, '_read_db_setting', lambda: 'https://db.example.com')
    monkeypatch.setenv('MONITOR_SITE_BASE_URL', 'https://env.example.com/')
    su.invalidate_site_base_cache()
    assert su.get_base_url(force=True) == 'https://env.example.com'
    assert su.get_host() == 'env.example.com'
    assert su.get_site_url() == 'https://env.example.com/'

    monkeypatch.delenv('MONITOR_SITE_BASE_URL', raising=False)
    su.invalidate_site_base_cache()
    assert su.get_base_url(force=True) == 'https://db.example.com'

    monkeypatch.setattr(su, '_read_db_setting', lambda: '')
    su.invalidate_site_base_cache()
    assert su.get_base_url(force=True) == su.DEFAULT_BASE_URL


def test_join_url_keeps_absolute_and_prefixes_relative(monkeypatch):
    monkeypatch.setattr(su, '_read_db_setting', lambda: 'https://new.example.com')
    monkeypatch.delenv('MONITOR_SITE_BASE_URL', raising=False)
    su.invalidate_site_base_cache()
    assert su.join_url('/update/listA') == 'https://new.example.com/update/listA'
    assert su.join_url('update/listA') == 'https://new.example.com/update/listA'
    assert su.join_url('https://other.example.com/x') == 'https://other.example.com/x'


def test_rewrite_stored_urls_migrates_snapshots_and_path_id(monkeypatch):
    old_base = 'https://old.example.com'
    new_base = 'https://new.example.com'
    old_url = old_base + '/update/listA/v/1'
    new_url = new_base + '/update/listA/v/1'

    executed = []

    import src.models.database as db

    def fake_query(sql, params=()):
        if 'FROM snapshots' in sql:
            return [{'id': 1, 'source_url': old_url}]
        if 'FROM release_watch_state' in sql:
            return [{'id': 2, 'url': old_url}]
        if 'FROM path_eol_marks' in sql:
            return [{'id': 3, 'url': old_url}]
        if 'FROM system_event_log' in sql:
            return [{'id': 4, 'source_url': old_url}]
        return []

    def fake_execute(sql, params=()):
        executed.append((sql, params))

    monkeypatch.setattr(db, 'query', fake_query)
    monkeypatch.setattr(db, 'execute', fake_execute)

    result = su.rewrite_stored_urls(old_base, new_base)
    assert result['snapshots'] == 1
    assert result['release_watch_state'] == 1
    assert result['path_eol_marks'] == 1
    assert result['system_event_log'] == 1
    snap_calls = [p for sql, p in executed if sql.startswith('UPDATE snapshots')]
    assert snap_calls == [(new_url, hashlib.md5(new_url.encode()).hexdigest()[:12], 1)]
    assert any(sql.startswith('UPDATE release_watch_state') and p == (new_url, 2) for sql, p in executed)
    assert any(sql.startswith('UPDATE system_event_log') and p == (new_url, 4) for sql, p in executed)
    assert su.rewrite_stored_urls(old_base, old_base)['snapshots'] == 0
