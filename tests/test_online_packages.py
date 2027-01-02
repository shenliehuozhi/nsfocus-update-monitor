# -*- coding: utf-8 -*-
"""「在线读取」：/api/latest/online-packages 路由与 NsfocusCollector.fetch_online_items。

在线读取为只读功能：直接抓取绿盟站点已发现的列表页，返回全部升级包
（名称/版本/MD5/大小/描述/发布时间），不查历史、不写库、不触发通知。
"""
import json
from types import SimpleNamespace

import pytest

import src.collectors.nsfocus as nsfocus_mod
from src.collectors.nsfocus import NsfocusCollector


@pytest.fixture(autouse=True)
def _clear_online_parse_cache():
    """每个用例前清空类级解析缓存，避免跨用例串扰。"""
    NsfocusCollector._ONLINE_PARSE_CACHE.clear()
    yield
    NsfocusCollector._ONLINE_PARSE_CACHE.clear()


def test_route_and_frontend_wiring():
    src = open('src/web/routes/api_routes.py', encoding='utf-8').read()
    assert "@bp_latest.route('/online-packages', methods=['GET'])" in src
    assert 'def online_packages():' in src
    assert 'collector.fetch_online_items(source_id, chain_prefix)' in src
    assert "get_active_sessions" in src
    assert "'download_id': ti.download_id or 0" in src
    data = open('src/web/static/js/data.js', encoding='utf-8').read()
    assert "api('/latest/online-packages?source_id=' + encodeURIComponent(_dataSelectedSid) + chainQ)" in data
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
    """路径来源与左侧目录树单一一致：package_type.paths。"""
    return [{'name': '产品A', 'display_name': '产品A',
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
        {'name': '产品A', 'display_name': '', 'package_type': ''}])
    c = NsfocusCollector()
    r = c.fetch_online_items(7)
    assert r['items'] == [] and r['errors'] == ['该产品还没有已发现的路径，请先执行一次采集']


def test_fetch_online_items_single_source_package_type(monkeypatch):
    """路径来源与左侧目录树单一一致：只读 package_type.paths，
    不再查 package_type_discovered（所有写入点都同步双写该字段）。"""
    paths = {'paths': [{'url': '/update/x/a', 'chain': ['产品A', 'V6', '标准列表']}]}
    monkeypatch.setattr('src.models.database.query',
                        lambda q, p: _paths_row(paths))
    c = _mk_collector(monkeypatch, {'/update/x/a': '<table></table>'})
    r = c.fetch_online_items(7)
    assert r['errors'] == []
    assert len(r['items']) == 1 and r['items'][0].package_type == '标准列表'
    # SQL 只查 package_type 一列，保证与目录树同源
    src = open('src/collectors/nsfocus.py', encoding='utf-8').read()
    seg = src[src.index('def fetch_online_items'):src.index('def _extract_table_items')]
    assert 'package_type_discovered' not in seg, '在线读取不应再依赖 discovered 字段'
    assert "SELECT name, display_name, package_type FROM content_sources" in seg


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


def _mk_counting_collector(monkeypatch, pages, extract_calls):
    """同 _mk_collector，但统计 _extract_table_items 调用次数到 extract_calls 列表。"""
    c = NsfocusCollector()
    monkeypatch.setattr(c, '_delay', lambda *a, **k: None)

    def fake_get(url, timeout=None):
        assert url in pages, 'unexpected url: ' + url
        return SimpleNamespace(text=pages[url], url=url, history=[], status_code=200)

    monkeypatch.setattr(c.session, 'get', fake_get)

    def fake_extract(html, sid, prod, ver, pkg, page_url='', current_chain=None):
        extract_calls.append(url_of(page_url))
        return [SimpleNamespace(
            file_name=f'{ver}-{pkg}.bin', version_branch=ver, package_version='',
            md5_hash='a' * 32, file_size=123, description_raw='desc',
            published_at='2026-12-31T05:00:00', package_type=pkg, source_url=page_url)]

    def url_of(page_url):
        for u in pages:
            if page_url.endswith(u):
                return u
        return page_url

    monkeypatch.setattr(c, '_extract_table_items', fake_extract)
    monkeypatch.setattr(nsfocus_mod, 'join_url', lambda u: u)
    return c


