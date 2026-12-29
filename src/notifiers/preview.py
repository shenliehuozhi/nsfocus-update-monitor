"""订阅规则通知模板预览。

创建/编辑订阅规则时，机器人渠道需要选择通知模板（A/B/C/D）。本模块用一条
内置样例消息走各渠道与真实发送相同的渲染函数，返回前端可以直接展示的
预览数据 —— 确保「预览看到的」与「实际推送的」同源（钉钉的标题/字段染色、
企微的分片、飞书的 post 富文本段落都按真实路径生成）。
"""

import json
from urllib.parse import urlencode

from src.notifiers.base import (
    DEFAULT_TEMPLATE_BY_CHANNEL,
    NotificationMessage,
    TEMPLATE_NAMES,
    _format_markdown_body,
    format_template_bodies,
)
from src.notifiers.dingtalk import DingtalkNotifier
from src.notifiers.email import (
    ATTACHMENT_HARD_LIMIT_MB,
    ATTACHMENT_HARD_LIMIT_SIZE,
    EmailNotifier,
    build_email_html,
    build_email_subject,
    clamp_attachment_limit_mb,
)
from src.notifiers.feishu import FeishuNotifier
from src.notifiers.wecom import WecomNotifier


CHANNEL_LABELS = {
    'dingtalk': '钉钉机器人',
    'wecom': '企业微信机器人',
    'feishu': '飞书机器人',
    'email': '邮件（SMTP）',
}

# 与前端 CHAN_TPL_OPTIONS 对齐：飞书当前固定走 post 全量模板，只保留 D。
# 邮件渠道使用内置 HTML 模板，不提供 A/B/C/D 选择。
CHANNEL_TEMPLATES = {
    'dingtalk': ('full', 'strip', 'brief'),
    'wecom': ('full', 'strip', 'brief'),
    'feishu': ('feishu_full',),
    'email': ('email_full',),
}

SAMPLE_LABELS = {
    'normal': '标准样例',
    'long': '超长描述样例（演示分片 / 裁剪）',
}

TEMPLATE_DESCRIPTIONS = {
    'full': '标题 + 元信息 + 完整描述；正文超过 4KB 时自动拆分为多条发送。',
    'strip': '优先保留完整描述；超过 4KB 时裁剪连续纯英文段落，仍超则只保留注意事项关键行，兜底仅标题+原文链接。',
    'brief': '只保留标题、元信息与「详情见」原文链接，不推送描述正文。',
    'feishu_full': '飞书专属富文本卡片，单条上限约 30KB，超长时按段落拆分。',
    'email_full': '与真实发送同源的 HTML 邮件正文；按包大小与附件上限自动切换「附带附件 / 仅下载链接」形态，超过 100MB 硬上限禁止附加。',
}

_IM_MAX_BYTES = 4000
_FEISHU_MAX_BYTES = 30000

_NORMAL_DESC = """本次更新修复若干已知问题，并优化策略匹配与特征加载性能。

更新内容：
1. 修复 SSL 解密场景下部分会话异常断开的问题。
2. 优化 IPv6 双栈环境下的路由匹配效率。
3. 更新内置应用特征库至 2026-12-26 版本。

Upgrade Notes:
1. Back up the current configuration before upgrading.
2. The device will restart automatically after the upgrade.
3. Do not power off the device during the upgrade process.

注意事项：升级完成后请检查策略与特征库版本，确认业务恢复正常后再继续割接。"""

_LONG_EXTRA_ZH = """
更新明细（补充）：
4. 修复高并发场景下会话表项回收不及时导致的转发抖动。
5. 修复部分 IPv4 分片报文重组失败的问题。
6. 优化安全策略命中统计，策略数量超过 5000 条时匹配耗时下降约 15%。
7. 修复 NAT64 场景下地址池复用偶发冲突的问题。
8. 优化应用识别引擎内存占用，长连接场景下内存峰值下降约 10%。
9. 修复 Web 管理界面在 Safari 浏览器下证书列表显示异常的问题。
10. 修复日志外发队列在链路拥塞时偶发堆积的问题。
11. 新增对部分工控协议的应用识别与访问控制支持。
12. 修复双机热备切换后部分会话未同步的问题。
13. 修复部分场景下 DNS 透明代理缓存未及时刷新的问题。
14. 优化 IPSec 隧道在弱网环境下的重连速度。
15. 修复病毒库升级失败后未自动回滚旧版本的问题。
16. 优化多核转发模式下的会话负载均衡策略。
17. 修复配置回滚后部分对象引用未及时释放的问题。
18. 修复日志导出文件在超大记录数下被截断的问题。
19. 优化界面首页资源占用统计的刷新频率。
20. 修复部分自定义应用特征在重启后丢失的问题。
"""

