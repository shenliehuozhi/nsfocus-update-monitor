"""System event handler — record events and send notifications.

Called by:
- router.py: emit_push_summary() once per cycle (aggregated push report)
- scheduler.py: emit_collection_summary() on collection complete
- scheduler.py: emit_session_error() on session heartbeat failure
- log_scanner.py: emit_log_error() on log anomaly
- scheduler.py: emit_channel_error() on daily email-channel credential check failure
- collectors/nsfocus.py: emit_network_error() on network error

Deprecated:
- emit_push() 单条推送成功/失败通知 — 2026-07-22 移除前端选项,后端函数保留为
  no-op 占位,避免外部 import 报错。如果未来需要单条通知,可以从 router.py
  _send_immediate 成功后调 emit_push(...) 重新启用。
"""

import json
import time
from datetime import datetime, timedelta, timezone

import requests

from src.core.logger import get_logger
from src.models.event_log import (
    log_event, get_config, get_notify_channel, is_event_enabled
)
from src.notifiers.base import (
    DeliveryResult, _utc_to_cst_display, resolve_chain_pkg, resolve_chain_ver,
)

logger = get_logger('event_handler')

_MODE_LABELS = {'quick': 'Quick Scan', 'full': 'Full Scan', 'delta': 'Delta Scan'}

_PKG_TYPE_CN = {
    'sys': '系统', 'rule': '规则', 'nti': '威胁情报', 'av': '病毒库',
    'apprule': '应用规则', 'url': 'URL库', 'wcs': '恶意站点', 'judge': '研判',
    'geo': '地理库', 'interface': '接口', 'special': '特殊', 'other': '其他',
    'merge': '合并', 'client': '客户端', 'av_stream': '流式病毒库',
}

# 汇总里每个 (rule, channel, chain) 组最多列多少条成功/失败;
# 全表解析一个 cycle 可能出上百个包, 明细全列会把 markdown 撑到几十 KB。
SUMMARY_MAX_ITEMS_PER_GROUP = 12
SUMMARY_MAX_FAILED_PER_GROUP = 20

_IM_CHANNEL_TYPES = ('wecom', 'dingtalk', 'feishu')


def _get_notifier(channel: dict):
    """获取渠道对应的notifier实例"""
    from src.notifiers.router import NOTIFIERS
    return NOTIFIERS.get(channel.get('type'))


def _recent_event_exists(event_type: str, minutes: int) -> bool:
    """最近 N 分钟内是否已发过同类型事件(防重)。

    created_at 有两代格式:SQLite 默认的 'YYYY-MM-DD HH:MM:SS' 和 2026-09-02
    起的 Python ISO 'YYYY-MM-DDTHH:MM:SS.ffffff'。直接字符串比较会错
    ('T' > ' ',ISO 行恒大于同时间戳的空格行),此前 `created_at>=datetime('now','-5 minutes')`
    因此退化成"当天已发过就跳过",采集汇总一天只剩一条。用 SQLite 的
    datetime() 把两种格式都归一化后再比较。
    """
    from src.models.database import query
    rows = query(
        "SELECT id FROM system_event_log WHERE event_type = ? "
        "AND datetime(created_at) >= datetime('now', ?) LIMIT 1",
        (event_type, f'-{int(minutes)} minutes'),
    )
    return bool(rows)


def _deliver_event(channel: dict, title: str, text: str, *, tag: str):
    """系统事件通知统一出口:IM 渠道节流 + 失败重试一次。

    邮件渠道不能作为系统事件渠道 —— 渠道级 to_list 在启动迁移里已被剥掉,
    发出去只会是收件人为空的"新版本"邮件。显式拒绝并给出可执行提示。

    Returns DeliveryResult | None (None = 渠道不可用,未发送)。
    """
    if channel.get('type') == 'email':
        logger.error(f'{tag}: 系统事件渠道不能是邮件渠道(渠道级收件人已废弃),'
                     f'请在「系统设置 → 系统事件」改选企微/钉钉/飞书渠道')
        return None
    notifier = _get_notifier(channel)
    if not notifier:
        logger.error(f'{tag}: 未找到渠道 {channel.get("type")} 的 notifier')
        return None

    from src.notifiers.base import NotificationMessage
    msg = NotificationMessage(title=title, description_full=text)

    result = None
    for attempt in (1, 2):
        if channel.get('type') in _IM_CHANNEL_TYPES:
            # 系统通知和产品推送共用同一个 bot 的每分钟限额,必须一起排队
            from src.notifiers.router import _throttle_im
            _throttle_im(channel['type'])
        try:
            result = notifier.send(msg, channel.get('config', {}))
        except Exception as e:
            result = DeliveryResult(False, channel.get('type', ''), '',
                                    f'{type(e).__name__}: {e}')
        if result.success:
            return result
        logger.warning(f'{tag}: 第 {attempt} 次发送失败: {result.error_message}')
        if attempt == 1:
            time.sleep(3)
    logger.error(f'{tag}: 发送失败 {result.error_message}')
    return result


def _build_push_message(snap: dict, rule: dict, success: bool,
                        error: str = None, is_rollback: bool = False) -> str:
    """构建推送通知消息内容"""
    lines = []
    if is_rollback:
        lines.append("【包回退通知】" if success else "【回退推送失败】")
    elif success:
        lines.append("【产品更新推送】")
    else:
        lines.append("【推送失败】")

    lines.append(f"客户：{rule.get('customer_name', rule.get('name', '未知'))}")
    lines.append(f"规则：{rule.get('name', '未知')}")

    if success:
        # 产品概述
        product_name = snap.get('product_name', '')
        # 2026-08-08: 从 chain 派生 chain 元数据(URL 去重后 snap 行被互相覆盖)
        package_type = resolve_chain_pkg(snap)
        version_branch = resolve_chain_ver(snap)
        file_name = snap.get('file_name', '')

        if product_name:
            lines.append(f"产品：{product_name}")
        if version_branch:
            lines.append(f"版本：{version_branch}")
        if package_type:
            lines.append(f"类型：{package_type}")
        if file_name:
            lines.append(f"包名：{file_name}")
    else:
        lines.append(f"失败原因：{error or '未知错误'}")

    return '\n'.join(lines)


