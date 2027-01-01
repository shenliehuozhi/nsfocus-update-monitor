# -*- coding: utf-8 -*-
"""「在线读取」：/api/latest/online-packages 路由与 NsfocusCollector.fetch_online_items。

在线读取为只读功能：直接抓取绿盟站点已发现的列表页，返回全部升级包
（名称/版本/MD5/大小/描述/发布时间），不查历史、不写库、不触发通知。
"""
import json
from types import SimpleNamespace

import src.collectors.nsfocus as nsfocus_mod
from src.collectors.nsfocus import NsfocusCollector


def test_route_and_frontend_wiring():
    src = open('src/web/routes/api_routes.py', encoding='utf-8').read()
    assert "@bp_latest.route('/online-packages', methods=['GET'])" in src
    assert 'def online_packages():' in src
    assert 'collector.fetch_online_items(source_id, chain_prefix)' in src
    assert "get_active_sessions" in src
    assert "'download_id': ti.download_id or 0" in src
    data = open('src/web/static/js/data.js', encoding='utf-8').read()
    assert "api('/latest/online-packages?source_id=' + encodeURIComponent(_dataSelectedSid))" in data
    assert 'function dataOnlineRead()' in data
    assert 'function dataOnlineBack()' in data
    assert 'function dataRenderOnline()' in data
    # 在线列表下载按钮：与本地 feed 同款 vendor 直链
    assert 'online-c-dl' in data
    assert "vendorBase() + '/update/downloads/id/'" in data
    assert 'feed-act-dl' in data
    css = open('src/web/static/css/app.css', encoding='utf-8').read()
    for needle in ('.online-list{', '.online-row{', '.online-c-md5{', '.online-errors{', '.online-c-dl{'):
        assert needle in css, needle


def _paths_row(paths):
    return [{'name': '产品A', 'display_name': '产品A',
             'package_type_discovered': json.dumps(paths)}]


def _legacy_row(paths, discovered=''):
    """老产品行：package_type_discovered 为空，完整路径在旧 package_type 字段。"""
    return [{'name': '产品A', 'display_name': '产品A',
             'package_type_discovered': discovered,
             'package_type': json.dumps(paths)}]


def _mk_collector(monkeypatch, pages):
    """pages: {url: html}。_extract_table_items 打桩返回单条假条目。"""
    c = NsfocusCollector()
    monkeypatch.setattr(c, '_delay', lambda *a, **k: None)

    def fake_get(url, timeout=None):
        assert url in pages, 'unexpected url: ' + url
        return SimpleNamespace(text=pages[url], url=url, history=[], status_code=200)

    monkeypatch.setattr(c.session, 'get', fake_get)

    def fake_extract(html, sid, prod, ver, pkg, page_url='', current_chain=None):
        return [SimpleNamespace(
            file_name=f'{ver}-{pkg}.bin', version_branch=ver, package_version='',
            md5_hash='a' * 32, file_size=123, description_raw='desc',
            published_at='2026-12-31T05:00:00', package_type=pkg, source_url=page_url)]

    monkeypatch.setattr(c, '_extract_table_items', fake_extract)
    monkeypatch.setattr(nsfocus_mod, 'join_url', lambda u: u)
    return c


def test_fetch_online_items_reads_all_paths_dedup_url(monkeypatch):
    paths = {'paths': [
        {'url': '/update/aV6/a', 'chain': ['产品A', 'V6', '标准列表']},
        {'url': '/update/aV6/a', 'chain': ['产品A', 'V6', '共享同URL的chain']},
        {'url': '/update/aV6/b', 'chain': ['产品A', 'V6', '信创列表']},
    ]}
    monkeypatch.setattr('src.models.database.query', lambda q, p: _paths_row(paths))
    c = _mk_collector(monkeypatch, {'/update/aV6/a': '<table></table>', '/update/aV6/b': '<table></table>'})
    r = c.fetch_online_items(7)
    assert r['product'] == '产品A'
    assert r['errors'] == []
    assert len(r['items']) == 2  # 同 URL 只抓一次（N chain → 1 列表页）
    assert {it.package_type for it in r['items']} == {'标准列表', '信创列表'}


def test_fetch_online_items_chain_prefix_filter(monkeypatch):
    paths = {'paths': [
        {'url': '/update/x/a', 'chain': ['产品A', 'V6', '标准列表']},
        {'url': '/update/x/b', 'chain': ['产品A', '海光系列', '信创列表']},
    ]}
    monkeypatch.setattr('src.models.database.query', lambda q, p: _paths_row(paths))
    c = _mk_collector(monkeypatch, {'/update/x/b': '<table></table>'})
    r = c.fetch_online_items(7, ['产品A', '海光系列'])
    assert len(r['items']) == 1 and r['items'][0].package_type == '信创列表'


def test_fetch_online_items_no_discovered_paths(monkeypatch):
    monkeypatch.setattr('src.models.database.query', lambda q, p: [
        {'name': '产品A', 'display_name': '', 'package_type_discovered': ''}])
    c = NsfocusCollector()
    r = c.fetch_online_items(7)
    assert r['items'] == [] and r['errors'] == ['该产品还没有已发现的路径，请先执行一次采集']


def test_fetch_online_items_fallback_to_legacy_package_type(monkeypatch):
    """RSAS/DMS/DSG 等老产品：package_type_discovered 为空，回退旧 package_type。"""
    paths = {'paths': [{'url': '/update/x/a', 'chain': ['产品A', 'V6', '标准列表']}]}
    monkeypatch.setattr('src.models.database.query',
                        lambda q, p: _legacy_row(paths))
    c = _mk_collector(monkeypatch, {'/update/x/a': '<table></table>'})
    r = c.fetch_online_items(7)
    assert r['errors'] == []
    assert len(r['items']) == 1 and r['items'][0].package_type == '标准列表'


def test_fetch_online_items_discovered_wins_over_legacy(monkeypatch):
    """两字段都有 paths 时优先 package_type_discovered，不重复抓取。"""
    disc = {'paths': [{'url': '/update/new/a', 'chain': ['产品A', 'V6', '标准列表']}]}
    legacy = {'paths': [{'url': '/update/old/a', 'chain': ['产品A', 'V6', '标准列表']}]}
    monkeypatch.setattr('src.models.database.query', lambda q, p: [
        {'name': '产品A', 'display_name': '产品A',
         'package_type_discovered': json.dumps(disc),
         'package_type': json.dumps(legacy)}])
    c = _mk_collector(monkeypatch, {'/update/new/a': '<table></table>'})
    r = c.fetch_online_items(7)
    assert r['errors'] == []
    assert len(r['items']) == 1
    assert r['items'][0].source_url.endswith('/update/new/a')


def test_fetch_online_items_session_error_stops(monkeypatch):
    paths = {'paths': [{'url': '/update/x/a', 'chain': ['产品A', 'V6', '标准列表']}]}
    monkeypatch.setattr('src.models.database.query', lambda q, p: _paths_row(paths))
    c = NsfocusCollector()
    monkeypatch.setattr(c, '_delay', lambda *a, **k: None)

    def fake_get(url, timeout=None):
        return SimpleNamespace(text='请登录', url='https://x/portal/login', history=[], status_code=200)

    monkeypatch.setattr(c.session, 'get', fake_get)
    monkeypatch.setattr(nsfocus_mod, 'join_url', lambda u: u)
    r = c.fetch_online_items(7)
    assert r['items'] == []
    assert any('会话' in e for e in r['errors'])