_LONG_EXTRA_EN = """
Detailed Release Notes (English):
This release includes multiple bug fixes and performance improvements based on customer feedback and internal quality validation. All customers are recommended to upgrade to this version during a maintenance window.
1. Fixed an issue where some sessions were disconnected unexpectedly in SSL decryption scenarios.
2. Improved route table lookup efficiency in IPv6 dual-stack deployments.
3. Updated the built-in application signature database to the latest release.
4. Fixed occasional forwarding jitter caused by delayed session table reclamation under high concurrency.
5. Fixed an issue where some IPv4 fragmented packets failed to be reassembled.
6. Optimized security policy hit statistics; policy matching time is reduced by about 15 percent when more than 5000 policies are configured.
7. Fixed occasional address pool reuse conflicts in NAT64 scenarios.
8. Optimized memory usage of the application identification engine; peak memory usage is reduced by about 10 percent for long-lived connections.
9. Fixed an issue where the certificate list was displayed abnormally in the Safari browser on the web management interface.
10. Fixed occasional log forwarding queue buildup when the external log link is congested.
11. Added application identification and access control support for additional industrial protocols.
12. Fixed an issue where some sessions were not synchronized after an HA failover.
13. Fixed an issue where the DNS transparent proxy cache was not refreshed in time in some scenarios.
14. Optimized IPSec tunnel reconnection speed in weak network environments.
15. Fixed an issue where the old virus database version was not rolled back automatically after a failed upgrade.
16. Optimized session load balancing in multi-core forwarding mode.
17. Fixed an issue where some object references were not released in time after a configuration rollback.
18. Fixed truncation of exported log files when the record count is very large.
19. Optimized refresh frequency of resource usage statistics on the dashboard page.
20. Fixed an issue where some custom application signatures were lost after a restart.
21. Improved stability of the management plane when the device is under heavy CPU load.
22. Fixed an issue where SNMP trap packets could be delayed under high traffic.
23. Optimized memory reclamation for idle sessions to avoid gradual usage growth.
24. Fixed an issue where the IPv6 neighbor table could retain stale entries for a long time.
25. Improved the accuracy of application identification for encrypted traffic.
26. Fixed an issue where the system time could drift slightly after a long period of operation.
27. Optimized the upgrade package verification process to reduce upgrade duration.
28. Fixed an issue where some statistics counters wrapped around after long-term operation.
29. Improved compatibility with third-party syslog servers.
30. Fixed an issue where the configuration backup file could be incomplete when the disk was full.
"""

_LONG_DESC = _NORMAL_DESC + _LONG_EXTRA_ZH + _LONG_EXTRA_EN


def _sample_base() -> str:
    from src.core.site_url import get_base_url
    return get_base_url()


def build_sample_message(sample: str = 'normal') -> NotificationMessage:
    """构造用于预览的样例升级包消息（不依赖数据库）。"""
    desc = _LONG_DESC if (sample or '').strip() == 'long' else _NORMAL_DESC
    return NotificationMessage(
        title='NGFW V6.0R02F03 升级通知',
        product_name='下一代防火墙 (NGFW)',
        version_branch='V6.0R02',
        package_type='sys',
        file_name='NGFW_V6.0R02F03_update.bin',
        package_version='V6.0R02F03',
        md5_hash='9f2c1a7e4b8d6035c1e2a9f0d7b34c68',
        file_size=62_914_560,
        description_summary='',
        description_full=desc,
        min_sys_version='V6.0R01',
        restart_required=True,
        urgency='normal',
        download_url=f'{_sample_base()}/update/downloads/id/12345',
        source_url=f'{_sample_base()}/update/listDetail/a/5.6/m/2',
        published_at='2026-12-27T02:30:00',
        chain=['网络安全', '防火墙', 'NGFW', 'V6.0R02'],
        chain_url=f'{_sample_base()}/update/listDetail/a/5.6/m/2',
    )


def _pack_markdown_parts(bodies: list[str], src_bodies: list[str]) -> list[dict]:
    parts = []
    total = len(bodies)
    for i, text in enumerate(bodies):
        raw = src_bodies[i] if i < len(src_bodies) else text
        parts.append({
            'index': i + 1,
            'total': total,
            'bytes': len(raw.encode('utf-8')),
            'text': text,
        })
    return parts


