"""订阅规则通知模板预览：渲染结果、样例驱动与 API 行为。"""
import pytest
from flask import Flask


# ── 纯函数层：走真实渲染路径的预览数据 ──────────────────────────────────

def test_preview_rejects_unknown_channel():
    from src.notifiers.preview import build_template_preview
    with pytest.raises(ValueError):
        build_template_preview('sms')


def test_preview_normalizes_template_and_channel_defaults():
    from src.notifiers.preview import build_template_preview
    # 空模板 → 渠道默认
    d = build_template_preview('dingtalk', None, 'normal')
    assert d['template'] == 'full'
    assert d['template_name'].startswith('模板 A')
    # 不支持组合（钉钉传 feishu_full）→ 回退渠道默认
    d = build_template_preview('dingtalk', 'feishu_full', 'normal')
    assert d['template'] == 'full'
    # 飞书只认 D
    d = build_template_preview('feishu', 'brief', 'normal')
    assert d['template'] == 'feishu_full'
    assert d['kind'] == 'post'
    # 未知样例名退化为标准样例
    d = build_template_preview('wecom', 'full', 'unknown')
    assert d['sample'] == 'normal'


def test_preview_normal_sample_full_is_single_message_for_im():
    from src.notifiers.preview import build_template_preview
    for ch in ('dingtalk', 'wecom'):
        d = build_template_preview(ch, 'full', 'normal')
        assert d['kind'] == 'markdown'
        assert d['part_count'] == 1
        assert d['total_bytes'] == d['parts'][0]['bytes']
        text = d['parts'][0]['text']
        assert 'NGFW_V6.0R02F03_update.bin' in text
        assert '注意事项' in text
        assert d['max_bytes'] == 4000
        assert any('单条发送' in h for h in d['hints'])


def test_preview_long_sample_full_splits_strip_trims_brief_minimal():
    from src.notifiers.preview import build_template_preview
    for ch in ('dingtalk', 'wecom'):
        full = build_template_preview(ch, 'full', 'long')
        strip = build_template_preview(ch, 'strip', 'long')
        brief = build_template_preview(ch, 'brief', 'long')

        # A 完整：超过 4KB 自动拆多条
        assert full['part_count'] >= 2
        assert any('拆分' in h for h in full['hints'])
        full_text = '\n'.join(p['text'] for p in full['parts'])
        assert 'Detailed Release Notes' in full_text

        # B 智能裁剪：连续英文段被移除、段落减少、体积下降
        strip_text = '\n'.join(p['text'] for p in strip['parts'])
        assert 'Detailed Release Notes' not in strip_text
        assert '本次更新' in strip_text
        assert strip['total_bytes'] < full['total_bytes']
        assert any('裁剪' in h for h in strip['hints'])

        # C 极简：只保留标题/元信息/详情链接，不推送描述正文
        brief_text = brief['parts'][0]['text']
        assert '详情见' in brief_text
        assert '本次更新' not in brief_text
        assert brief['total_bytes'] < strip['total_bytes']

        # 企微 full 每段必须落在单条 4KB 上限内
        if ch == 'wecom':
            assert all(p['bytes'] <= 4000 for p in full['parts'])


def test_preview_strip_hint_notes_short_sample_equals_full():
    from src.notifiers.preview import build_template_preview
    d = build_template_preview('wecom', 'strip', 'normal')
    assert any('与 A · 完整的效果相同' in h for h in d['hints'])


def test_preview_dingtalk_keeps_real_title_and_label_coloring():
    from src.notifiers.preview import build_template_preview
    d = build_template_preview('dingtalk', 'brief', 'normal')
    text = d['parts'][0]['text']
    # 真实 dingtalk.py 的染色逻辑：标题行与字段行 label 都带 <font color>
    assert '<font color="#1689ed">' in text
    assert '<font color="#c27800">发布页面</font>' in text
    assert '<font color="#c27800">文件名称</font>' in text
    assert d['title'].startswith('🔔 升级通知')


def test_preview_feishu_returns_post_blocks_and_long_sample_grows():
    from src.notifiers.preview import build_template_preview
    normal = build_template_preview('feishu', 'feishu_full', 'normal')
    assert normal['kind'] == 'post'
    assert normal['part_count'] == 1
    part = normal['parts'][0]
    assert part['title']
    assert len(part['paragraphs']) >= 7
    tags = [seg.get('tag') for para in part['paragraphs'] for seg in para]
    assert 'a' in tags and 'text' in tags
    assert normal['max_bytes'] == 30000

    long = build_template_preview('feishu', 'feishu_full', 'long')
    assert long['total_bytes'] > normal['total_bytes']


