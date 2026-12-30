"""发布节奏学习与超期告警。"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from src.core.release_watch import (
    _full_url, learn_cadence, never_collected_severity, overdue_thresholds,
    publish_dates_from_items, record_publish_baseline, severity_for,
)

NOW = datetime(2026, 11, 25, 8, 0, tzinfo=timezone.utc)
BASE = 'https://update.nsfocus.com'


@pytest.fixture
def db(tmp_path, monkeypatch):
    import src.models.database as db_mod

    monkeypatch.setattr(db_mod, 'DB_PATH', str(tmp_path / 'nsfocus.db'))
    if hasattr(db_mod._local, 'conn'):
        monkeypatch.setattr(db_mod._local, 'conn', None)
    db_mod.get_db()
    from src.models import init_all_tables
    init_all_tables()
    # 种子会灌入真实产品，测试里只要自建数据
    db_mod.execute("DELETE FROM content_sources")
    return db_mod


def _dt(days, hours=0):
    return NOW + timedelta(days=days, hours=hours)


def _seed_source(sid=1, name='测试产品', paths=None, last_collected=None,
                 health='ok'):
    from src.models.database import execute

    pkg = {'types': ['rule'], 'paths': paths or [], 'modes': {}}
    execute(
        "INSERT INTO content_sources "
        "(id, name, source_type, is_active, created_at, last_collected_at, "
        " health_status, package_type_discovered) "
        "VALUES (?, ?, 'nsfocus', 1, '2026-01-01 00:00:00', ?, ?, ?)",
        (sid, name, (last_collected or NOW).strftime('%Y-%m-%d %H:%M:%S'),
         health, json.dumps(pkg, ensure_ascii=False)),
    )


def _path(slug, version='V1', pkg='规则升级包', types=None):
    return {
        'url': f'/update/test/{slug}',
        'chain': ['测试产品', '列表', version, pkg],
        'types': types or ['rule'],
    }


def _seed_snapshot(sid, slug, published, status='active'):
    from src.models.database import execute

    url = _full_url(f'/update/test/{slug}')
    execute(
        "INSERT INTO snapshots "
        "(source_id, product_name, version_branch, package_type, file_name, "
        " md5_hash, published_at, source_url, path_id, status, "
        " first_seen_at, last_seen_at) "
        "VALUES (?, '测试产品', 'V1', 'rule', ?, ?, ?, ?, 'pid', ?, "
        "        ?, ?)",
        (sid, f'{slug}-{published}.bin', f'md5-{slug}-{published}', published,
         url, status,
         published, published),
    )


def _make_overdue_source(sid=1):
    _seed_source(sid, paths=[_path('rule')], last_collected=NOW)
    for days in (-50, -40, -30, -20):
        _seed_snapshot(sid, 'rule', _dt(days).strftime('%Y-%m-%d %H:%M:%S'))


def _events(event_type=None):
    from src.models.database import query
    sql = "SELECT * FROM system_event_log"
    params = ()
    if event_type:
        sql += " WHERE event_type = ?"
        params = (event_type,)
    sql += " ORDER BY id"
    return query(sql, params)


def _update_health(sid, now):
    from src.models.database import execute
    execute("UPDATE content_sources SET last_collected_at=?, health_status='ok' "
            "WHERE id=?", (now.strftime('%Y-%m-%d %H:%M:%S'), sid))


# ── 纯函数 ────────────────────────────────────────────────────────────────

def test_learn_cadence_uses_median_gap():
    dates = ['2026-01-01', '2026-01-08', '2026-01-15', '2026-01-22',
             '2026-01-29']
    assert learn_cadence(dates) == (7.0, 5)


def test_learn_cadence_collapses_same_day_and_orders():
    dates = ['2026-01-08', '2026-01-01', '2026-01-01', '2026-01-15',
             '2026-01-22']
    assert learn_cadence(dates) == (7.0, 4)


def test_learn_cadence_needs_four_distinct_dates():
    assert learn_cadence(['2026-01-01', '2026-01-08', '2026-01-15']) == (None, 3)
    assert learn_cadence([]) == (None, 0)


def test_severity_bands():
    assert overdue_thresholds(1) == (6.0, 30.0)
    assert severity_for(5, 1) == ''
    assert severity_for(7, 1) == 'WARNING'
    assert severity_for(31, 1) == 'CRITICAL'
    assert severity_for(44, 30) == ''
    assert severity_for(46, 30) == 'WARNING'
    assert severity_for(91, 30) == 'CRITICAL'


def test_never_collected_severity():
    assert never_collected_severity(13) == ''
    assert never_collected_severity(14) == 'WARNING'
    assert never_collected_severity(30) == 'CRITICAL'


def test_full_url_matches_collector_rules():
    assert _full_url('/update/a') == BASE + '/update/a'
    assert _full_url('update/a') == BASE + '/update/a'
    assert _full_url('https://example.com/a') == 'https://example.com/a'
    assert _full_url('//example.com/a') == '//example.com/a'


# ── 集成：超期 → 升级 → 恢复 ──────────────────────────────────────────────

def test_overdue_warning_escalates_then_recovers(db):
    from src.core.release_watch import check_release_cadence

    _make_overdue_source()

    stats = check_release_cadence(now=NOW, notify=False)
    assert stats['overdue'] == 1
    events = _events('release_overdue')
    assert len(events) == 1
    assert events[0]['severity'] == 'WARNING'
    msg = json.loads(events[0]['message'])
    assert msg['kind'] == 'overdue'
    assert msg['expected_days'] == 10.0
    assert msg['overdue_days'] == 20.0

    # 同一级别 7 天内不重发
    check_release_cadence(now=NOW + timedelta(days=1), notify=False)
    assert len(_events('release_overdue')) == 1

    # 超过 3 倍间隔且 >= 30 天 → CRITICAL，旧告警自动关闭
    later = NOW + timedelta(days=15)
    _update_health(1, later)
    stats = check_release_cadence(now=later, notify=False)
    assert stats['overdue'] == 1
    events = _events('release_overdue')
    assert len(events) == 2
    assert events[0]['resolved_at'] is not None
    assert events[1]['severity'] == 'CRITICAL'
    assert events[1]['resolved_at'] is None

    # 收到新包 → 自动恢复
    recovered_at = later + timedelta(days=1)
    _seed_snapshot(1, 'rule', recovered_at.strftime('%Y-%m-%d %H:%M:%S'))
    _update_health(1, recovered_at)
    stats = check_release_cadence(now=recovered_at, notify=False)
    assert stats['recovered'] == 1
    assert len(_events('release_recovered')) == 1
    assert all(e['resolved_at'] is not None for e in _events('release_overdue'))
    from src.models.database import query
    state = query("SELECT * FROM release_watch_state")[0]
    assert state['severity'] == ''


def test_old_branch_with_newer_sibling_is_ignored(db):
    from src.core.release_watch import check_release_cadence

    _seed_source(1, paths=[_path('old', 'V1'), _path('new', 'V2')],
                 last_collected=NOW)
    # 旧分支停在 200 天前
    for days in (-230, -220, -210, -200):
        _seed_snapshot(1, 'old', _dt(days).strftime('%Y-%m-%d %H:%M:%S'))
    # 同类型新分支仍在更新
    for days in (-40, -20, -10, -1):
        _seed_snapshot(1, 'new', _dt(days).strftime('%Y-%m-%d %H:%M:%S'))

    stats = check_release_cadence(now=NOW, notify=False)
    assert stats['overdue'] == 0
    assert _events('release_overdue') == []


def test_history_chain_is_skipped(db):
    from src.core.release_watch import check_release_cadence

    path = _path('hist')
    path['chain'] = ['测试产品', '历史版本列表', 'V0', '规则升级包']
    _seed_source(1, paths=[path], last_collected=NOW)
    for days in (-50, -40, -30, -20):
        _seed_snapshot(1, 'hist', _dt(days).strftime('%Y-%m-%d %H:%M:%S'))

    stats = check_release_cadence(now=NOW, notify=False)
    assert stats['overdue'] == 0


def test_unhealthy_source_does_not_alert_or_recover(db):
    from src.models.database import query
    from src.core.release_watch import check_release_cadence

    _make_overdue_source()
    check_release_cadence(now=NOW, notify=False)
    assert query("SELECT severity FROM release_watch_state")[0]['severity'] == 'WARNING'

    # 采集停摆 10 天：不新增、不恢复
    stopped = NOW + timedelta(days=10)
    from src.models.database import execute
    execute("UPDATE content_sources SET last_collected_at=? WHERE id=1",
            ((NOW - timedelta(days=10)).strftime('%Y-%m-%d %H:%M:%S'),))
    stats = check_release_cadence(now=stopped, notify=False)
    assert stats['overdue'] == 0
    assert stats['recovered'] == 0
    assert query("SELECT severity FROM release_watch_state")[0]['severity'] == 'WARNING'


# ── 叶子图标提示 ──────────────────────────────────────────────────────────

def test_build_leaf_hints_reports_overdue_leaf(db):
    from src.core.release_watch import build_leaf_hints, check_release_cadence
    from src.models.snapshot import list_sources

    _make_overdue_source()
    check_release_cadence(now=NOW, notify=False)

    hints = build_leaf_hints(list_sources('nsfocus'), now=NOW)
    hint = hints[(1, _full_url('/update/test/rule'))]
    assert hint['state'] == 'overdue'
    assert hint['days'] == 20.0
    assert hint['expected_days'] == 10.0
    assert hint['severity'] == 'WARNING'


def test_build_leaf_hints_skips_healthy_path(db):
    from src.core.release_watch import build_leaf_hints, check_release_cadence
    from src.models.snapshot import list_sources

    _seed_source(1, paths=[_path('fresh')], last_collected=NOW)
    for days in (-10, -8, -6, -2):
        _seed_snapshot(1, 'fresh', _dt(days).strftime('%Y-%m-%d %H:%M:%S'))
    check_release_cadence(now=NOW, notify=False)

    assert build_leaf_hints(list_sources('nsfocus'), now=NOW) == {}


def test_api_attaches_leaf_hint_to_path(db):
    from flask import Flask
    from src.core.release_watch import _full_url
    from src.models.database import execute
    from src.web.routes import api_routes

    path = _path('rule')
    _seed_source(1, paths=[path], last_collected=NOW)
    execute("UPDATE content_sources SET package_type=? WHERE id=1",
            (json.dumps({'types': ['rule'], 'paths': [path], 'modes': {}},
                        ensure_ascii=False),))
    # 这条断言验证 API 用真实时钟（而非测试里的 NOW），所以种子也按真实时间
    # 回推，避免测试运行日一过就超出 days 上限。
    real_now = datetime.now(timezone.utc)
    execute(
        "INSERT INTO release_watch_state "
        "(source_id, url, product_name, chain, first_seen_at, baseline, "
        " last_package_at, cadence_days, sample_count, severity, "
        " last_alert_at, last_checked_at) "
        "VALUES (1, ?, '测试产品', ?, ?, 1, ?, 10, 4, 'WARNING', '', ?)",
        (_full_url(path['url']), json.dumps(path['chain'], ensure_ascii=False),
         (real_now - timedelta(days=40)).strftime('%Y-%m-%d %H:%M:%S'),
         (real_now - timedelta(days=20)).strftime('%Y-%m-%d %H:%M:%S'),
         real_now.strftime('%Y-%m-%d %H:%M:%S')),
    )

    # 超期检测默认关闭，此用例验证开启时 API 仍会附加叶子超期提示
    execute("INSERT OR REPLACE INTO system_settings (key, value, updated_at) "
            "VALUES ('release_watch_enabled', '1', datetime('now'))")

    from src.web.auth import create_token
    app = Flask(__name__)
    app.register_blueprint(api_routes.bp_latest)
    resp = app.test_client().get(
        '/api/latest/snapshots',
        headers={'Authorization': 'Bearer ' + create_token(1, 'tester')})
    assert resp.status_code == 200
    paths = resp.get_json()['data']['1']['package_type']['paths']
    hint = paths[0]['hint']
    assert hint['state'] == 'overdue'
    assert hint['severity'] == 'WARNING'
    assert hint['expected_days'] == 10.0
    assert 20 <= hint['days'] < 22  # API uses the real clock, not NOW


# ── 集成：从未采到数据 ────────────────────────────────────────────────────

def test_never_collected_only_watches_urls_added_after_baseline(db):
    from src.models.database import execute
    from src.core.release_watch import check_release_cadence

    data_path = _path('data', 'V1')
    empty_path = _path('empty', 'V1')
    _seed_source(1, paths=[data_path, empty_path], last_collected=NOW)
    for days in (-40, -30, -20, -1):
        _seed_snapshot(1, 'data', _dt(days).strftime('%Y-%m-%d %H:%M:%S'))

    # 首次运行：两条路径都静默建基线
    stats = check_release_cadence(now=NOW, notify=False)
    assert stats['overdue'] == 0
    assert stats['baselined'] == 2

    # 即使等 60 天，上线时已存在的空路径也不报
    day60 = NOW + timedelta(days=60)
    _seed_snapshot(1, 'data', day60.strftime('%Y-%m-%d %H:%M:%S'))
    _update_health(1, day60)
    stats = check_release_cadence(now=day60, notify=False)
    assert stats['overdue'] == 0

    # 新出现的空路径（例如厂商改 URL 后被重新发现）进入观察期
    new_empty = _path('new-empty', 'V1')
    pkg = {'types': ['rule'], 'paths': [data_path, empty_path, new_empty],
           'modes': {}}
    execute("UPDATE content_sources SET package_type_discovered=? WHERE id=1",
            (json.dumps(pkg, ensure_ascii=False),))
    day61 = NOW + timedelta(days=61)
    _seed_snapshot(1, 'data', day61.strftime('%Y-%m-%d %H:%M:%S'))
    _update_health(1, day61)
    check_release_cadence(now=day61, notify=False)
    assert _events('release_overdue') == []

    # 观察 15 天仍为空 → WARNING
    day76 = NOW + timedelta(days=76)
    _seed_snapshot(1, 'data', day76.strftime('%Y-%m-%d %H:%M:%S'))
    _update_health(1, day76)
    stats = check_release_cadence(now=day76, notify=False)
    assert stats['overdue'] == 1
    events = _events('release_overdue')
    assert len(events) == 1
    assert events[0]['severity'] == 'WARNING'
    msg = json.loads(events[0]['message'])
    assert msg['kind'] == 'never_collected'

    # 观察 31 天 → CRITICAL
    day92 = NOW + timedelta(days=92)
    _seed_snapshot(1, 'data', day92.strftime('%Y-%m-%d %H:%M:%S'))
    _update_health(1, day92)
    stats = check_release_cadence(now=day92, notify=False)
    assert stats['overdue'] == 1
    events = _events('release_overdue')
    assert len(events) == 2
    assert events[1]['severity'] == 'CRITICAL'
    assert events[0]['resolved_at'] is not None


# ── 全量发布日期基线与采集后即时调整 ──────────────────────────────────────

def test_publish_dates_from_items_dedups_and_sorts_full_history():
    class Item:
        def __init__(self, published_at):
            self.published_at = published_at

    items = [
        {'published_at': '2026-01-22T08:00:00'},
        Item('2026-01-01T08:00:00'),
        Item('2026-01-01T09:00:00'),   # 同一天多个包只算一个日期
        {'published_at': ''},
        {'published_at': None},
        {'published_at': '2026-01-15'},
    ]
    assert publish_dates_from_items(items) == [
        '2026-01-01', '2026-01-15', '2026-01-22']


def test_record_baseline_persists_full_history_and_adjusts_on_new_package(db):
    from src.models.database import execute
    from src.models import release_watch as state_model

    _seed_source(1, paths=[_path('rule')], last_collected=NOW)
    url = _full_url('/update/test/rule')
    # 已有状态行但还没有节奏（样本不足）
    execute(
        "INSERT INTO release_watch_state "
        "(source_id, url, product_name, chain, first_seen_at, baseline) "
        "VALUES (1, ?, '测试产品', '[]', '2026-01-01 00:00:00', 1)",
        (url,),
    )

    items = [{'published_at': d} for d in
             ('2026-01-01', '2026-01-08', '2026-01-15')]
    assert record_publish_baseline(1, url, items) == (None, 3)
    assert state_model.load_baselines()[(1, url)] == [
        '2026-01-01', '2026-01-08', '2026-01-15']
    row = state_model.load_states()[(1, url)]
    assert row['sample_count'] == 3
    assert row['cadence_days'] == 0

    # 采到新包（第 4 个发布日期）后基线自动扩展，节奏即时可算
    items.append({'published_at': '2026-01-22'})
    assert record_publish_baseline(1, url, items) == (7.0, 4)
    assert state_model.load_baselines()[(1, url)][-1] == '2026-01-22'
    row = state_model.load_states()[(1, url)]
    assert row['sample_count'] == 4
    assert row['cadence_days'] == 7.0


def test_check_uses_full_baseline_beyond_snapshot_retention(db):
    from src.core.release_watch import check_release_cadence
    from src.models import release_watch as state_model

    _seed_source(1, paths=[_path('rule')], last_collected=NOW)
    url = _full_url('/update/test/rule')
    # 快照保留策略只剩最近 2 个日期，单独用快照无法学到节奏
    all_dates = [_dt(d).strftime('%Y-%m-%d') for d in (-60, -50, -40, -30, -20, -10)]
    for d in all_dates[-2:]:
        _seed_snapshot(1, 'rule', d + ' 08:00:00')
    record_publish_baseline(
        1, url, [{'published_at': d} for d in all_dates])

    check_release_cadence(now=NOW, notify=False)
    row = state_model.load_states()[(1, url)]
    assert row['sample_count'] == 6
    assert row['cadence_days'] == 10.0

    # 页面出现新包后基线追加日期，样本数随全量数据增长
    all_dates.append(_dt(0).strftime('%Y-%m-%d'))
    _seed_snapshot(1, 'rule', _dt(0).strftime('%Y-%m-%d %H:%M:%S'))
    record_publish_baseline(
        1, url, [{'published_at': d} for d in all_dates])
    assert state_model.load_baselines()[(1, url)] == all_dates
    row = state_model.load_states()[(1, url)]
    assert row['sample_count'] == 7
    assert row['cadence_days'] == 10.0