def _render_dingtalk(template: str, msg: NotificationMessage) -> dict:
    # 与 DingtalkNotifier.send 相同的渲染路径：<br/> 换行 + 标题和字段名染色
    raw_bodies = format_template_bodies(template, msg, for_rollback=False,
                                        line_break='<br/>')
    colored = [
        DingtalkNotifier._wrap_labels_with_color(
            DingtalkNotifier._wrap_title_with_color(b, msg))
        for b in raw_bodies
    ]
    # 预览前端用普通换行渲染，<br/> 还原为 \n；字节数仍按真实发送内容统计
    display = [b.replace('<br/>', '\n') for b in colored]
    title = f'🔔 升级通知 {msg.product_name} {msg.package_version}'
    return {
        'kind': 'markdown',
        'title': title,
        'parts': _pack_markdown_parts(display, colored),
        'max_bytes': _IM_MAX_BYTES,
    }


def _render_wecom(template: str, msg: NotificationMessage) -> dict:
    # 与 WecomNotifier.send 相同的渲染路径（full 走私有分片，B/C 走 base）
    if template == 'full':
        content = _format_markdown_body(msg, for_rollback=False)
        if len(content.encode('utf-8')) <= _IM_MAX_BYTES:
            bodies = [content]
        else:
            bodies = WecomNotifier()._split_bodies(content, _IM_MAX_BYTES)
    else:
        bodies = format_template_bodies(template, msg, line_break='\n')
    return {
        'kind': 'markdown',
        'title': f'🔔 升级通知 {msg.product_name} {msg.package_version}',
        'parts': _pack_markdown_parts(bodies, bodies),
        'max_bytes': _IM_MAX_BYTES,
    }


def _render_feishu(template: str, msg: NotificationMessage) -> dict:
    # 飞书走 post 富文本（与 FeishuNotifier._build_post 一致），模板 D 为全量
    payloads = FeishuNotifier()._build_post(msg)
    parts = []
    total = len(payloads)
    for i, payload in enumerate(payloads):
        title = payload.get('title', '') or ''
        paragraphs = payload.get('content', []) or []
        size = len(json.dumps(payload, ensure_ascii=False).encode('utf-8'))
        parts.append({
            'index': i + 1,
            'total': total,
            'bytes': size,
            'title': title,
            'paragraphs': paragraphs,
        })
    return {
        'kind': 'post',
        'title': payloads[0].get('title', '') if payloads else '',
        'parts': parts,
        'max_bytes': _FEISHU_MAX_BYTES,
    }


def _build_hints(channel_type: str, template: str,
                 parts: list[dict], baseline_parts: list[dict] | None) -> list[str]:
    total_bytes = sum(p['bytes'] for p in parts)
    part_count = len(parts)
    hints: list[str] = []
    if channel_type == 'feishu':
        if part_count > 1:
            hints.append(f'富文本卡片拆分为 {part_count} 条发送（单条上限约 30KB）。')
        else:
            hints.append(f'富文本卡片单条发送，体积 {total_bytes} 字节（上限约 30KB）。')
        return hints

    if template == 'full':
        if part_count > 1:
            hints.append(f'正文 {total_bytes} 字节，超过单条 {_IM_MAX_BYTES} 字节上限，自动拆分为 {part_count} 条发送（带 (i/N) 标记）。')
        else:
            hints.append(f'正文 {total_bytes} 字节，未超过单条 {_IM_MAX_BYTES} 字节上限，单条发送。')
    elif template == 'strip':
        if baseline_parts and len(baseline_parts) <= 1:
            hints.append(f'当前样例未超过 {_IM_MAX_BYTES} 字节，B 与 A · 完整的效果相同（正文 {total_bytes} 字节）。')
            hints.append('勾选「超长描述样例」可查看纯英文段落被自动裁剪的效果。')
        else:
            hints.append(f'已裁剪连续纯英文段落，正文由 {sum(p["bytes"] for p in (baseline_parts or []))} 字节缩减至 {total_bytes} 字节。')
            if part_count > 1:
                hints.append('裁剪后仍超限，继续按「注意事项关键行 → 标题+链接」兜底。')
            else:
                hints.append('裁剪后单条发送。')
    elif template == 'brief':
        hints.append(f'正文 {total_bytes} 字节，只保留标题、元信息和「详情见」原文链接，描述正文不推送。')
    return hints


