"""订阅规则「通知对象」列：主备发件渠道合并 + 附件上限告警提示。"""
import shutil
import subprocess
import tempfile

import pytest

from tests.frontend_source import WEB


def _run_js(body: str):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js is required for runtime checks')
    data_js = (WEB / 'static/js/data.js').read_text(encoding='utf-8')
    pages_js = (WEB / 'static/js/pages.js').read_text(encoding='utf-8')
    prelude = """
const assert = require('node:assert/strict');
const document = {
  addEventListener(){}, getElementById(){return null},
  querySelectorAll(){return []}, querySelector(){return null},
};
const window = {};
const escHtml = value => String(value || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const _dataArgs = (...args) => escHtml(JSON.stringify(args));
const icon = name => '<svg class="ico" aria-hidden="true"><use href="#i-' + name + '"></use></svg>';
"""
    script = prelude + data_js + '\n' + pages_js + '\n' + body
    with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False, encoding='utf-8') as fh:
        fh.write(script)
        path = fh.name
    try:
        result = subprocess.run([node, path], capture_output=True, text=True, timeout=15)
    finally:
        import os
        os.unlink(path)
    assert result.returncode == 0, result.stderr


def test_same_recipients_primary_backup_merge_into_one_line():
    _run_js("""
const g1 = {channel_id:5, channel_type:'email', channel_name:'绿盟科技', type_label:'邮件',
  customer_id:1004, customer_name:'广期所', recipients:['anfu@gfex.com.cn','huangyf01@gfex.com.cn'],
  attachment_max_mb:40};
const g2 = Object.assign({}, g1, {channel_id:3, channel_name:'163邮箱'});
const html = _notifyGroupsHtml({notification_groups:[g1,g2]});
assert.equal((html.match(/rule-notify-line/g)||[]).length, 1);
assert.ok(html.includes('主备2'));
assert.ok(html.includes('40MB'));
assert.ok(html.includes('绿盟科技'));
assert.ok(html.includes('163邮箱'));
assert.ok(html.includes('等2人'));
assert.ok(!html.includes('附件限制过大'));
""")


def test_attachment_alert_chip_rendered_with_tooltip():
    _run_js("""
const g1 = {channel_id:5, channel_type:'email', channel_name:'绿盟科技', type_label:'邮件',
  customer_id:1004, customer_name:'广期所', recipients:['a@x.com'],
  attachment_max_mb:40,
  attachment_alert:{attachment_mb:40, count:2, smtp_code:552, last_at:'2026-11-24T21:22:32Z'}};
const html = _notifyGroupsHtml({notification_groups:[g1]});
assert.ok(html.includes('rule-notify-alert'));
assert.ok(html.includes('附件限制过大'));
assert.ok(html.includes('2 次'));
assert.ok(html.includes('2026-11-25 05:22'));
assert.ok(html.includes('建议下调'));
""")


def test_different_recipients_stay_separate():
    _run_js("""
const g1 = {channel_id:5, channel_type:'email', channel_name:'绿盟科技', type_label:'邮件',
  customer_id:1004, customer_name:'广期所', recipients:['a@x.com'], attachment_max_mb:40};
const g2 = Object.assign({}, g1, {channel_id:3, recipients:['b@x.com']});
const html = _notifyGroupsHtml({notification_groups:[g1,g2]});
assert.equal((html.match(/rule-notify-line/g)||[]).length, 2);
assert.ok(!html.includes('主备'));
assert.ok(_notifyGroupsHtml({}).includes('<span class="text-muted">—</span>'));
""")


def test_default_email_senders_all_channels_nsfocus_first():
    _run_js("""
window._chData = [
  {id:3, type:'email', name:'163邮箱', is_active:1, config:{smtp_user:'liloyo_x@163.com'}},
  {id:5, type:'email', name:'绿盟科技', is_active:1, config:{smtp_user:'xuzijun@nsfocus.com'}},
  {id:9, type:'email', name:'停用邮箱', is_active:0, config:{smtp_user:'old@nsfocus.net'}},
  {id:7, type:'wecom', name:'企微', is_active:1, config:{}},
];
assert.deepEqual(_defaultEmailSenderIds(), [5, 3]);
""")


def test_new_rule_prefills_all_email_senders():
    from tests.frontend_source import js_source
    source = js_source()
    assert 'function _defaultEmailSenderIds' in source
    assert 'window._selChans=_defaultEmailSenderIds();' in source
    assert '默认全部邮箱渠道，@nsfocus.com 优先' in source


def test_rules_table_uses_notify_groups_helper():
    from tests.frontend_source import js_source
    source = js_source()
    assert 'function _ruleNotifyMerged' in source
    assert 'function _notifyGroupsHtml' in source
    assert '<td class="rule-notify-cell" data-label="通知对象">${_notifyGroupsHtml(r)}</td>' in source
    css = (WEB / 'static/css/app.css').read_text(encoding='utf-8')
    assert '.rule-notify-line{' in css
    assert '.rule-notify-alert{' in css