def emit_push(snap: dict, rule: dict, success: bool, error: str = None,
              is_rollback: bool = False):
    """[DEPRECATED 2026-07-22] 单条推送成功/失败通知 — 前端已合并到 push_summary。

    调用方无(router.py 不再触发),保留函数体以防外部 import 调用,但不执行任何操作。
    推送结果请用 emit_push_summary() (router.py cycle 末调一次)。
    """
    logger.debug(f'emit_push() called but deprecated: snap={snap.get("file_name")} success={success}')
    return

    # 检查是否启用
    if not is_event_enabled(event_type):
        return

    config = get_config()
    channel = get_notify_channel()
    if not channel:
        logger.warning(f'Event {event_type}: no notification channel configured')
        return

    # 记录到日志表
    log_event(
        event_type=event_type,
        severity='INFO' if success else 'WARNING',
        product_name=snap.get('product_name'),
        source_url=snap.get('source_url'),
        rule_id=rule.get('id'),
        channel_id=channel.get('id') if channel else None,
        channel_type=channel.get('type') if channel else None,
        customer_id=rule.get('customer_id'),
        is_rollback=is_rollback,
        message={
            'success': success,
            'error': error,
            'is_rollback': is_rollback,
            'file_name': snap.get('file_name'),
            'product_name': snap.get('product_name'),
            # 2026-08-08: chain 元数据从 chain 派生,不读 snap 行(URL 去重
            # 后 snap 行被互相覆盖,数据脏)
            'version_branch': resolve_chain_ver(snap),
            'package_type': resolve_chain_pkg(snap),
        }
    )

    # 发送通知
    message_text = _build_push_message(snap, rule, success, error, is_rollback)
    notifier = _get_notifier(channel)
    if notifier:
        from src.notifiers.base import NotificationMessage
        msg = NotificationMessage(
            title='绿盟监控 - 推送通知',
            product_name=snap.get('product_name', ''),
            version_branch=resolve_chain_ver(snap),
            package_type=resolve_chain_pkg(snap),
            file_name=snap.get('file_name', ''),
            package_version=snap.get('package_version', ''),
            md5_hash=snap.get('md5_hash', ''),
            description_full=message_text,
            is_rollback=is_rollback,
        )
        try:
            result = notifier.send(msg, channel.get('config', {}))
            logger.info(f'Event notification sent: {event_type}, result={result.success}')
        except Exception as e:
            logger.error(f'Failed to send event notification: {e}')


def _merge_push_summary_groups(summaries: list) -> list:
    """Collapse groups sharing rule/customer/channel into one header line.

    累加器按 (rule, channel, chain) 分组以保留事件日志里的 chain 维度，但消息
    只展示 规则/客户/渠道 —— 同一客户同一渠道每个 chain 各占一行头会造成
    重复（2026-11-24 用户反馈）。合并后计数相加、明细按出现顺序拼接，
    时间取最早一条。
    """
    merged = {}
    order = []
    for s in summaries:
        key = (s.get('rule_name', ''), s.get('customer_name', ''),
               s.get('channel_type', ''), s.get('channel_name', ''))
        if key not in merged:
            m = dict(s)
            m['items'] = list(s.get('items', []))
            merged[key] = m
            order.append(key)
            continue
        m = merged[key]
        for field in ('total', 'success', 'failed', 'fallback'):
            m[field] = m.get(field, 0) + s.get(field, 0)
        m['items'].extend(s.get('items', []))
        prev = m.get('pushed_at') or ''
        cur = s.get('pushed_at') or ''
        if cur and (not prev or cur < prev):
            m['pushed_at'] = cur
    return [merged[k] for k in order]


def _build_push_summary_message(summaries: list) -> str:
    """Build a consolidated push summary message from all channel summaries.

    每组压成一行头（规则/客户/渠道/计数），明细每行一个包、带上该包的推送
    时间；每组成功/失败条目各有上限，超出的折叠成一行提示。消息整体仍可能
    超过渠道上限，由各 notifier 负责分片。

    计数口径: total 是「渠道交付次数」（同一包发 N 个渠道 = N 条），不是包数。
    邮件故障转移里被备用渠道补发的失败尝试单独记 fallback,不计入失败。
    """
    summaries = _merge_push_summary_groups(summaries)

    total_all = sum(s['total'] for s in summaries)
    success_all = sum(s['success'] for s in summaries)
    failed_all = sum(s['failed'] for s in summaries)
    fallback_all = sum(s.get('fallback', 0) for s in summaries)

    header = f"【推送汇总】共 {total_all} 条交付 | 成功 {success_all} | 失败 {failed_all}"
    if fallback_all:
        header += f" | 已补发 {fallback_all}"
    lines = [header]

    for s in summaries:
        rule_name = s.get('rule_name', '')
        customer_name = s.get('customer_name', '')
        channel_type = s.get('channel_type', '')
        channel_name = s.get('channel_name', '')

        success = s.get('success', 0)
        failed = s.get('failed', 0)
        fallback = s.get('fallback', 0)

        channel_label = {
            'wecom': '企微', 'dingtalk': '钉钉', 'feishu': '飞书',
            'email': '邮件', 'apprise': 'Apprise'
        }.get(channel_type, channel_type)
        channel_display = f"{channel_label} {channel_name}" if channel_name else channel_label

        counts = f"{success}✓"
        if failed:
            counts += f" {failed}✗"
        if fallback:
            counts += f" {fallback}↻"
        lines.append(f"─ {rule_name} / {customer_name} / {channel_display} · {counts}")

        shown_success = 0
        shown_failed = 0
        folded_success = 0
        folded_failed = 0
        for item in s.get('items', []):
            if item.get('success'):
                if shown_success >= SUMMARY_MAX_ITEMS_PER_GROUP:
                    folded_success += 1
                    continue
                shown_success += 1
            elif not item.get('failover'):
                if shown_failed >= SUMMARY_MAX_FAILED_PER_GROUP:
                    folded_failed += 1
                    continue
                shown_failed += 1
            fn = item.get('file_name', '')
            item_ts = _utc_to_cst_display(item.get('pushed_at', '')) or ''
            ts_prefix = f"{item_ts} " if item_ts else ''
            err = item.get('error', '')
            note = ' | ' + err if err else ''
            if item.get('failover'):
                note += '（已由备用渠道补发）'
            # 每个包一行: 推送时间 + 文件名; 失败行用 ✗ 与错误信息区分
            if item.get('success'):
                lines.append(f"  {ts_prefix}{fn}{note}")
            else:
                lines.append(f"  {ts_prefix}✗ {fn}{note}")
        if folded_success:
            lines.append(f"  … 另有 {folded_success} 个成功（详见推送历史）")
        if folded_failed:
            lines.append(f"  … 另有 {folded_failed} 个失败（详见推送历史）")

    return '\n'.join(lines)