# ── API 层：鉴权与参数处理 ──────────────────────────────────────────────

@pytest.fixture
def client(tmp_path, monkeypatch):
    import src.models.database as db_mod

    monkeypatch.setattr(db_mod, 'DB_PATH', str(tmp_path / 'nsfocus_monitor.db'))
    if hasattr(db_mod._local, 'conn'):
        monkeypatch.setattr(db_mod._local, 'conn', None)
    db_mod.get_db()
    from src.models import init_all_tables
    init_all_tables()
    from src.models.database import execute
    execute("INSERT INTO users (id, username, password_hash) VALUES (1, 'u', 'x')")

    from src.web.routes import api_routes
    app = Flask(__name__)
    app.register_blueprint(api_routes.bp_settings)
    return app.test_client()


def _token():
    from src.web.auth import create_token
    return create_token(user_id=1, username='tester')


def test_template_preview_api_requires_auth(client):
    resp = client.get('/api/settings/template-preview?channel_type=dingtalk&template=full')
    assert resp.status_code in (401, 403)


def test_template_preview_api_returns_preview(client):
    resp = client.get(
        '/api/settings/template-preview?channel_type=dingtalk&template=strip&sample=long',
        headers={'Authorization': f'Bearer {_token()}'},
    )
    assert resp.status_code == 200, resp.data[:300]
    body = resp.get_json()
    assert body['code'] == 0
    data = body['data']
    assert data['template'] == 'strip'
    assert data['sample'] == 'long'
    assert data['part_count'] >= 1
    assert data['parts'][0]['text']
    assert data['hints']


def test_template_preview_api_rejects_unknown_channel(client):
    resp = client.get(
        '/api/settings/template-preview?channel_type=fax',
        headers={'Authorization': f'Bearer {_token()}'},
    )
    assert resp.status_code == 400
    assert resp.get_json()['code'] == 1


# ── 前端静态约束 ────────────────────────────────────────────────────────

def test_template_preview_ui_hooks():
    from tests.frontend_source import WEB

    pages = (WEB / 'static/js/pages.js').read_text(encoding='utf-8')
    core = (WEB / 'static/js/core.js').read_text(encoding='utf-8')
    css = (WEB / 'static/css/app.css').read_text(encoding='utf-8')

    for marker in (
        'data-on-click="openTplPreview"', 'function openTplPreview(',
        'function _loadTplPreview(', 'function tplPreviewPick(',
        'function tplPreviewToggleSample(', 'function tplPreviewApply(',
        'function closeTplPreview(', '/settings/template-preview?',
        'id="tplPvTabs"', 'id="tplPvStage"',
        "data-args='${_dataArgs('$el')}'",
    ):
        assert marker in pages, f'pages.js 缺少: {marker}'

    # 预览片段里不允许裸 fetch（统一走 api()）；切换页面时关闭预览弹窗
    seg = pages[pages.index('// ── 通知模板预览'):pages.index('function addChan(cid)')]
    assert 'fetch(' not in seg
    assert 'closeTplPreview()' in core

    for cls in ('.tpl-pv-card', '.tpl-pv-bubble', '.tpl-pv-tab.active', '.tpl-pv-hint'):
        assert cls in css, f'app.css 缺少: {cls}'


# ── 邮件渠道预览 + 附件 100MB 硬上限 ────────────────────────────────────

def test_email_preview_attached_vs_over_limit_vs_over_hard_cap():
    from src.notifiers.preview import build_template_preview

    d8 = build_template_preview('email', None, 'normal', attach_mb=8, attach_limit_mb=10)
    assert d8['kind'] == 'email'
    assert d8['template'] == 'email_full'
    assert d8['email']['attached'] is True
    assert d8['email']['status'] == 'attached'
    assert d8['email']['attach_limit_mb'] == 10
    assert '本邮件已附带升级包附件' in d8['html']
    assert 'MD5' in d8['html']
    assert d8['frame_url'].startswith('/api/settings/template-preview/email-frame?')
    assert any('Base64' in h for h in d8['hints'])

    d45 = build_template_preview('email', 'email_full', 'normal', attach_mb=45, attach_limit_mb=10)
    assert d45['email']['attached'] is False
    assert d45['email']['status'] == 'skipped_too_large'
    assert '本邮件已附带升级包附件' not in d45['html']
    assert 'update/downloads/id/12345' in d45['html']
    assert '超过附件上限 10MB' in d45['email']['status_label']

    d120 = build_template_preview('email', None, 'normal', attach_mb=120, attach_limit_mb=100)
    assert d120['email']['attached'] is False
    assert d120['email']['status'] == 'skipped_too_large'
    assert '100MB 硬上限' in d120['email']['status_label']
    assert '本邮件已附带升级包附件' not in d120['html']
    assert any('硬上限' in h for h in d120['hints'])