def _render_email(sample_key: str, attach_mb=None, attach_limit_mb=None) -> dict:
    """邮件渠道预览：真实 HTML 正文 + 附件大小情形（附带 / 超上限 / 超 100MB 硬上限）。"""
    try:
        size_mb = float(attach_mb) if attach_mb is not None and str(attach_mb).strip() != '' else 8.0
    except (TypeError, ValueError):
        size_mb = 8.0
    if size_mb <= 0:
        size_mb = 8.0
    size_mb = min(size_mb, 10240.0)
    size_mb = int(size_mb) if float(size_mb).is_integer() else round(size_mb, 2)

    limit_mb = clamp_attachment_limit_mb(attach_limit_mb)
    if limit_mb <= 0:
        limit_mb = 10
    limit_mb = min(limit_mb, ATTACHMENT_HARD_LIMIT_MB)
    limit_bytes = limit_mb * 1048576
    size_bytes = int(round(size_mb * 1048576))

    msg = build_sample_message(sample_key)
    msg.file_size = size_bytes

    over_hard = size_bytes > ATTACHMENT_HARD_LIMIT_SIZE
    over_limit = (not over_hard) and size_bytes > limit_bytes
    if not msg.download_url:
        status, attached, reason = 'skipped_no_url', False, 'no_url'
    elif size_bytes <= 0:
        status, attached, reason = 'skipped_empty', False, 'empty'
    elif over_hard or over_limit:
        status, attached = 'skipped_too_large', False
        reason = 'over_hard_limit' if over_hard else 'over_limit'
    else:
        status, attached, reason = 'attached', True, 'attached'

    if attached:
        status_label = f'已附带附件（{msg.size_display}）'
    elif over_hard:
        status_label = f'未附附件：{msg.size_display} 超过 {ATTACHMENT_HARD_LIMIT_MB}MB 硬上限，禁止附加'
    elif over_limit:
        status_label = f'未附附件：{msg.size_display} 超过附件上限 {limit_mb}MB，仅提供下载链接'
    elif reason == 'no_url':
        status_label = '未附附件：没有下载链接'
    elif reason == 'empty':
        status_label = '未附附件：文件大小为 0'
    else:
        status_label = '未附附件'

    try:
        sender_contact = EmailNotifier._load_sender_contact()
    except Exception:
        sender_contact = None
    html = build_email_html(msg, attached, sender_contact=sender_contact)
    subject = build_email_subject(msg)
    html_bytes = len(html.encode('utf-8'))
    # Base64 编码后体积约 4/3；再加 MIME 头/边界开销
    base64_bytes = ((size_bytes + 2) // 3) * 4
    mime_bytes = html_bytes + base64_bytes + 2048
    mime_mb = round(mime_bytes / 1048576, 2)

    qs = urlencode({
        'sample': sample_key,
        'attach_mb': size_mb,
        'attach_limit_mb': limit_mb,
    })
    frame_url = '/api/settings/template-preview/email-frame?' + qs

    hints: list[str] = []
    if attached:
        hints.append(f'文件大小 {msg.size_display} ≤ 当前上限 {limit_mb}MB（硬上限 {ATTACHMENT_HARD_LIMIT_MB}MB），实际发送会下载并附带附件。')
        hints.append(f'附件经 Base64 编码后约增大 33%，预计整封邮件体积约 {mime_mb} MB；体积越大，下载与 SMTP 发送耗时越长。')
        if mime_mb > 50:
            hints.append('多数邮箱服务商单封邮件上限约 25–50 MB；对端若以体积超限拒收，系统会自动去掉附件改为仅链接重发，并记录「附件限制过大」告警。')
        if limit_mb > 50:
            hints.append('当前附件上限超过 50MB，虽未触碰 100MB 硬上限，但仍可能被收件方拒收；建议按客户邮箱能力设置。')
    elif over_hard:
        hints.append(f'文件大小 {msg.size_display} 超过 {ATTACHMENT_HARD_LIMIT_MB}MB 硬上限：即使上限配置更高也禁止附加附件，避免大文件下载耗时与内存/邮件体积膨胀。')
        hints.append('邮件正文仍保留官网下载地址与 MD5 校验段，收件人可自行下载。')
    elif over_limit:
        hints.append(f'文件大小 {msg.size_display} 超过当前附件上限 {limit_mb}MB，实际发送不会下载附件，正文仅保留官网下载地址与 MD5 校验段。')
        hints.append(f'如需附带该文件，可上调客户档案或规则中的附件上限（最高 {ATTACHMENT_HARD_LIMIT_MB}MB）。')
    if limit_mb >= ATTACHMENT_HARD_LIMIT_MB:
        hints.append(f'当前上限已按 {ATTACHMENT_HARD_LIMIT_MB}MB 硬上限封顶：任何超过 {ATTACHMENT_HARD_LIMIT_MB}MB 的包都不会被附加。')
    if sender_contact is None:
        hints.append('未配置运维联系人署名，预览未显示发件人署名条；实际发送时若已配置则会显示。')

    return {
        'channel_type': 'email',
        'channel_label': CHANNEL_LABELS['email'],
        'template': 'email_full',
        'template_name': '邮件 HTML 模板',
        'template_desc': TEMPLATE_DESCRIPTIONS['email_full'],
        'allowed_templates': ['email_full'],
        'sample': sample_key,
        'sample_label': '标准样例' if sample_key == 'normal' else '超长描述样例（演示长正文排版）',
        'kind': 'email',
        'title': subject,
        'parts': [{'index': 1, 'total': 1, 'bytes': html_bytes}],
        'part_count': 1,
        'total_bytes': html_bytes,
        'max_bytes': ATTACHMENT_HARD_LIMIT_SIZE,
        'hints': hints,
        'frame_url': frame_url,
        'html': html,
        'email': {
            'subject': subject,
            'from_name': '绿盟升级通知',
            'file_name': msg.file_name,
            'file_size_display': msg.size_display,
            'attach_size_mb': size_mb,
            'attach_limit_mb': limit_mb,
            'hard_limit_mb': ATTACHMENT_HARD_LIMIT_MB,
            'attached': attached,
            'status': status,
            'status_label': status_label,
            'mime_estimate_mb': mime_mb,
        },
    }


def build_template_preview(channel_type: str, template: str | None = None,
                           sample: str = 'normal',
                           attach_mb=None, attach_limit_mb=None) -> dict:
    """返回指定渠道 + 模板的样例预览数据。

    Args:
        channel_type: dingtalk / wecom / feishu / email。
        template: full / strip / brief / feishu_full / email_full；为空或与渠道不匹配时用渠道默认模板。
        sample: normal / long。
        attach_mb: 仅邮件渠道生效，预览附件大小（MB）。
        attach_limit_mb: 仅邮件渠道生效，当前生效附件上限（MB，上限 100）。

    Raises:
        ValueError: channel_type 不在支持列表。
    """
    ch = (channel_type or '').strip().lower()
    if ch not in CHANNEL_TEMPLATES:
        raise ValueError(f'不支持预览的渠道类型: {channel_type!r}')

    allowed = CHANNEL_TEMPLATES[ch]
    tpl = (template or '').strip()
    if tpl not in allowed:
        tpl = DEFAULT_TEMPLATE_BY_CHANNEL.get(ch, allowed[0])
        if tpl not in allowed:
            tpl = allowed[0]

    sample_key = 'long' if (sample or '').strip().lower() == 'long' else 'normal'
    if ch == 'email':
        return _render_email(sample_key, attach_mb, attach_limit_mb)
    msg = build_sample_message(sample_key)

    if ch == 'dingtalk':
        rendered = _render_dingtalk(tpl, msg)
        baseline = _render_dingtalk('full', msg) if tpl == 'strip' else None
    elif ch == 'wecom':
        rendered = _render_wecom(tpl, msg)
        baseline = _render_wecom('full', msg) if tpl == 'strip' else None
    else:
        rendered = _render_feishu(tpl, msg)
        baseline = None

    parts = rendered['parts']
    total_bytes = sum(p['bytes'] for p in parts)
    baseline_parts = baseline['parts'] if baseline else None
    hints = _build_hints(ch, tpl, parts, baseline_parts)

    return {
        'channel_type': ch,
        'channel_label': CHANNEL_LABELS.get(ch, ch),
        'template': tpl,
        'template_name': TEMPLATE_NAMES.get(tpl, tpl),
        'template_desc': TEMPLATE_DESCRIPTIONS.get(tpl, ''),
        'allowed_templates': list(allowed),
        'sample': sample_key,
        'sample_label': SAMPLE_LABELS.get(sample_key, sample_key),
        'kind': rendered['kind'],
        'title': rendered.get('title', ''),
        'parts': parts,
        'part_count': len(parts),
        'total_bytes': total_bytes,
        'max_bytes': rendered['max_bytes'],
        'hints': hints,
    }