def test_fetch_online_items_html_cache_reuse(monkeypatch):
    """页面 HTML 与上次完全一致 → 复用解析结果不重复解析，cached_pages 透出。"""
    paths = {'paths': [
        {'url': '/update/x/a', 'chain': ['产品A', 'V6', '标准列表']},
        {'url': '/update/x/b', 'chain': ['产品A', 'V6', '信创列表']},
    ]}
    monkeypatch.setattr('src.models.database.query', lambda q, p: _paths_row(paths))
    pages = {'/update/x/a': '<table>v1</table>', '/update/x/b': '<table>v1</table>'}
    calls = []
    c = _mk_counting_collector(monkeypatch, pages, calls)
    r1 = c.fetch_online_items(7)
    assert r1['errors'] == [] and r1['cached_pages'] == 0
    assert len(r1['items']) == 2 and len(calls) == 2
    # 第二次读取：HTML 无变化 → 零解析、全部命中缓存
    r2 = c.fetch_online_items(7)
    assert r2['errors'] == [] and r2['cached_pages'] == 2
    assert len(r2['items']) == 2 and len(calls) == 2, '页面无变化时不应再次解析'
    # 前端/路由接线：cached_pages 透出 + toast 提示
    src = open('src/web/routes/api_routes.py', encoding='utf-8').read()
    assert "'cached_pages': result.get('cached_pages', 0)," in src
    data = open('src/web/static/js/data.js', encoding='utf-8').read()
    assert 'cached_pages' in data and '内容无变化已复用缓存' in data


def test_fetch_online_items_html_change_reparse(monkeypatch):
    """页面内容变化（如新增升级包）→ 重新解析并刷新缓存。"""
    paths = {'paths': [{'url': '/update/x/a', 'chain': ['产品A', 'V6', '标准列表']}]}
    monkeypatch.setattr('src.models.database.query', lambda q, p: _paths_row(paths))
    pages = {'/update/x/a': '<table>v1</table>'}
    calls = []
    c = _mk_counting_collector(monkeypatch, pages, calls)
    r1 = c.fetch_online_items(7)
    assert r1['cached_pages'] == 0 and len(calls) == 1
    pages['/update/x/a'] = '<table>v2 新增了升级包</table>'
    r2 = c.fetch_online_items(7)
    assert r2['cached_pages'] == 0 and len(calls) == 2, '页面变化应重新解析'
    assert r2['items'] and r2['items'][0].source_url.endswith('/update/x/a')


def test_fetch_online_items_cache_not_shared_across_chains(monkeypatch):
    """同 URL 不同 chain（ver/pkg 标签不同）→ 各自缓存，不串标签。"""
    paths = {'paths': [{'url': '/update/x/a', 'chain': ['产品A', 'V6', '标准列表']}]}
    monkeypatch.setattr('src.models.database.query', lambda q, p: _paths_row(paths))
    pages = {'/update/x/a': '<table>v1</table>'}
    calls = []
    c = _mk_counting_collector(monkeypatch, pages, calls)
    r1 = c.fetch_online_items(7, ['产品A', 'V6'])
    assert r1['items'][0].package_type == '标准列表'
    paths2 = {'paths': [{'url': '/update/x/a', 'chain': ['产品A', 'V6', '共享URL的另一chain']}]}
    monkeypatch.setattr('src.models.database.query', lambda q, p: _paths_row(paths2))
    r2 = c.fetch_online_items(7, ['产品A', 'V6'])
    assert r2['cached_pages'] == 0, 'chain 不同应重新解析'
    assert r2['items'][0].package_type == '共享URL的另一chain'
