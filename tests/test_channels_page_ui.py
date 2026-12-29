"""通知渠道页面 UI 回归：状态改用与产品管理一致的开关，操作按钮减少大面积绿色。"""
from tests.frontend_source import WEB, js_source

CSS = (WEB / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')


def _channels_source() -> str:
    src = js_source()
    start = src.index('async function channels(){')
    end = src.index('function chTypeCh(){')
    return src[start:end]


def test_channel_status_uses_switch_like_products():
    fn = _channels_source()
    assert 'class="ch-switch" role="switch"' in fn
    assert 'aria-checked="${active}"' in fn
    assert 'data-on-click="toggleChannel"' in fn
    assert "badge badge-${c.is_active?'ok':'err'}" not in fn
    assert 'async function toggleChannel(id, active)' in fn
    assert "api('/channels/'+id,{method:'PUT',body:JSON.stringify({is_active:next?1:0})})" in fn
    assert "toast(next?'已启用渠道':'已停用渠道')" in fn
    # 开关样式与产品管理共用，视觉统一
    assert '.prod-switch,.ch-switch{' in CSS
    assert '.ch-switch[aria-checked="true"]' in CSS


def test_channel_actions_reduce_green():
    fn = _channels_source()
    assert 'btn btn-xs btn-success' not in fn
    assert 'data-on-click="testCh"' in fn and 'btn btn-xs btn-primary' in fn
    assert "icon('file')} 日志" in fn and '>📋 日志</button>' not in fn
    assert '.tbl-ch .ch-row-off' in CSS