def test_email_preview_clamps_limit_and_long_sample_grows():
    from src.notifiers.preview import build_template_preview

    # 上限 500MB → 按 100MB 硬上限封顶；120MB 附件仍然禁止附加
    clamped = build_template_preview('email', None, 'normal', attach_mb=120, attach_limit_mb=500)
    assert clamped['email']['attach_limit_mb'] == 100
    assert clamped['email']['hard_limit_mb'] == 100
    assert clamped['email']['attached'] is False

    # 上限 100MB 时 45MB 可附带，并提示可能被邮箱拒收的风险
    at100 = build_template_preview('email', None, 'normal', attach_mb=45, attach_limit_mb=100)
    assert at100['email']['attached'] is True
    assert any('拒收' in h or '50' in h for h in at100['hints'])

    short = build_template_preview('email', None, 'normal', attach_mb=8, attach_limit_mb=10)
    long = build_template_preview('email', None, 'long', attach_mb=8, attach_limit_mb=10)
    assert long['total_bytes'] > short['total_bytes']
    assert 'Detailed Release Notes' in long['html']


def test_email_preview_api_clamps_and_frame_route_csp(client):
    auth = {'Authorization': f'Bearer {_token()}'}
    resp = client.get(
        '/api/settings/template-preview?channel_type=email&attach_mb=120&attach_limit_mb=500',
        headers=auth,
    )
    assert resp.status_code == 200, resp.data[:300]
    data = resp.get_json()['data']
    assert data['kind'] == 'email'
    assert data['email']['attach_limit_mb'] == 100
    assert data['email']['attached'] is False
    assert data['frame_url'].startswith('/api/settings/template-preview/email-frame?')

    frame = client.get(data['frame_url'], headers=auth)
    assert frame.status_code == 200
    assert 'text/html' in frame.content_type
    csp = frame.headers.get('Content-Security-Policy', '')
    assert "default-src 'none'" in csp
    assert "style-src 'unsafe-inline'" in csp
    html = frame.get_data(as_text=True)
    assert 'update/downloads/id/12345' in html
    assert 'MD5' in html
    assert '本邮件已附带升级包附件' not in html

    small = client.get(
        '/api/settings/template-preview/email-frame?attach_mb=8&attach_limit_mb=10',
        headers=auth,
    )
    assert small.status_code == 200
    assert '本邮件已附带升级包附件' in small.get_data(as_text=True)


def test_email_preview_frame_requires_auth(client):
    resp = client.get('/api/settings/template-preview/email-frame?attach_mb=8&attach_limit_mb=10')
    assert resp.status_code in (401, 403)


def test_settings_config_clamps_attachment_limit(client):
    """系统配置接口把 >100MB 的附件上限收敛到 100MB。"""
    auth = {'Authorization': f'Bearer {_token()}'}
    resp = client.put('/api/settings/config', json={'attachment_max_mb': '500'}, headers=auth)
    assert resp.status_code == 200
    from src.models.database import query
    row = query("SELECT value FROM system_settings WHERE key='attachment_max_mb'")[0]
    assert row['value'] == '100'


def test_email_preview_ui_hooks():
    from tests.frontend_source import WEB

    pages = (WEB / 'static/js/pages.js').read_text(encoding='utf-8')
    css = (WEB / 'static/css/app.css').read_text(encoding='utf-8')
    for marker in (
        'data-on-click="openEmailTplPreview"', 'function openEmailTplPreview(',
        'function tplPreviewPickAttach(', 'tpl-pv-email-frame',
        'sandbox="allow-popups allow-popups-to-escape-sandbox"',
        'data-on-click="tplPreviewPickAttach"', 'max="100"',
    ):
        assert marker in pages, f'pages.js 缺少: {marker}'
    for cls in ('.tpl-pv-email-frame', '.tpl-pv-status-on', '.tpl-pv-status-off'):
        assert cls in css, f'app.css 缺少: {cls}'