def emit_push_summary(summaries: list):
    """Send an aggregated push summary to the system event notification channel.
    Called once per collection cycle via _emit_push_summary in router.py.

    2026-07-22: 0 推送也发(路径验证 + 用户反馈)。
    summaries=[] 时发一条"本次无推送"短消息,有 summaries 时跟以前一样。
    """
    event_type = 'push_summary'
    if not is_event_enabled(event_type):
        return

    # 0 推送:发一条简短通知(让用户知道路径在跑)
    if not summaries:
        message_text = '【推送汇总】本次无推送(0 个 NEW 包)'
        total_all = success_all = failed_all = fallback_all = 0
    else:
        message_text = _build_push_summary_message(summaries)
        total_all = sum(s['total'] for s in summaries)
        success_all = sum(s['success'] for s in summaries)
        failed_all = sum(s['failed'] for s in summaries)
        fallback_all = sum(s.get('fallback', 0) for s in summaries)

    # 落库:事件中心此前完全没有 push_summary 记录,汇总发失败时只留在 app.log
    try:
        title = f'推送汇总: {total_all} 条交付 / 成功 {success_all} / 失败 {failed_all}'
        if fallback_all:
            title += f' / 已补发 {fallback_all}'
        log_event(
            event_type=event_type,
            severity='WARNING' if failed_all else 'INFO',
            message={
                'title': title,
                'total': total_all,
                'success': success_all,
                'failed': failed_all,
                'fallback': fallback_all,
                'groups': [
                    {
                        'rule_name': s.get('rule_name', ''),
                        'customer_name': s.get('customer_name', ''),
                        'channel_name': s.get('channel_name', ''),
                        'channel_type': s.get('channel_type', ''),
                        'total': s.get('total', 0),
                        'success': s.get('success', 0),
                        'failed': s.get('failed', 0),
                        'fallback': s.get('fallback', 0),
                    }
                    for s in summaries
                ],
            },
        )
    except Exception as e:
        logger.warning(f'Push summary log_event failed: {e}')

    channel = get_notify_channel()
    if not channel:
        return
    result = _deliver_event(channel, '绿盟监控 - 推送汇总', message_text,
                            tag='Push summary')
    if result is not None and result.success:
        logger.info(f'Push summary sent: total={total_all}, success={success_all}, '
                    f'failed={failed_all}')


def emit_cleanup_summary(summary: dict):
    """清理任务执行完成后调用

    summary 字段（来自 _run_db_cleanup）:
      - started_at, finished_at: UTC ISO
      - ok: bool，是否全部步骤成功
      - steps: [{name, ok, detail, deleted/before/after/per_group/...}, ...]
      - errors: [str, ...]
    """
    event_type = 'cleanup_summary'

    if not is_event_enabled(event_type):
        return

    # 防重：最近 1 分钟内已有相同事件跳过（cron 触发，可能与其他 cron 撞时间）
    try:
        if _recent_event_exists(event_type, 1):
            logger.debug(f'Skip duplicate {event_type} (recent event already sent)')
            return
    except Exception:
        pass

    steps = summary.get('steps', [])
    errors = summary.get('errors', [])
    ok = summary.get('ok', len(errors) == 0)

    # 1) 写 system_event_log（按系统事件配置：失败时 WARNING，否则 INFO）
    severity = 'INFO' if ok else 'WARNING'
    try:
        log_event(
            event_type=event_type,
            severity=severity,
            product_name='',
            message={
                'started_at': summary.get('started_at', ''),
                'finished_at': summary.get('finished_at', ''),
                'ok': ok,
                'steps': steps,
                'errors': errors,
            },
        )
    except Exception as e:
        logger.warning(f'Failed to log cleanup_summary event: {e}')

    # 2) 按配置发通知
    channel = get_notify_channel()
    if not channel:
        return

    from src.notifiers.base import _utc_to_cst_display
    cst_now = _utc_to_cst_display(
        summary.get('finished_at', datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S'))
    )

    # 渲染消息体
    icon = '🧹' if ok else '⚠️'
    title = f'{icon} 清理任务{"完成" if ok else "部分失败"}'
    lines = [title, f"执行时间：{cst_now}", ""]

    # 步骤详情
    name_cn = {
        'heartbeat_log': 'heartbeat_log',
        'audit_log': 'audit_log (30天)',
        'delivery_log': 'delivery_log (90天)',
        'delivery_failed': 'delivery_log 失败行 (180天)',
        'event_log': 'system_event_log (已解决/INFO 180天, 未解决 365天)',
        'snapshots': 'snapshots (按 path_id 分组)',
    }
    for step in steps:
        nm = name_cn.get(step['name'], step['name'])
        mark = '✓' if step['ok'] else '✗'
        lines.append(f"{mark} {nm}: {step['detail']}")

    if errors:
        lines.append('')
        lines.append('错误:')
        for err in errors:
            lines.append(f"  - {err}")

    message_text = '\n'.join(lines)

    result = _deliver_event(channel, '绿盟监控 - 数据清理汇总', message_text,
                            tag='Cleanup summary')
    if result is not None and result.success:
        logger.info(f'Cleanup summary notification sent: ok={ok}')


def _fmt_duration(seconds: int) -> str:
    """Format duration in human-readable form."""
    if seconds < 60:
        return f'{seconds}秒'
    elif seconds < 3600:
        m, s = divmod(seconds, 60)
        return f'{m}分{s}秒'
    else:
        total_m = seconds // 60
        h = total_m // 60
        m = total_m % 60
        return f'{h}小时{m}分'


def _build_summary_message(summary: dict, mode: str) -> str:
    """Build collection summary notification message.

    结构:
      [头部] icon + mode + 总览 + 采集开始/结束 + 总耗时
      [采集情况段]  (有内容才出现)
         - 有新包:产品 → 类型 列表
         - 无新包但有错误:错误摘要
         - 0 items:统计 (0 空 / N 正常 / 共 M 产品)
      [推送段]  (有推送才出现)
         - 推送开始/结束 + 总耗时
         - 推送结果汇总 (成功/失败/给客户)
    """
    total_new = summary.get('total_new', 0)
    errors = summary.get('errors', [])
    products = summary.get('products', {})
    duration = summary.get('duration_s', 0)
    total_products = summary.get('products_total', len(products))

    # Determine icon and label
    if total_new > 0:
        icon = '🔔'
        severity = 'normal'
    elif errors:
        icon = '⚠️'
        severity = 'high'
    else:
        icon = 'ℹ️'
        severity = 'normal'

    mode_label = _MODE_LABELS.get(mode, mode)

    # ── 时间窗口(采集开始/结束 + 总耗时) ──
    started_at = summary.get('started_at', '')
    finished_at = summary.get('finished_at', '')
    from datetime import datetime, timezone, timedelta
    tz_cst = timezone(timedelta(hours=8))

    def _to_cst_str(iso_str):
        if not iso_str:
            return ''
        try:
            ts = iso_str.replace('Z', '+00:00')
            dt = datetime.fromisoformat(ts)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(tz_cst).strftime('%Y-%m-%d %H:%M:%S')
        except Exception:
            return iso_str

    start_cst = _to_cst_str(started_at)
    end_cst = _to_cst_str(finished_at)

    # ── 头部 ──
    lines = [f"{icon} {mode_label} 完成 | 新增 {total_new} 个包"]
    if start_cst:
        lines.append(f"采集开始：{start_cst}（CST）")
    if end_cst:
        lines.append(f"采集结束：{end_cst}（CST）")
    lines.append(f"耗时：{_fmt_duration(duration)}")

    # ── 采集情况段(独立小节) ──
    has_collection_section = total_new > 0 or errors or summary.get('zero_items')
    if has_collection_section:
        # 段标题 + 段间空一行
        lines.append('')
        lines.append('─' * 30)
        lines.append('📊 采集情况')

        if total_new > 0:
            lines.append('')
            lines.append(f'新增包详情（{total_new} 个）')
            for pname, pdata in sorted(products.items()):
                new_count = pdata.get('new', 0)
                if new_count == 0:
                    continue
                by_type = pdata.get('by_type', {})
                type_lines = []
                for pkg_type, count in sorted(by_type.items(), key=lambda x: -x[1]):
                    label = _PKG_TYPE_CN.get(pkg_type, pkg_type)
                    type_lines.append(f'{label}：{count}个包')
                type_str = '，'.join(type_lines)
                lines.append(f'  📦 {pname}')
                lines.append(f'     └─ {type_str}')

        elif errors:
            lines.append('')
            lines.append('错误摘要：')
            for err in errors[:5]:
                msg = err[:120] if len(err) > 120 else err
                lines.append(f'  • {msg}')

        # 0 items 诊断(quick 模式)
        zero_items = summary.get('zero_items', []) or []
        if zero_items:
            changed_diag = [d for d in zero_items if d.get('changed_urls')]
            stable_diag = [d for d in zero_items if not d.get('changed_urls')]
            lines.append('')
            if changed_diag:
                lines.append(
                    f'⚠️ {len(zero_items)} 个产品本次 0 items,'
                    f'其中 {len(changed_diag)} 个页面 hash 发生变化:'
                )
                for d in changed_diag:
                    lines.append(f'  • {d["name"]}')
                    for c in d['changed_urls'][:5]:
                        short = c['url'] if len(c['url']) <= 50 else '...' + c['url'][-47:]
                        if c.get('first_seen'):
                            lines.append(f'    - {short}')
                            lines.append(f'      hash: (首次记录,本次为基准)')
                        else:
                            lines.append(f'    - {short}')
                            lines.append(f'      hash: {c["prev"][:8]}... → {c["hash"][:8]}...')
                    if len(d['changed_urls']) > 5:
                        lines.append(f'    ... 共 {len(d["changed_urls"])} 个 URL 变化')
            else:
                # 改为:总产品 80 / 0 items 12 / 正常 68 的拆解
                normal_count = total_products - len(zero_items)
                lines.append(
                    f'ℹ️ {len(zero_items)} 个产品本次 0 items'
                    f' / {normal_count} 正常 (共 {total_products} 产品)'
                )

    # ── 推送段(独立小节) ──
    push_summaries = summary.get('push_summaries') or []
    if push_summaries:
        # 段标题 + 段间空一行
        lines.append('')
        lines.append('─' * 30)
        lines.append('📨 推送情况')

        # 推送时间窗口
        all_pushed = []
        for s in push_summaries:
            for item in s.get('items', []):
                pa = item.get('pushed_at', '')
                if pa:
                    all_pushed.append(pa)
        if all_pushed:
            push_start_utc = min(all_pushed)
            push_end_utc = max(all_pushed)
            try:
                start_dt = datetime.fromisoformat(push_start_utc.replace('Z', '+00:00'))
                end_dt = datetime.fromisoformat(push_end_utc.replace('Z', '+00:00'))
                start_cst_push = start_dt.astimezone(tz_cst).strftime('%Y-%m-%d %H:%M:%S')
                end_cst_push = end_dt.astimezone(tz_cst).strftime('%Y-%m-%d %H:%M:%S')
                push_seconds = int((end_dt - start_dt).total_seconds())
                lines.append('')
                lines.append(f'推送开始：{start_cst_push}（CST）')
                lines.append(f'推送结束：{end_cst_push}（CST）')
                lines.append(f'耗时：{_fmt_duration(push_seconds)}')
            except Exception:
                pass

        # 推送结果汇总
        total_push = sum(s.get('total', 0) for s in push_summaries)
        total_success = sum(s.get('success', 0) for s in push_summaries)
        total_failed = sum(s.get('failed', 0) for s in push_summaries)
        total_fallback = sum(s.get('fallback', 0) for s in push_summaries)

        lines.append('')
        result_line = f'推送结果汇总：成功 {total_success} / 失败 {total_failed}'
        if total_fallback:
            result_line += f' / 已补发 {total_fallback}'
        lines.append(result_line + f'（共 {total_push} 条交付）')

        # 按 (客户 × 产品) 聚合
        cust_prod = {}
        for s in push_summaries:
            cust = s.get('customer_name', '') or '(未指定客户)'
            for item in s.get('items', []):
                prod = item.get('product_name', '') or '(未知产品)'
                cust_prod.setdefault(cust, {}).setdefault(prod, 0)
                cust_prod[cust][prod] += 1

        lines.append('')
        lines.append('推送明细：')
        for cust in sorted(cust_prod.keys()):
            prod_lines = []
            for prod in sorted(cust_prod[cust].keys()):
                prod_lines.append(f'{prod} ×{cust_prod[cust][prod]}')
            lines.append(f'  📤 {cust}：' + '，'.join(prod_lines))

    return '\n'.join(lines)


def emit_collection_summary(summary: dict, mode: str):
    """采集任务入库完成后调用"""
    event_type = 'collection_summary'

    if not is_event_enabled(event_type):
        return

    # 防重：最近 5 分钟内已有相同 event_type 的记录则跳过
    try:
        if _recent_event_exists(event_type, 5):
            logger.debug(f'Skip duplicate collection_summary (recent event already sent)')
            return
    except Exception:
        pass

    total_new = summary.get('total_new', 0)
    total_rollback = summary.get('total_rollback', 0)
    errors = summary.get('errors', [])
    products = summary.get('products', {})
    duration = summary.get('duration_s', 0)

    # 2026-08-26: 写 DB(事件中心要看)。severity 跟结果挂钩 — 有错 WARNING/CRITICAL, 纯成功 INFO
    try:
        from src.models.event_log import log_event
        if errors:
            sev = 'CRITICAL' if total_rollback else 'WARNING'
        else:
            sev = 'INFO'
        log_event(
            event_type=event_type,
            severity=sev,
            message={
                'title': f'采集完成: 新增 {total_new} / 回滚 {total_rollback} (耗时 {duration}s)',
                'mode': mode,
                'total_new': total_new,
                'total_rollback': total_rollback,
                'duration_s': duration,
                'errors_count': len(errors),
                'errors': errors[:5],  # 最多 5 个错误
                'products': products,
            }
        )
    except Exception as e:
        logger.warning(f'emit_collection_summary: log_event failed: {e}')

    # 构建消息
    message_text = _build_summary_message(summary, mode)

    channel = get_notify_channel()
    if not channel:
        return

    result = _deliver_event(channel, '绿盟监控 - 采集任务完成', message_text,
                            tag='Collection summary')
    if result is not None and result.success:
        logger.info(f'Collection summary notification sent: {mode}, new={total_new}')


def emit_session_error(username: str, product_name: str, reason: str, source: str = 'session'):
    """Session心跳异常或系统健康检查告警时调用。
    source: 'session' - 具体用户Session异常
            'health_check' - 调度器健康检查失败
    """
    event_type = 'session_error'

    if not is_event_enabled(event_type):
        return

    channel = get_notify_channel()
    if not channel:
        return

    from src.notifiers.base import _utc_to_cst_display
    cst_now = _utc_to_cst_display(datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S'))

    if source == 'health_check':
        title = '【系统健康检查告警】'
        suggestion = '建议：请检查调度器是否正常运行'
    else:
        title = '【Session 异常】'
        suggestion = '建议：请更新该用户的 Session'

    message_text = '\n'.join([
        title,
        f"用户名：{username}",
        f"异常原因：{reason}",
        f"检测时间：{cst_now}",
        "",
        suggestion,
    ])

    # 记录到日志表
    # 2026-08-26: 事件中心需要统一 schema(message 加 title 字段,人类可读的一句话)
    # title 优先于前端模板拼接 — 显示给运维人看的第一行
    if source == 'health_check':
        simple_title = f'系统健康检查失败: {reason[:80]}'
    elif username:
        simple_title = f'Session 污染 ({username}): {reason[:80]}'
    else:
        simple_title = f'Session 污染: {reason[:80]}'

    log_event(
        event_type=event_type,
        severity='CRITICAL',
        product_name=product_name,
        message={
            'title': simple_title,
            'username': username,
            'reason': reason,
            'source': source,
            'detected_at': cst_now,
        }
    )

    # 发送通知
    notifier = _get_notifier(channel)
    if notifier:
        from src.notifiers.base import NotificationMessage, _format_markdown_bodies
        msg = NotificationMessage(
            title='绿盟监控 - Session 异常',
            product_name='',
            version_branch='',
            package_type='',
            file_name='',
            package_version='',
            md5_hash='',
            description_full=message_text,
        )
        try:
            bodies = _format_markdown_bodies(msg, skip_empty_meta=True)
            name = channel.get('name', '')
            for i, body in enumerate(bodies):
                payload = {'msgtype': 'markdown', 'markdown': {'content': body}}
                resp = requests.post(channel.get('config', {}).get('webhook_url'), json=payload, timeout=10)
                result = resp.json()
                if result.get('errcode') != 0:
                    logger.error(f'Failed to send session error notification: {result.get("errmsg", "unknown")}')
                    return
            logger.info(f'Event notification sent: {event_type}')
        except Exception as e:
            logger.error(f'Failed to send session error notification: {e}')


def emit_session_expired(session_id: int, purpose: str, collect_mode: str, reason: str, source: str = 'pre-flight'):
    """Session预检发现失效时直接发送通知（不写DB）。

    source: 'pre-flight' - 采集前预检发现的失效
            'heartbeat'  - 周期心跳发现的失效
    """
    event_type = 'session_expired'
    if not is_event_enabled(event_type):
        return

    channel = get_notify_channel()
    if not channel:
        return

    from src.notifiers.base import _utc_to_cst_display
    cst_now = _utc_to_cst_display(datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S'))

    purpose_cn = '采集' if purpose == 'collect' else '探测'
    collect_tag = f'/[{collect_mode}]' if purpose == 'collect' and collect_mode else ''

    message_text = '\n'.join([
        '【Session 失效】',
        f"Session ID：{session_id}",
        f"用途：{purpose_cn}{collect_tag}",
        f"失效原因：{reason}",
        f"检测时间：{cst_now}",
        "",
        "建议：请重新登录获取新的 Session cookie 并更新",
    ])

    notifier = _get_notifier(channel)
    if notifier:
        from src.notifiers.base import NotificationMessage, _format_markdown_bodies
        msg = NotificationMessage(
            title='绿盟监控 - Session 失效',
            product_name='',
            version_branch='',
            package_type='',
            file_name='',
            package_version='',
            md5_hash='',
            description_full=message_text,
        )
        try:
            bodies = _format_markdown_bodies(msg, skip_empty_meta=True)
            for i, body in enumerate(bodies):
                payload = {'msgtype': 'markdown', 'markdown': {'content': body}}
                resp = requests.post(channel.get('config', {}).get('webhook_url'), json=payload, timeout=10)
                result = resp.json()
                if result.get('errcode') != 0:
                    logger.error(f'Failed to send session_expired notification: {result.get("errmsg", "unknown")}')
                    return
            logger.info(f'Session expired notification sent: sid={session_id} ({purpose}{collect_tag})')
        except Exception as e:
            logger.error(f'Failed to send session_expired notification: {e}')


def emit_log_error(log_file: str, error_type: str, keyword: str,
                   context: str, line_number: int = None):
    """日志扫描发现异常时调用 — 既发通知也记 DB 事件(跟 collection_summary 一致)"""
    event_type = 'log_error'

    if not is_event_enabled(event_type):
        return

    channel = get_notify_channel()
    if not channel:
        return

    from src.notifiers.base import _utc_to_cst_display
    cst_now = _utc_to_cst_display(datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S'))

    message_text = '\n'.join([
        "【日志异常检测】",
        f"扫描时间：{cst_now}",
        f"异常类型：{error_type}",
        f"关键词：{keyword}",
        f"日志文件：{log_file}",
        "",
        "上下文：",
        context[:500] if context else '—',
    ])

    # 2026-08-26: 既发通知也写 DB — 跟 collection_summary / session_error 保持一致
    # 之前只发通知不写 DB,导致事件面板看不到这类事件
    try:
        from src.models.event_log import log_event
        log_event(
            event_type=event_type,
            severity='CRITICAL',
            message={
                'log_file': log_file,
                'error_type': error_type,
                'keyword': keyword,
                'context': context[:500] if context else '',
                'line_number': line_number,
            }
        )
    except Exception as e:
        logger.error(f'Failed to write log_error event to DB: {e}')

    # 发送通知
    notifier = _get_notifier(channel)
    if notifier:
        from src.notifiers.base import NotificationMessage, _format_markdown_bodies
        msg = NotificationMessage(
            title='绿盟监控 - 日志异常',
            product_name='',
            version_branch='',
            package_type='',
            file_name='',
            package_version='',
            md5_hash='',
            description_full=message_text,
        )
        try:
            bodies = _format_markdown_bodies(msg, skip_empty_meta=True)
            for i, body in enumerate(bodies):
                payload = {'msgtype': 'markdown', 'markdown': {'content': body}}
                resp = requests.post(channel.get('config', {}).get('webhook_url'), json=payload, timeout=10)
                result = resp.json()
                if result.get('errcode') != 0:
                    logger.error(f'Failed to send log error notification: {result.get("errmsg", "unknown")}')
                    return
            logger.info(f'Event notification sent: {event_type}')
        except Exception as e:
            logger.error(f'Failed to send log error notification: {e}')


def emit_channel_error(failures: list, checked: int = 0):
    """渠道体检（scheduler._channel_health_check）发现渠道不可用时调用。

    failures: [{channel_id, channel_name, channel_type, reason}, ...]
    一次体检只发一条汇总通知，避免多个坏渠道刷多条。
    """
    event_type = 'channel_error'

    if not failures or not is_event_enabled(event_type):
        return

    cst_now = _utc_to_cst_display(datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S'))
    names = '、'.join(str(f.get('channel_name') or f.get('channel_type') or '') for f in failures[:3])
    simple_title = f'渠道体检失败: {len(failures)} 个 ({names})'

    message_text = '\n'.join(
        ['【渠道体检失败】',
         f'检测时间：{cst_now}',
         f'本次检测 {checked} 个渠道，{len(failures)} 个不可用：',
         '']
        + [s for f in failures for s in (
            f"  ✗ [{f.get('channel_type', '')}] {f.get('channel_name', '')} (ID {f.get('channel_id', '')})",
            f"     原因：{str(f.get('reason', ''))[:200]}",
        )]
        + ['', '建议：进入「通知渠道」测试该渠道；邮箱密码/授权码过期请更新后重试。']
    )

    try:
        log_event(
            event_type=event_type,
            severity='CRITICAL',
            channel_id=failures[0].get('channel_id'),
            channel_type=failures[0].get('channel_type'),
            message={
                'title': simple_title,
                'checked': checked,
                'failures': failures,
                'detected_at': cst_now,
            },
        )
    except Exception as e:
        logger.error(f'Failed to write channel_error event to DB: {e}')

    channel = get_notify_channel()
    if not channel:
        return
    notifier = _get_notifier(channel)
    if not notifier:
        return

    from src.notifiers.base import NotificationMessage
    msg = NotificationMessage(
        title='绿盟监控 - 渠道体检失败',
        description_full=message_text,
    )
    try:
        result = notifier.send(msg, channel.get('config', {}))
        if result.success:
            logger.info(f'Channel error notification sent: {len(failures)} failing channel(s)')
        else:
            logger.error(f'Channel error notification failed: {result.error_message}')
    except Exception as e:
        logger.error(f'Failed to send channel error notification: {e}')


def emit_delivery_error(failures: list):
    """延迟队列重试耗尽 / 无可用渠道时调用。

    failures: [{queue_id, snapshot_id, rule_id, rule_name, customer_name,
                product_name, version, reason, attempts, error}, ...]

    process_delayed_queue 每轮把终止项汇总成一条事件：写 system_event_log
    供事件中心查看，并在系统事件通知开启时推送到配置渠道。终止项不会再
    自动重试，属于真实丢包，必须让人看见。
    """
    event_type = 'delivery_error'
    if not failures:
        return

    cst_now = _utc_to_cst_display(datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S'))
    title = f'投递终止: {len(failures)} 条推送未能送达'

    try:
        log_event(
            event_type=event_type,
            severity='ERROR',
            rule_id=failures[0].get('rule_id'),
            message={
                'title': title,
                'detected_at': cst_now,
                'count': len(failures),
                'items': failures[:50],
            },
        )
    except Exception as e:
        logger.error(f'Failed to write delivery_error event to DB: {e}')

    if not is_event_enabled(event_type):
        return

    channel = get_notify_channel()
    if not channel:
        return

    shown = failures[:20]
    lines = [
        '【投递终止】',
        f'时间：{cst_now}',
        f'本轮 {len(failures)} 条推送达到重试上限或无可用渠道，已停止自动重试：',
        '',
    ]
    for f in shown:
        owner = ' / '.join(str(x) for x in (
            f.get('customer_name'), f.get('rule_name')) if x) or f"规则 {f.get('rule_id')}"
        product = ' '.join(str(x) for x in (
            f.get('product_name'), f.get('version')) if x)
        reason = str(f.get('reason') or '')
        reason_cn = '无可用渠道' if reason == 'no_active_channel' else f'重试耗尽（{f.get("attempts") or "?"} 次）'
        lines.append(f"  ✗ 队列 #{f.get('queue_id')} {owner}")
        if product:
            lines.append(f"     {product}")
        lines.append(f"     原因：{reason_cn} — {str(f.get('error') or '')[:200]}")
    if len(failures) > len(shown):
        lines.append(f'  ... 另有 {len(failures) - len(shown)} 条，详见事件中心')

    lines += ['', '处理：检查渠道配置/网络后，在事件中心该事件下点击「重新入队」即可重试。']
    result = _deliver_event(channel, '绿盟监控 - 投递终止', '\n'.join(lines),
                            tag='delivery_error')
    if result is not None and result.success:
        logger.info(f'Delivery error notification sent: {len(failures)} item(s)')
    elif result is not None:
        logger.error(f'Delivery error notification failed: {result.error_message}')


def emit_network_error(errors: list, source: str = 'collector'):
    """采集过程遇到网络错误时汇总通知（不写数据库）。

    errors: list of dict, each with keys: product_name, url, error_msg
    source: 'collector' - nsfocus.py 单个URL采集失败
            'scheduler'   - scheduler.py 整产品采集异常
    """
    if not errors:
        return

    event_type = 'log_error'

    if not is_event_enabled(event_type):
        return

    channel = get_notify_channel()
    if not channel:
        return

    from src.notifiers.base import _utc_to_cst_display
    cst_now = _utc_to_cst_display(datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S'))

    lines = ["【采集网络错误】", f"检测时间：{cst_now}", ""]
    for i, e in enumerate(errors[:10], 1):
        # error_time 是 log 行的实际时间戳(CST),不是告警生成时间
        # 解决"告警延迟 8h 后看不出错误什么时候真发生"的问题
        err_time = e.get('error_time', '').replace('T', ' ')
        time_str = f"  时间: {err_time}" if err_time else ""
        lines.append(f"{i}. 产品:{e['product_name']}{time_str}")
        lines.append(f"   URL:{e['url']}")
        lines.append(f"   错误:{e['error_msg'][:100]}")
    if len(errors) > 10:
        lines.append(f"... 还有 {len(errors) - 10} 条错误")

    lines.extend(["", "建议：请检查网络连通性或调整 collect_timeout 配置"])

    # 发送通知（不写 DB）
    notifier = _get_notifier(channel)
    if notifier:
        from src.notifiers.base import NotificationMessage, _format_markdown_bodies
        msg = NotificationMessage(
            title='绿盟监控 - 采集网络错误',
            product_name='',
            version_branch='',
            package_type='',
            file_name='',
            package_version='',
            md5_hash='',
            description_full='\n'.join(lines),
        )
        try:
            bodies = _format_markdown_bodies(msg, skip_empty_meta=True)
            for i, body in enumerate(bodies):
                payload = {'msgtype': 'markdown', 'markdown': {'content': body}}
                resp = requests.post(channel.get('config', {}).get('webhook_url'), json=payload, timeout=10)
                result = resp.json()
                if result.get('errcode') != 0:
                    logger.error(f'Failed to send network error notification: {result.get("errmsg", "unknown")}')
                    return
            logger.info(f'Event notification sent: {event_type}, count={len(errors)}')
        except Exception as e:
            logger.error(f'Failed to send network error notification: {e}')


def _build_release_watch_message(overdue: list, recovered: list) -> str:
    from src.notifiers.base import _utc_to_cst_display
    cst_now = _utc_to_cst_display(datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S'))

    lines = []
    if overdue:
        lines.append('【升级包发布超期】')
        lines.append(f'检测时间：{cst_now}')
        lines.append('')
        ordered = sorted(
            overdue,
            key=lambda a: (a.get('severity') != 'CRITICAL',
                           -float(a.get('overdue_days') or 0)),
        )
        for i, a in enumerate(ordered[:30], 1):
            icon = '🔴' if a.get('severity') == 'CRITICAL' else '⚠️'
            lines.append(f"{i}. {icon} {a.get('severity')} {a.get('title', '')}")
            if a.get('kind') == 'never_collected':
                lines.append(f"   已观察 {float(a.get('overdue_days') or 0):.0f} 天，"
                             f"仍未采到任何包")
            else:
                lines.append(f"   预期间隔 {float(a.get('expected_days') or 0):.0f} 天，"
                             f"已 {float(a.get('overdue_days') or 0):.0f} 天未发布；"
                             f"最后发布 {str(a.get('last_published_at') or '')[:10]}")
            lines.append(f"   URL: {a.get('source_url', '')}")
        if len(ordered) > 30:
            lines.append(f"... 还有 {len(ordered) - 30} 条")
        lines.extend(['',
                      '建议：先核对产品管理里的路径是否变更；若厂商已停止该版本发布，'
                      '可在事件中心将该告警标记为已解决。'])

    if recovered:
        if lines:
            lines.append('')
        lines.append('【已恢复发布】')
        for a in recovered[:20]:
            lines.append(f"- {a.get('title', a.get('source_url', ''))}")
        if len(recovered) > 20:
            lines.append(f"... 还有 {len(recovered) - 20} 条")

    return '\n'.join(lines)


def emit_release_watch(overdue: list, recovered: list = (), *, send: bool = True):
    """记录发布节奏告警/恢复事件，并按需发送一条汇总通知。

    事件记录始终写入（事件中心可见）；send/is_event_enabled 只控制 IM 通知。
    """
    for a in overdue or []:
        log_event(
            event_type='release_overdue',
            severity=a.get('severity', 'WARNING'),
            product_name=a.get('product_name', ''),
            source_url=a.get('source_url', ''),
            message={
                'title': a.get('title', ''),
                'kind': a.get('kind', ''),
                'source_id': a.get('source_id'),
                'chain': a.get('chain', []),
                'expected_days': a.get('expected_days', 0),
                'overdue_days': a.get('overdue_days', 0),
                'last_published_at': a.get('last_published_at', ''),
                'sample_count': a.get('sample_count', 0),
                'first_seen_at': a.get('first_seen_at', ''),
            },
        )
    for a in recovered or []:
        log_event(
            event_type='release_recovered',
            severity='INFO',
            product_name=a.get('product_name', ''),
            source_url=a.get('source_url', ''),
            message={
                'title': a.get('title', ''),
                'kind': 'recovered',
                'source_id': a.get('source_id'),
                'chain': a.get('chain', []),
                'last_published_at': a.get('last_published_at', ''),
            },
        )

    if not send or not (overdue or recovered):
        return
    notify_overdue = [a for a in overdue
                      if is_event_enabled('release_overdue')]
    notify_recovered = [a for a in recovered
                        if is_event_enabled('release_recovered')]
    if not notify_overdue and not notify_recovered:
        return
    channel = get_notify_channel()
    if not channel:
        return

    text = _build_release_watch_message(notify_overdue, notify_recovered)
    result = _deliver_event(channel, '绿盟监控 - 升级包发布提醒', text,
                            tag='Release watch')
    if result is not None and result.success:
        logger.info(f'Release watch notification sent: '
                    f'overdue={len(notify_overdue)}, '
                    f'recovered={len(notify_recovered)}')


def emit_login_bruteforce(ip: str, count: int, recent_failures: list):
    """检测到同一 IP 连续登录失败 ≥3 次时调用（由 log_scanner 触发）"""
    event_type = 'login_bruteforce'

    if not is_event_enabled(event_type):
        return

    channel = get_notify_channel()
    if not channel:
        return

    from src.notifiers.base import _utc_to_cst_display
    cst_now = _utc_to_cst_display(datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S'))

    failure_details = '\n'.join([
        f"- {ts} | {details.get('reason', 'unknown')}" + (f" | 用户: {details.get('username', '')}" if details.get('username') else '')
        for ts, details in recent_failures
    ]) or '无详细记录'

    message_text = '\n'.join([
        "【登录暴力破解告警】",
        f"攻击 IP：{ip}",
        f"失败次数：{count} 次",
        f"检测时间：{cst_now}",
        "",
        "最近失败记录：",
        failure_details,
        "",
        "建议：请检查是否有人在尝试暴力破解该账户",
    ])

    # 记录到日志表
    log_event(
        event_type=event_type,
        severity='CRITICAL',
        message={
            'ip': ip,
            'count': count,
            'recent_failures': recent_failures,
        }
    )

    # 发送通知
    notifier = _get_notifier(channel)
    if notifier:
        from src.notifiers.base import NotificationMessage, _format_markdown_bodies
        msg = NotificationMessage(
            title='绿盟监控 - 登录暴力破解告警',
            product_name='',
            version_branch='',
            package_type='',
            file_name='',
            package_version='',
            md5_hash='',
            description_full=message_text,
        )
        try:
            bodies = _format_markdown_bodies(msg, skip_empty_meta=True)
            for i, body in enumerate(bodies):
                payload = {'msgtype': 'markdown', 'markdown': {'content': body}}
                resp = requests.post(channel.get('config', {}).get('webhook_url'), json=payload, timeout=10)
                result = resp.json()
                if result.get('errcode') != 0:
                    logger.error(f'Failed to send login_bruteforce notification: {result.get("errmsg", "unknown")}')
                    return
            logger.info(f'Event notification sent: {event_type}')
        except Exception as e:
            logger.error(f'Failed to send login_bruteforce notification: {e}')