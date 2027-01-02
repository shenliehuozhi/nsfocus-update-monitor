"""Sources, Channels, Subscriptions, Customers, History — concise API routes."""

from flask import Blueprint, request, jsonify, g, current_app, Response
from src.web.auth import require_auth
from src.web.response_cache import DBStampCache
from src.core.logger import get_logger
from src.core.site_url import get_base_url, normalize_base_url, invalidate_site_base_cache
logger = get_logger('api')


def _lookup_chains_for_url(source_id, source_url: str) -> list:
    """Return all chains whose path.url matches `source_url` for this source.

    Used by /api/data/search to attach chain-list per hit so the frontend
    can render one row per chain (instead of collapsing N chains into 1
    physical row).

    Returns a list of chains (each chain = list of strings). Empty list
    when the URL has no matching path (e.g. source_id is null or content
    sources were not yet loaded).
    """
    if not source_id or not source_url:
        return []
    from src.models.database import query
    # 兼容绝对/相对两种 URL:paths[*].url 存的是相对路径(/update/...)，
    # 真实 search 端点会在循环里按当前站点基础地址剥成相对
    # 路径,但 helper 也允许直接收绝对路径做归一化。
    base = get_base_url()
    norm_url = source_url.rstrip('/')
    if norm_url.startswith(base):
        norm_url = norm_url[len(base):].rstrip('/')
    rows = query(
        "SELECT package_type FROM content_sources WHERE id = ?",
        (source_id,)
    )
    if not rows:
        return []
    import json as _json
    try:
        pt = _json.loads(rows[0]['package_type'] or '{}')
    except Exception:
        return []
    paths = pt.get('paths') or []
    out = []
    for p in paths:
        if not isinstance(p, dict):
            continue
        if (p.get('url') or '').rstrip('/') != norm_url:
            continue
        chain = p.get('chain')
        if isinstance(chain, list) and chain:
            out.append(list(chain))
    return out


def _clamp_attach_mb(value) -> int:
    """附件上限统一收敛到 0（跟随上级默认）或 1..100MB 硬上限。"""
    from src.notifiers.email import clamp_attachment_limit_mb
    return clamp_attachment_limit_mb(value)


def _normalize_vendor_base_payload(data: dict):
    """校验并规范化设置载荷中的 vendor_base_url；非法返回错误信息。"""
    if 'vendor_base_url' not in data:
        return None
    raw = str(data.get('vendor_base_url') or '').strip()
    if not raw:
        data['vendor_base_url'] = ''
        return None
    norm = normalize_base_url(raw)
    if not norm:
        return '站点域名格式无效，请填写如 https://update.nsfocus.com 的地址'
    data['vendor_base_url'] = norm
    return None


def _normalize_web_allowlist_payload(data: dict):
    """校验并规范化 Web 访问来源白名单；保存新配置时关闭旧版 API/本机开关。"""
    if 'web_allowlist' in data or 'api_allowlist' in data:
        from src.web.allowlist import parse_allowlist
        raw = data.get('web_allowlist') if 'web_allowlist' in data else data.get('api_allowlist')
        items, err = parse_allowlist(str(raw or ''))
        if err:
            return err
        normalized = ', '.join(items)
        data['web_allowlist'] = normalized
        data['api_allowlist'] = normalized
        data['api_localhost_only'] = '0'
        data['api_allowlist_enabled'] = '0'
    if 'web_allowlist_enabled' in data:
        data['api_localhost_only'] = '0'
        data['api_allowlist_enabled'] = '0'
    return None


def _after_vendor_base_saved(old_base: str, data: dict):
    """站点域名保存后：失效缓存、迁移库中旧域名链接并记录审计日志。"""
    if 'vendor_base_url' not in data:
        return
    invalidate_site_base_cache()
    new_base = get_base_url(force=True)
    if new_base == old_base:
        return
    try:
        from src.core.site_url import rewrite_stored_urls
        migrated = rewrite_stored_urls(old_base, new_base)
        logger.info(f'vendor site base changed: {old_base} -> {new_base}, migrated={migrated}')
    except Exception as e:
        logger.error(f'vendor site base migration failed: {e}')


def _audit(action: str, details: dict = None):
    """委托统一审计实现（src.core.logger.log_audit），不再各自维护审计 handler。"""
    from src.core.logger import log_audit
    ip = request.headers.get('X-Forwarded-For', request.remote_addr) or ''
    log_audit(action, user_id=getattr(g, 'user_id', '?'), ip=ip, details=details)

# ── Content Sources ──────────────────────────────────────

bp_sources = Blueprint('sources', __name__, url_prefix='/api/sources')

@bp_sources.route('', methods=['GET'])
def list_sources():
    # list_sources() lives in src.models.snapshot (renamed from content_source during refactor).
    from src.models.snapshot import list_sources as ls
    rows = ls('nsfocus')
    return jsonify({'code': 0, 'data': [dict(r) for r in rows]})

# ── Channels ─────────────────────────────────────────────

bp_channels = Blueprint('channels', __name__, url_prefix='/api/channels')

@bp_channels.route('', methods=['GET'])
@require_auth
def list_channels():
    from src.models.channel import list_by_user
    rows = list_by_user(g.user_id)
    return jsonify({'code': 0, 'data': [dict(r) for r in rows]})

@bp_channels.route('', methods=['POST'])
@require_auth
def create_channel():
    data = request.get_json() or {}
    name = data.get('name', '')
    ch_type = data.get('type', '')
    config = data.get('config', {})
    if not name or not ch_type:
        return jsonify({'code': 40001, 'message': '缺少参数'}), 400
    from src.models.channel import create
    cid = create(g.user_id, name, ch_type, config,
                 email_hourly_limit=data.get('email_hourly_limit', 0),
                 email_daily_limit=data.get('email_daily_limit', 0))
    _audit('channel_create', {'id': cid, 'name': name, 'type': ch_type})
    return jsonify({'code': 0, 'data': {'id': cid}})

@bp_channels.route('/<int:ch_id>', methods=['PUT'])
@require_auth
def update_channel(ch_id: int):
    data = request.get_json() or {}
    from src.models.channel import update
    update(ch_id, **data)
    _audit('channel_update', {'id': ch_id})
    return jsonify({'code': 0})

@bp_channels.route('/<int:ch_id>', methods=['DELETE'])
@require_auth
def delete_channel(ch_id: int):
    from src.models.channel import get_by_id
    ch = get_by_id(ch_id)
    ch_name = ch['name'] if ch else f'id={ch_id}'

    from src.models.database import query
    msgs = []

    # subscription rules that reference this channel via rule_channels
    ref_rules = query(
        "SELECT sr.id, sr.name FROM subscription_rules sr "
        "INNER JOIN rule_channels rc ON sr.id = rc.rule_id "
        "WHERE rc.channel_id = ?", (ch_id,))
    if ref_rules:
        names = '、'.join(f'「{r["name"]}」(id={r["id"]})' for r in ref_rules)
        msgs.append(f'订阅规则：{names}')

    # NOTE: delivery_log 是只读审计流水,不作为删除拦截依据。
    # 历史记录保留,UI 走 fallback name 显示"未知渠道"。
    # 校验它会让用户被卡死 — 历史记录没提供清理入口,见 §32.5。

    if msgs:
        msg = f'渠道「{ch_name}」存在以下关联，无法删除：\n  • ' + '\n  • '.join(msgs) + '\n\n请先在订阅规则中取消该渠道的绑定后再试。'
        return jsonify({'code': 40900, 'message': msg}), 409

    from src.models.channel import delete as ch_delete
    ch_delete(ch_id)
    _audit('channel_delete', {'id': ch_id})
    return jsonify({'code': 0})

@bp_channels.route('/<int:ch_id>/test', methods=['POST'])
@require_auth
def test_channel(ch_id: int):
    from src.models.channel import get_by_id
    from src.notifiers.base import NotificationMessage
    from src.notifiers.router import NOTIFIERS
    from src.notifiers._log import TestLogWriter

    ch = get_by_id(ch_id)
    if not ch:
        return jsonify({'code': 40400}), 404

    test_msg = NotificationMessage(
        title='测试通知',
        product_name='测试产品',
        version_branch='V1.0',
        package_type='test',
        file_name='test_package.bin',
        package_version='1.0.0',
        md5_hash='a' * 32,
        description_summary='这是一条测试消息，用于验证渠道配置。',
        urgency='normal'
    )

    notifier = NOTIFIERS.get(ch['type'])
    if not notifier:
        return jsonify({'code': 40001, 'message': f'Unknown channel type: {ch["type"]}'}), 400

    # 5 个渠道都注入 log_writer 到 config._test_log_writer。
    # log 路径按渠道分文件 /tmp/<type>_test_<id>.log,跟 email 同款机制。
    # 各 send() 内用 get_log_writer(config, type, ch_id, ch_name) 自动拿到对应 writer
    # (没注入 = noop,生产路径不受影响)。
    ch_type = ch['type']
    if ch_type == 'email':
        log_path = f'/tmp/email_test_{ch_id}.log'
    else:
        log_path = f'/tmp/{ch_type}_test_{ch_id}.log'
    log_writer = TestLogWriter(ch_id, ch.get('name', ''), log_path=log_path,
                              header=f'{ch_type.capitalize()} Test Log')
    ch_cfg = dict(ch['config'])
    ch_cfg['_test_log_writer'] = log_writer
    ch_cfg['_channel_id'] = ch_id
    # 实际推送模拟(仅测试)
    result = notifier.send(test_msg, ch_cfg)

    return jsonify({
        'code': 0,
        'data': {
            'success': result.success,
            'error': result.error_message,
            'log_path': log_path,
        }
    })


@bp_channels.route('/<int:ch_id>/test-log', methods=['GET'])
@require_auth
def get_channel_test_log(ch_id: int):
    """Read the most recent test log for any channel type.

    Path convention: /tmp/<type>_test_<id>.log (5 notifiers all share this
    scheme; email is grandfathered at /tmp/email_test_<id>.log for back-compat).

    Returns 404 if no test has been run yet.
    """
    import os
    from src.models.channel import get_by_id
    ch = get_by_id(ch_id)
    if not ch:
        return jsonify({'code': 40400, 'message': '渠道不存在'}), 404
    ch_type = ch.get('type', 'email')
    if ch_type == 'email':
        path = f'/tmp/email_test_{ch_id}.log'
    else:
        path = f'/tmp/{ch_type}_test_{ch_id}.log'
    if not os.path.exists(path):
        return jsonify({'code': 40400, 'message': '尚未运行测试'}), 404
    try:
        stat = os.stat(path)
        with open(path, 'r', encoding='utf-8') as f:
            content = f.read()
    except OSError as e:
        return jsonify({'code': 50000, 'message': f'读取失败: {e}'}), 500
    return jsonify({
        'code': 0,
        'data': {
            'path': path,
            'size': stat.st_size,
            'mtime': stat.st_mtime,
            'content': content,
        }
    })


@bp_channels.route('/log-file', methods=['GET'])
@require_auth
def read_log_file():
    """Generic log file reader restricted to whitelisted test/push log paths.

    Used by the push result modal AND the channel 测试按钮 to display the
    in-flight trace. Both live under /tmp with names matching the whitelist:

      /tmp/email_test_<id>.log      (legacy email 测试)
      /tmp/<type>_test_<id>.log     (dingtalk/feishu/wecom/apprise 测试)
      /tmp/email_push_<id>_<ts>.log (legacy email push)
      /tmp/<type>_push_<id>_<ts>.log(future per-channel push)

    Where <type> is one of: dingtalk, feishu, wecom, apprise, email.

    Path traversal protection: only allow files under /tmp whose name matches
    this exact pattern.
    """
    import os
    import re
    path = request.args.get('path', '')
    # Whitelist: /tmp/(<type>)_(test|push)_(<id>).log or (test|push)_(<id>_<ts>).log
    if not re.fullmatch(
        r'/tmp/(email|dingtalk|feishu|wecom|apprise)_(test|push)_[\d_]+\.log',
        path):
        return jsonify({'code': 40001, 'message': '非法的日志文件路径'}), 400
    if not os.path.exists(path):
        return jsonify({'code': 40400, 'message': '日志文件不存在'}), 404
    try:
        stat = os.stat(path)
        with open(path, 'r', encoding='utf-8') as f:
            content = f.read()
    except OSError as e:
        return jsonify({'code': 50000, 'message': f'读取失败: {e}'}), 500
    return jsonify({
        'code': 0,
        'data': {
            'path': path,
            'size': stat.st_size,
            'mtime': stat.st_mtime,
            'content': content,
        }
    })

# ── Customers ────────────────────────────────────────────

bp_customers = Blueprint('customers', __name__, url_prefix='/api/customers')

@bp_customers.route('', methods=['GET'])
@require_auth
def list_customers():
    from src.models.customer import list_all
    rows = list_all()
    return jsonify({'code': 0, 'data': rows})

@bp_customers.route('/push-summary', methods=['GET'])
@require_auth
def push_summary():
    """按客户聚合推送统计 — 给 history 页顶部摘要 + 仪表盘客户推送卡片用。

    Query: ?days=N (默认 30, 0 = 全部)
    返回: {days, items: [{id, name, total, success, failed, last_sent_at, last_product}]}
    feat/customer-push-card 2026-09-02
    """
    from src.models.database import query
    days = request.args.get('days', 30, type=int)
    days_filter = '' if days <= 0 else f"AND dl.sent_at >= datetime('now', '-{int(days)} days')"
    rows = query(f"""
        SELECT c.id, c.name,
               COUNT(dl.id) AS total,
               SUM(CASE WHEN dl.delivery_status='sent' THEN 1 ELSE 0 END) AS success,
               SUM(CASE WHEN dl.delivery_status='failed' THEN 1 ELSE 0 END) AS failed,
               MAX(dl.sent_at) AS last_sent_at
        FROM customers c
        LEFT JOIN delivery_log dl ON dl.customer_id = c.id {days_filter}
        GROUP BY c.id, c.name
        ORDER BY total DESC, c.name
    """)
    out = []
    for r in rows:
        d = dict(r)
        d['total'] = d.get('total') or 0
        d['success'] = d.get('success') or 0
        d['failed'] = d.get('failed') or 0
        if d['last_sent_at']:
            snap = query("""SELECT s.product_name FROM delivery_log dl
                            JOIN snapshots s ON dl.snapshot_id = s.id
                            WHERE dl.customer_id = ? ORDER BY dl.sent_at DESC LIMIT 1""", (d['id'],))
            d['last_product'] = snap[0]['product_name'] if snap else ''
        else:
            d['last_product'] = ''
        out.append(d)
    return jsonify({'code': 0, 'data': {'days': days, 'items': out}})

@bp_customers.route('/<int:customer_id>/service-report', methods=['GET'])
@require_auth
def customer_service_report(customer_id):
    """客户月度服务报告：当月推送明细。

    Query: ?month=YYYY-MM（默认当前月，按 UTC+8 划分月份边界）
    """
    import re

    from src.core.timeutil import cst_month_bounds, cst_now
    from src.models.customer import get_by_id
    from src.models.database import query

    customer = get_by_id(customer_id)
    if not customer:
        return jsonify({'code': 40400, 'message': '客户不存在'}), 404

    month = (request.args.get('month') or '').strip()
    if month:
        if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', month):
            return jsonify({'code': 40000, 'message': 'month 格式应为 YYYY-MM'}), 400
        year, mon = int(month[:4]), int(month[5:7])
    else:
        now = cst_now()
        year, mon = now.year, now.month
        month = f'{year:04d}-{mon:02d}'

    # 月份边界按 UTC+8 划分，DB 内仍是 UTC
    start, end = cst_month_bounds(year, mon)

    rows = query(
        """SELECT dl.delivery_status, dl.sent_at,
                  COALESCE(NULLIF(dl.created_at, ''), dl.sent_at) AS happened_at,
                  s.product_name, s.version_branch, s.package_version, s.package_type
           FROM delivery_log dl
           LEFT JOIN snapshots s ON dl.snapshot_id = s.id
           WHERE dl.customer_id = ?
             AND datetime(COALESCE(NULLIF(dl.created_at, ''), dl.sent_at)) >= ?
             AND datetime(COALESCE(NULLIF(dl.created_at, ''), dl.sent_at)) < ?
           ORDER BY datetime(COALESCE(NULLIF(dl.created_at, ''), dl.sent_at)) DESC""",
        (customer_id, start, end),
    )

    total = len(rows)
    success = sum(1 for r in rows if r['delivery_status'] == 'sent')
    failed = sum(1 for r in rows if r['delivery_status'] == 'failed')
    deliveries = [{
        'sent_at': r['happened_at'] or '',
        'product_name': r['product_name'] or '',
        'version': r['package_version'] or r['version_branch'] or '',
        'package_type': r['package_type'] or '',
        'status': r['delivery_status'] or '',
    } for r in rows[:100]]

    return jsonify({'code': 0, 'data': {
        'customer': {
            'id': customer_id,
            'name': customer.get('name') or '',
            'company': customer.get('company') or '',
        },
        'month': month,
        'month_label': f'{year}年{mon}月',
        'summary': {
            'total': total,
            'success': success,
            'failed': failed,
            'success_rate': round(success * 100.0 / total, 1) if total else None,
        },
        'deliveries': deliveries,
        'truncated': total > len(deliveries),
    }})


@bp_customers.route('', methods=['POST'])
@require_auth
def create_customer():
    data = request.get_json() or {}
    # Validate required fields
    required = ['name', 'company', 'email']
    for f in required:
        if not data.get(f, '').strip():
            return jsonify({'code': 40001, 'message': f'{f} 为必填项'}), 400
    # Sanitize: strip all string values
    for k in data:
        if isinstance(data[k], str):
            data[k] = data[k].strip()
    if 'attachment_max_mb' in data:
        data['attachment_max_mb'] = _clamp_attach_mb(data.get('attachment_max_mb'))
    # Check duplicate name
    from src.models.database import query
    existing = list(query("SELECT id FROM customers WHERE name = ?", (data['name'],)))
    if existing:
        return jsonify({'code': 40001, 'message': '客户名称已存在'}), 400
    from src.models.customer import create
    cid = create(g.user_id, **data)
    _audit('customer_create', {'id': cid, 'name': data.get('name'), 'company': data.get('company')})
    return jsonify({'code': 0, 'data': {'id': cid}})

@bp_customers.route('/<int:cid>', methods=['PUT'])
@require_auth
def update_customer(cid: int):
    data = request.get_json() or {}
    if 'name' in data and isinstance(data['name'], str):
        data['name'] = data['name'].strip()
        # Check duplicate name (exclude self)
        from src.models.database import query
        existing = list(query("SELECT id FROM customers WHERE name = ? AND id != ?", (data['name'], cid)))
        if existing:
            return jsonify({'code': 40001, 'message': '客户名称已存在'}), 400
    if 'attachment_max_mb' in data:
        data['attachment_max_mb'] = _clamp_attach_mb(data.get('attachment_max_mb'))
    from src.models.customer import update
    update(cid, **data)
    _audit('customer_update', {'id': cid})
    return jsonify({'code': 0})

@bp_customers.route('/<int:cid>/', methods=['DELETE'], strict_slashes=False)
@bp_customers.route('/<int:cid>', methods=['DELETE'])
@require_auth
def delete_customer(cid: int):
    from src.models.customer import get_by_id
    cust = get_by_id(cid)
    cust_name = cust['name'] if cust else f'id={cid}'

    from src.models.customer import delete
    from src.models.database import query
    msgs = []

    # subscription_rules that set this customer
    ref_rules = query("SELECT id, name FROM subscription_rules WHERE customer_id = ?", (cid,))
    if ref_rules:
        names = '、'.join(f'「{r["name"]}」(id={r["id"]})' for r in ref_rules)
        msgs.append(f'订阅规则：{names}')

    # rule_channels that bind this customer
    ref_rc = query(
        "SELECT sr.id, sr.name FROM subscription_rules sr "
        "INNER JOIN rule_channels rc ON sr.id = rc.rule_id "
        "WHERE rc.customer_id = ?", (cid,))
    if ref_rc:
        names = '、'.join(f'「{r["name"]}」(id={r["id"]})' for r in ref_rc)
        msgs.append(f'渠道绑定：{names}')

    # NOTE: delivery_log 是只读审计流水,不作为删除拦截依据。
    # 历史记录保留,UI 走 fallback name 显示"未知客户"。
    # 校验它会让用户被卡死 — 历史记录没提供清理入口,见 §32.5。

    if msgs:
        msg = f'客户「{cust_name}」存在以下关联，无法删除：\n  • ' + '\n  • '.join(msgs) + '\n\n请先删除或解绑相关订阅规则后再试。'
        return jsonify({'code': 40900, 'message': msg}), 409

    # 并发兜底: API 层先 check 通过后到 delete 之间,可能有新引用插入
    # 模型层 customer.py:delete 会抛 ValueError,这里接住统一报 409
    try:
        delete(cid)
    except ValueError as e:
        return jsonify({'code': 40900, 'message': f'客户「{cust_name}」存在关联,无法删除:{e}'}), 409

    _audit('customer_delete', {'id': cid})
    return jsonify({'code': 0})

# ── Subscriptions ─────────────────────────────────────────

bp_subscriptions = Blueprint('subscriptions', __name__, url_prefix='/api/subscriptions')


def _initial_collection_guard() -> str | None:
    """创建/启用订阅规则前要求至少完成一轮采集。

    首轮采集会把站点上全部存量包识别为「新增」；此时若规则已启用，
    会一次性推送大量历史包。返回错误文案表示应拒绝本次操作。
    """
    from src.core.scheduler import get_status
    from src.models.snapshot import collection_baseline_ready
    try:
        running = bool(get_status().get('is_running'))
    except Exception:
        running = False
    if collection_baseline_ready(running):
        return None
    if running:
        return '首次采集正在进行中，请等待本轮采集完成后再创建或启用订阅规则，否则会把全部存量包当作新增批量推送。'
    return ('尚未完成首次采集：请先到「采集数据」页点击「全量采集」，完成后再创建或启用订阅规则，'
            '否则首次采集到的全部包会被当作新增批量推送。')


@bp_subscriptions.route('', methods=['GET'])
@require_auth
def list_subscriptions():
    from src.models.subscription import list_rules
    rows = list_rules(g.user_id)
    return jsonify({'code': 0, 'data': rows})


@bp_subscriptions.route('/push-summary', methods=['GET'])
@require_auth
def subscription_push_summary():
    """按订阅规则聚合近 N 天命中/投递，用于识别长期未命中的无效规则。

    Query: ?days=N（默认 30，0 = 全部）
    `packages` 为去重后的快照数，失败投递也计入命中；`last_at` 优先 created_at。
    """
    from src.models.database import query

    days = max(0, min(request.args.get('days', 30, type=int), 3650))
    window = (
        ''
        if days <= 0
        else f"AND datetime(COALESCE(NULLIF(dl.created_at, ''), dl.sent_at)) "
             f">= datetime('now', '-{days} days')"
    )
    where = ''
    params = ()
    if g.user_id:
        where = 'WHERE r.user_id = ?'
        params = (g.user_id,)
    rows = query(
        f"""SELECT r.id,
                   COUNT(DISTINCT dl.snapshot_id) AS packages,
                   COUNT(dl.id) AS deliveries,
                   SUM(CASE WHEN dl.delivery_status='sent' THEN 1 ELSE 0 END) AS sent,
                   SUM(CASE WHEN dl.delivery_status='failed' THEN 1 ELSE 0 END) AS failed,
                   MAX(COALESCE(NULLIF(dl.created_at, ''), dl.sent_at)) AS last_at
            FROM subscription_rules r
            LEFT JOIN delivery_log dl ON dl.rule_id = r.id {window}
            {where}
            GROUP BY r.id""",
        params,
    )
    items = [
        {
            'id': r['id'],
            'packages': r['packages'] or 0,
            'deliveries': r['deliveries'] or 0,
            'sent': r['sent'] or 0,
            'failed': r['failed'] or 0,
            'last_at': r['last_at'] or '',
        }
        for r in rows
    ]
    return jsonify({'code': 0, 'data': {'days': days, 'items': items}})

@bp_subscriptions.route('', methods=['POST'])
@require_auth
def create_subscription():
    guard = _initial_collection_guard()
    if guard:
        return jsonify({'code': 409, 'message': guard}), 409
    data = request.get_json() or {}
    channels = data.pop('channels', [])
    customers = data.pop('customers', [])
    from src.models.subscription import create_rule, bind_channel, unbind_channel
    rid = create_rule(g.user_id, **data)
    unbind_channel(rid)
    # channels 兼容两种格式:
    #   老: [channel_id, channel_id, ...]  (数字 list)
    #   新: [{channel_id, customer_id, customer_emails, attachment_max_mb, template, extras}, ...]  (对象 list)
    for ch in channels:
        if isinstance(ch, dict):
            bind_channel(
                rid,
                channel_id=ch.get('channel_id'),
                customer_id=ch.get('customer_id'),
                customer_emails=ch.get('customer_emails', '') or '',
                attachment_max_mb=_clamp_attach_mb(ch.get('attachment_max_mb')),
                template=ch.get('template', '') or '',
                extras=ch.get('extras', '{}') or '{}',
            )
        else:
            # 老格式: 纯数字 channel_id
            bind_channel(rid, channel_id=ch)
    for cust_id in customers:
        bind_channel(rid, customer_id=cust_id)
    _audit('subscription_create', {'id': rid, 'name': data.get('name')})
    return jsonify({'code': 0, 'data': {'id': rid}})

@bp_subscriptions.route('/<int:rid>', methods=['PUT'])
@require_auth
def update_subscription(rid: int):
    data = request.get_json() or {}
    channels = data.pop('channels', None)
    customers = data.pop('customers', None)
    from src.models.subscription import get_rule, update_rule, bind_channel, unbind_channel
    if 'enabled' in data and int(data.get('enabled') or 0):
        current = get_rule(rid)
        if current and not current.get('enabled'):
            guard = _initial_collection_guard()
            if guard:
                return jsonify({'code': 409, 'message': guard}), 409
    update_rule(rid, **data)
    if channels is not None:
        unbind_channel(rid)
        for ch in channels:
            if isinstance(ch, dict):
                bind_channel(
                    rid,
                    channel_id=ch.get('channel_id'),
                    customer_id=ch.get('customer_id'),
                    customer_emails=ch.get('customer_emails', '') or '',
                    attachment_max_mb=_clamp_attach_mb(ch.get('attachment_max_mb')),
                    template=ch.get('template', '') or '',
                    extras=ch.get('extras', '{}') or '{}',
                )
            else:
                bind_channel(rid, channel_id=ch)
    if customers is not None:
        for cust_id in customers:
            bind_channel(rid, customer_id=cust_id)
    _audit('subscription_update', {'id': rid})
    return jsonify({'code': 0})

@bp_subscriptions.route('/<int:rid>', methods=['DELETE'])
@require_auth
def delete_subscription(rid: int):
    import traceback
    from src.models.subscription import delete_rule
    try:
        delete_rule(rid)
    except Exception as e:
        import sys, logging
        logging.getLogger('api').critical(f'delete_rule({rid}) FAILED: {e}\n{traceback.format_exc()}')
        raise
    _audit('subscription_delete', {'id': rid})
    return jsonify({'code': 0})


@bp_subscriptions.route('/<int:rid>/toggle', methods=['POST'])
@require_auth
def toggle_subscription(rid: int):
    """Toggle enabled/disabled."""
    from src.models.subscription import get_rule, update_rule
    rule = get_rule(rid)
    if not rule:
        return jsonify({'code': 40400}), 404
    if not rule.get('enabled'):
        guard = _initial_collection_guard()
        if guard:
            return jsonify({'code': 409, 'message': guard}), 409
    update_rule(rid, enabled=0 if rule.get('enabled') else 1)
    new_status = not rule.get('enabled')
    _audit('subscription_toggle', {'id': rid, 'enabled': new_status})
    return jsonify({'code': 0, 'data': {'enabled': new_status}})

# ── History ───────────────────────────────────────────────

bp_history = Blueprint('history', __name__, url_prefix='/api/history')

@bp_history.route('', methods=['GET'])
@require_auth
def get_history():
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 20, type=int)
    days = request.args.get('days', type=int)
    product = request.args.get('product')
    customer_id = request.args.get('customer_id', type=int)
    rule_id = request.args.get('rule_id', type=int)
    from src.models.subscription import get_history as gh
    rows, total = gh(page, limit, product, customer_id, days=days, rule_id=rule_id)
    return jsonify({'code': 0, 'data': {'items': [dict(r) for r in rows], 'total': total, 'page': page}})

@bp_history.route('', methods=['DELETE'])
@require_auth
def clear_history():
    """Clear push history. Query: ?days=N to keep last N days."""
    days = request.args.get('days', type=int)
    from src.models.subscription import clear_history as ch
    deleted = ch(older_than_days=days)
    _audit('history_clear', {'days': days, 'deleted': deleted})
    msg = f'已清空最近{days}天之前的 {deleted} 条推送记录' if days else f'已清空全部 {deleted} 条推送记录'
    return jsonify({'code': 0, 'message': msg, 'data': {'deleted': deleted}})

@bp_history.route('/queue/<int:queue_id>/retry', methods=['POST'])
@require_auth
def retry_delivery_queue(queue_id: int):
    """把重试耗尽/无可用渠道的延迟队列项重新入队（由 5 分钟队列任务接管）。"""
    from src.models.subscription import reset_delivery_for_retry
    row = reset_delivery_for_retry(queue_id)
    if not row:
        return jsonify({'code': 40400, 'message': '队列项不存在或不可重试'}), 404
    _audit('delivery_retry', {'queue_id': queue_id})
    return jsonify({'code': 0, 'message': '已重新入队，稍后自动重试',
                    'data': {'id': queue_id}})


@bp_history.route('/<int:sid>/resend', methods=['POST'])
@require_auth
def resend(sid: int):
    from src.models.snapshot import get_snapshot
    snap = get_snapshot(sid)
    if not snap:
        return jsonify({'code': 40400}), 404
    # For resend, we just trigger notification for all rules
    from src.notifiers.router import route_notifications
    from src.models.subscription import get_enabled_rules
    rules = get_enabled_rules()
    summaries = []
    for rule in rules:
        # 手动补推不计入下一轮采集的推送汇总;汇总模式规则也必须当场发,
        # 否则只是再入队一次(本期已发过就永远发不出去)。
        # ignore_dedup: 手动重推是用户显式要求再发一份,不能被 delivery_log 去重拦掉。
        res = route_notifications(sid, rule['id'], accumulate=False,
                                  force_immediate=True, ignore_dedup=True)
        if isinstance(res, dict):
            summaries.append(res)

    sent = sum(int(r.get('sent') or 0) for r in summaries)
    failed = sum(int(r.get('failed') or 0) for r in summaries)
    skipped = sum(int(r.get('skipped') or 0) for r in summaries)
    first_error = ''
    for r in summaries:
        errs = r.get('errors') or []
        if errs:
            first_error = str(errs[0])[:100]
            break

    if sent and not failed:
        message = f'已重新推送（成功 {sent} 条）'
    elif sent:
        message = f'已重新推送：成功 {sent} 条，失败 {failed} 条'
        if first_error:
            message += f'（{first_error}）'
    elif failed:
        message = f'推送失败：{failed} 条'
        if first_error:
            message += f'（{first_error}）'
    elif summaries and all(r.get('no_channels') for r in summaries):
        message = '未发送：规则没有绑定可用渠道'
    elif not rules:
        message = '未发送：没有启用的订阅规则'
    else:
        message = '未发送：没有可用渠道或规则处于维护模式'

    ok = failed == 0
    return jsonify({'code': 0 if ok else 50001, 'message': message,
                    'data': {'sent': sent, 'failed': failed, 'skipped': skipped}})


@bp_history.route('/<int:sid>/resend-targeted', methods=['POST'])
@require_auth
def resend_targeted(sid: int):
    """Re-push a snapshot to a specific customer and channel.

    Body: {"channel_id": 1, "customer_id": 3}
    """
    data = request.get_json() or {}
    channel_id = data.get('channel_id', 0)
    customer_id = data.get('customer_id')

    if not channel_id:
        return jsonify({'code': 40001, 'message': '缺少渠道ID'}), 400

    from src.models.snapshot import get_snapshot
    from src.models.channel import get_by_id
    from src.notifiers.base import NotificationMessage

    snap = get_snapshot(sid)
    if not snap:
        return jsonify({'code': 40400, 'message': '快照不存在'}), 404

    channel = get_by_id(channel_id)
    if not channel:
        # 渠道 ID 在历史记录里但渠道已删除/不存在 → 提示用户具体信息
        # (推送历史行保留 channel_name/channel_type,但 channels 表行已不在)
        return jsonify({'code': 40400, 'message': f'渠道不存在(ID={channel_id}),可能已被删除'}), 404
    if not channel.get('is_active'):
        return jsonify({'code': 40001, 'message': f'渠道已停用({channel.get("name", channel_id)}),无法推送'}), 400

    # 客户校验: customer_id 有值时,customers 表必须存在
    # 场景: customer.py:delete 不再 UPDATE delivery_log,所以 customer_id 可能指向已删客户
    # 这种孤儿状态重推要拒 (收件人无意义,前端 channel_name 拼接的客户名是历史快照)
    if customer_id:
        from src.models.customer import get_by_id as _get_cust
        if not _get_cust(customer_id):
            return jsonify({'code': 40400, 'message': f'客户不存在(ID={customer_id}),可能已被删除'}), 404

    # ── 构建 relay_config（复用手动推送的配置）──
    # 先复制渠道配置
    relay_config = dict(channel['config'])

    # ── 确定收件人 (按历史 recipient,不再查 customers/rule) ──
    # 用户原话: "重推不就是历史推送重推吗,本来就是根据之前推送的收件人去推送"
    # 历史 recipient 写在 delivery_log.recipient,发送时直接拿这个当 to_list
    # 不再走 customers.email / rule.customer_emails / smtp_user fallback 那套
    from src.models.database import query as _q
    old_log = _q(
        "SELECT recipient, customer_id, sender FROM delivery_log "
        "WHERE snapshot_id = ? AND channel_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (sid, channel_id)
    )
    if old_log and old_log[0].get('recipient'):
        # 历史 recipient 是逗号拼接的邮箱串,按邮箱 split
        relay_config['to_list'] = [e.strip() for e in old_log[0]['recipient'].split(',') if e.strip()]
    # else: 机器人渠道 recipient 本来就是空,或 channel_id=NULL 的孤儿 log → 不设 to_list,让 notifier 自己处理
    # email 渠道兜底:无收件人时 notifier 内部会用 smtp_user (email.py:91),不再前端额外处理

    # 附件大小限制: 仅读 customers.attachment_max_mb (重推语义:邮箱/收件人用历史,但附件大小是发送配置)
    # 客户已删 → 拿不到 → 不设 (用渠道默认)
    if customer_id:
        try:
            from src.models.customer import get_by_id as _get_cust
            _cust = _get_cust(customer_id)
            if _cust and _cust.get('attachment_max_mb', 0) > 0:
                relay_config['attachment_max_mb'] = str(_cust['attachment_max_mb'])
        except Exception:
            pass

    # 注入渠道和客户 ID（用于限流和日志）
    relay_config['_channel_id'] = channel_id
    relay_config['_customer_id'] = customer_id or 0

    # 获取邮件速率限制配置
    from src.notifiers.router import _get_email_rate_settings
    limits = _get_email_rate_settings()
    relay_config['_cust_hourly_limit'] = limits['cust_hourly']
    relay_config['_cust_daily_limit'] = limits['cust_daily']
    relay_config['_global_hourly_limit'] = limits['global_hourly']
    relay_config['_global_daily_limit'] = limits['global_daily']

    # ── 构造消息 ──
    # 标题前缀标记「重推至客户」: 旧版从 customers 表查 name,新版不查 customers (按用户要求纯走历史 recipient)
    # channel_name 已自动拼接客户名,推送历史展示够用;这里不再加 title 前缀
    # 2026-08-08: 接受前端传来的 user_chain(从 r._chain 取,content_source 派生),
    # 避免 URL-only path_id 反查第一条的固有限制(8703 推送 WAF 元数据)。
    user_chain = (data.get('user_chain') or []) if isinstance(data := request.get_json(silent=True) or {}, dict) else []
    message = NotificationMessage.from_snapshot(snap, user_chain=user_chain)

    # ── 发送 ──
    from src.notifiers.router import NOTIFIERS
    notifier = NOTIFIERS.get(channel['type'])
    if not notifier:
        return jsonify({'code': 40001, 'message': f'不支持的渠道类型: {channel["type"]}'}), 400

    # 使用 relay_config 发送（包含收件人信息）
    result = notifier.send(message, relay_config)

    # 还原 email 渠道实际发送时的收件人列表 (只用历史 to_list,不再合并 rule_emails)
    final_to_list = list(relay_config.get('to_list') or [])
    recipient = ','.join(final_to_list)

    # 写入投递日志（customer_id 已经正确传入，不需要改）
    try:
        from src.models.subscription import log_delivery
        log_delivery(
            snapshot_id=sid,
            channel_id=channel_id,
            channel_type=channel['type'],
            channel_name=channel.get('name', channel['type']),
            customer_id=customer_id,
            status='sent' if result.success else 'failed',
            error=result.error_message,
            sender=getattr(result, 'sender', '') or '',
            recipient=recipient,
            attachment_status=getattr(result, 'attachment_status', '') or '',
            attachment_size=getattr(result, 'attachment_size', 0) or 0,
        )
    except Exception as e:
        import logging
        logging.getLogger('monitor.subscription').warning(f'log_delivery failed (不影响推送): {e}')

    return jsonify({
        'code': 0 if result.success else 50001,
        'data': {
            'success': result.success,
            'error': result.error_message,
            'attachment_status': getattr(result, 'attachment_status', '') or '',
            'attachment_size': getattr(result, 'attachment_size', 0) or 0,
        },
        'message': '已推送' if result.success else f'推送失败: {result.error_message}',
    })


# ── Push by mode (customer/channel/manual_email) ──────────────

@bp_history.route('/<int:sid>/push', methods=['POST'])
@require_auth
def push_by_mode(sid: int):
    """Push a snapshot to a customer, channel, or manually entered email.

    Body: {"mode": "customer"|"channel"|"manual_email", "target_id": <id>,
           "email": "a@b.com,c@d.com"}  (email only for manual_email mode)

    Rate limit: max 5 pushes per key (email or channel) per 1-minute window.
    Exceeding triggers a 10-minute ban on that key.
    """
    data = request.get_json() or {}
    mode = data.get('mode', '')
    target_id = data.get('target_id', 0)
    manual_emails = data.get('email', '')
    # 2026-08-08: 接受前端传来的 user_chain(content_source 派生),
    # 避免 URL-only path_id 反查第一条的固有限制。
    user_chain = data.get('user_chain') or []
    # Issue #3: manual_email mode can pick which SMTP channel to send through.
    # Optional — when omitted, falls back to the first active email channel.
    manual_channel_id = int(data.get('channel_id') or 0)

    from src.notifiers.router import _is_maintenance_mode
    if _is_maintenance_mode():
        return jsonify({'code': 40001, 'message': '维护模式已开启,所有推送已静默'}), 400

    if mode not in ('customer', 'channel', 'manual_email'):
        return jsonify({'code': 40001, 'message': f'不支持的推送模式: {mode}'}), 400

    from src.models.snapshot import get_snapshot
    from src.notifiers.router import NOTIFIERS
    from src.notifiers.base import NotificationMessage
    from src.models.subscription import log_delivery
    from src.models.channel import get_by_id, list_active
    from src.core.rate_limiter import check, record

    snap = get_snapshot(sid)
    if not snap:
        return jsonify({'code': 40400, 'message': '快照不存在'}), 404

    message = NotificationMessage.from_snapshot(snap, user_chain=user_chain)
    results = []

    # ── Resolve target emails and rate-limit keys ──────────────
    targets = []  # list of (rate_key, channel_config, to_emails, label)

    if mode == 'channel':
        if not target_id:
            return jsonify({'code': 40001, 'message': '缺少渠道ID'}), 400
        ch = get_by_id(target_id)
        if not ch:
            return jsonify({'code': 40400, 'message': '渠道不存在'}), 404
        if not ch.get('is_active'):
            return jsonify({'code': 40001, 'message': '渠道已停用'}), 400
        notifier = NOTIFIERS.get(ch['type'])
        if not notifier:
            return jsonify({'code': 40001, 'message': f'不支持的渠道类型: {ch["type"]}'}), 400
        # Rate-limit key: channel ID
        rate_key = f'ch:{target_id}'
        targets.append((rate_key, ch, notifier, ch.get('name', ch['type'])))

    elif mode == 'customer':
        logger.info('[DEBUG] 进入 customer 推送分支')
        if not target_id:
            return jsonify({'code': 40001, 'message': '缺少客户ID'}), 400
        from src.models.customer import get_by_id as get_cust
        cust = get_cust(target_id)
        if not cust:
            return jsonify({'code': 40400, 'message': '客户不存在'}), 404
        cust_email = (cust.get('email') or '').strip()
        if not cust_email:
            return jsonify({'code': 40001, 'message': '该客户未设置邮箱，无法推送'}), 400
        # Find an active email channel to relay through
        email_ch = None
        for ch in list_active():
            if ch['type'] == 'email':
                email_ch = ch
                break
        if not email_ch:
            return jsonify({'code': 40001, 'message': '没有可用的邮件渠道，请先在通知渠道中配置邮箱'}), 400

        # Build relay config: use channel's SMTP but override to_list
        relay_config = dict(email_ch['config'])
        relay_config['to_list'] = [cust_email]
        relay_config['name'] = f'{email_ch.get("name", "email")} → {cust.get("name", cust_email)}'
        relay_config['_channel_id'] = email_ch['id']
        relay_config['_customer_id'] = target_id
        relay_config['_email_hourly_limit'] = email_ch.get('email_hourly_limit', 0)
        relay_config['_email_daily_limit'] = email_ch.get('email_daily_limit', 0)
        cust_attach_mb = cust.get('attachment_max_mb', 0)
        if cust_attach_mb > 0:
            relay_config['attachment_max_mb'] = str(cust_attach_mb)
            logger.info(f'[INFO] set attachment_max_mb to {cust_attach_mb} for customer {target_id}')
        # Inject global/customer limits from system_settings
        from src.notifiers.router import _get_email_rate_settings
        limits = _get_email_rate_settings()
        relay_config['_cust_hourly_limit'] = limits['cust_hourly']
        relay_config['_cust_daily_limit'] = limits['cust_daily']
        relay_config['_global_hourly_limit'] = limits['global_hourly']
        relay_config['_global_daily_limit'] = limits['global_daily']
        rate_key = cust_email
        targets.append((rate_key, email_ch, NOTIFIERS['email'], relay_config.get('name', '')))

    elif mode == 'manual_email':
        if not manual_emails.strip():
            return jsonify({'code': 40001, 'message': '请输入邮箱地址'}), 400
        # Issue #3: honor the SMTP channel the user picked (or fall back to first active)
        email_ch = None
        if manual_channel_id:
            email_ch = get_by_id(manual_channel_id)
            if not email_ch or email_ch.get('type') != 'email':
                return jsonify({'code': 40001, 'message': '所选 SMTP 渠道无效'}), 400
            if not email_ch.get('is_active'):
                return jsonify({'code': 40001, 'message': '所选 SMTP 渠道已停用'}), 400
        else:
            for ch in list_active():
                if ch['type'] == 'email':
                    email_ch = ch
                    break
        if not email_ch:
            return jsonify({'code': 40001, 'message': '没有可用的邮件渠道，请先在通知渠道中配置邮箱'}), 400

        emails = [e.strip() for e in manual_emails.split(',') if e.strip()]
        if not emails:
            return jsonify({'code': 40001, 'message': '请输入有效的邮箱地址'}), 400

        # Validate basic email format
        import re
        email_re = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
        invalid = [e for e in emails if not email_re.match(e)]
        if invalid:
            return jsonify({'code': 40001, 'message': f'邮箱格式无效: {", ".join(invalid)}'}), 400

        relay_config = dict(email_ch['config'])
        relay_config['to_list'] = emails
        relay_config['name'] = f'{email_ch.get("name", "email")} → 手动'
        relay_config['_channel_id'] = email_ch['id']
        relay_config['_customer_id'] = 0
        relay_config['_email_hourly_limit'] = email_ch.get('email_hourly_limit', 0)
        relay_config['_email_daily_limit'] = email_ch.get('email_daily_limit', 0)
        # Inject global limits from system_settings
        from src.notifiers.router import _get_email_rate_settings
        limits = _get_email_rate_settings()
        relay_config['_cust_hourly_limit'] = limits['cust_hourly']
        relay_config['_cust_daily_limit'] = limits['cust_daily']
        relay_config['_global_hourly_limit'] = limits['global_hourly']
        relay_config['_global_daily_limit'] = limits['global_daily']
        rate_key = emails[0] if len(emails) == 1 else f'manual:{",".join(sorted(emails))}'
        targets.append((rate_key, email_ch, NOTIFIERS['email'], relay_config.get('name', '')))

    # ── Rate limit check ───────────────────────────────────────
    for rate_key, ch, notifier, label in targets:
        allowed, err_msg, retry_after = check(rate_key)
        if not allowed:
            return jsonify({
                'code': 42900,
                'message': err_msg,
                'data': {'retry_after': retry_after}
            }), 429

    # ── Execute pushes ─────────────────────────────────────────
    for rate_key, ch, notifier, label in targets:
        if mode == 'channel':
            ch_cfg = dict(ch['config'])
            ch_cfg['_channel_id'] = ch['id']
            ch_cfg['_customer_id'] = 0
            ch_cfg['_email_hourly_limit'] = ch.get('email_hourly_limit', 0)
            ch_cfg['_email_daily_limit'] = ch.get('email_daily_limit', 0)
            # Inject global/customer limits from system_settings
            from src.notifiers.router import _get_email_rate_settings
            limits = _get_email_rate_settings()
            ch_cfg['_cust_hourly_limit'] = limits['cust_hourly']
            ch_cfg['_cust_daily_limit'] = limits['cust_daily']
            ch_cfg['_global_hourly_limit'] = limits['global_hourly']
            ch_cfg['_global_daily_limit'] = limits['global_daily']
            # Issue #4: capture SMTP trace for email channels so the user
            # can see exactly what happened during this push.
            log_path = None
            if ch['type'] == 'email':
                from src.notifiers.email import PushLogWriter
                log_path = f'/tmp/email_push_{ch["id"]}.log'
                ch_cfg['_test_log_writer'] = PushLogWriter(ch['id'], label, log_path)
                # "按渠道发送" 邮件渠道:收件人为 SMTP 用户自己(测试链路用)
                # 渠道 config 里现在没有 to_list(已迁移),如不存在则 fallback
                if not ch_cfg.get('to_list'):
                    smtp_user = ch_cfg.get('smtp_user') or ''
                    if smtp_user:
                        ch_cfg['to_list'] = [smtp_user]
            result = notifier.send(message, ch_cfg)
            results.append({
                'channel': label,
                'success': result.success,
                'error': result.error_message,
                'log_path': log_path if (ch['type'] == 'email') else None,
                'attachment_status': getattr(result, 'attachment_status', '') or '',
                'attachment_size': getattr(result, 'attachment_size', 0) or 0,
            })
            log_delivery(
                snapshot_id=sid, channel_id=ch['id'],
                channel_type=ch['type'], channel_name=label,
                status='sent' if result.success else 'failed',
                error=result.error_message,
                attachment_status=getattr(result, 'attachment_status', '') or '',
                attachment_size=getattr(result, 'attachment_size', 0) or 0,
            )
        else:
            # customer / manual_email: use relay config
            log_path = None
            if email_ch.get('type') == 'email':
                from src.notifiers.email import PushLogWriter
                log_path = f'/tmp/email_push_{email_ch["id"]}.log'
                relay_config['_test_log_writer'] = PushLogWriter(
                    email_ch['id'],
                    relay_config.get('name', email_ch.get('name', 'email')),
                    log_path,
                )
            result = notifier.send(message, relay_config)
            results.append({
                'channel': label,
                'success': result.success,
                'error': result.error_message,
                'log_path': log_path,
                'attachment_status': getattr(result, 'attachment_status', '') or '',
                'attachment_size': getattr(result, 'attachment_size', 0) or 0,
            })
            log_delivery(
                snapshot_id=sid, channel_id=ch['id'],
                channel_type='email', channel_name=label,
                customer_id=target_id if mode == 'customer' else None,
                status='sent' if result.success else 'failed',
                error=result.error_message,
                attachment_status=getattr(result, 'attachment_status', '') or '',
                attachment_size=getattr(result, 'attachment_size', 0) or 0,
            )

        # Record rate limit on success or failure (to prevent retry spam)
        record(rate_key)

    if not results:
        return jsonify({'code': 40001, 'message': '没有找到可用的推送目标'}), 400

    success_count = sum(1 for r in results if r['success'])
    return jsonify({
        'code': 0,
        'data': {'results': results, 'total': len(results), 'success': success_count},
        'message': f'已推送到 {success_count}/{len(results)} 个目标',
    })


@bp_history.route('/<int:sid>/email-push', methods=['POST'])
@require_auth
def push_email(sid: int):
    """Unified email push: pick SMTP channel + recipients.

    Body: {"channel_id": <int>, "recipients": ["a@x.com", "b@y.com"]}

    Recipients can be customer emails resolved client-side or any manually
    entered email. Server doesn't care about the source — it just sends one
    email to all listed recipients via the chosen SMTP channel.

    Returns structured results with smtp_channel_name so the frontend can
    show which SMTP server actually handled the push.
    """
    data = request.get_json() or {}
    channel_id = int(data.get('channel_id') or 0)
    recipients = data.get('recipients') or []
    customer_id = data.get('customer_id')
    from src.notifiers.router import _is_maintenance_mode
    if _is_maintenance_mode():
        return jsonify({'code': 40001, 'message': '维护模式已开启,所有推送已静默'}), 400

    if not channel_id:
        return jsonify({'code': 40001, 'message': '请选择 SMTP 渠道'}), 400
    if not recipients or not isinstance(recipients, list) or not all(isinstance(e, str) for e in recipients):
        return jsonify({'code': 40001, 'message': '请提供收件人列表'}), 400

    recipients = [e.strip() for e in recipients if e and e.strip()]
    if not recipients:
        return jsonify({'code': 40001, 'message': '请提供有效的收件人'}), 400

    import re
    email_re = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
    invalid = [e for e in recipients if not email_re.match(e)]
    if invalid:
        return jsonify({'code': 40001, 'message': f'邮箱格式无效: {", ".join(invalid)}'}), 400

    from src.models.snapshot import get_snapshot
    from src.notifiers.router import NOTIFIERS, _get_email_rate_settings
    from src.notifiers.email import PushLogWriter
    from src.models.subscription import log_delivery
    from src.models.channel import get_by_id

    snap = get_snapshot(sid)
    if not snap:
        return jsonify({'code': 40400, 'message': '快照不存在'}), 404

    ch = get_by_id(channel_id)
    if not ch or ch.get('type') != 'email':
        return jsonify({'code': 40001, 'message': '所选 SMTP 渠道无效'}), 400
    if not ch.get('is_active'):
        return jsonify({'code': 40001, 'message': '所选 SMTP 渠道已停用'}), 400

    notifier = NOTIFIERS.get('email')
    if not notifier:
        return jsonify({'code': 40001, 'message': 'email notifier unavailable'}), 400

    from src.notifiers.base import NotificationMessage
    # 2026-08-08: 接受前端传来的 user_chain(content_source 派生)
    _data = request.get_json(silent=True) or {}
    _user_chain = _data.get('user_chain') or []
    message = NotificationMessage.from_snapshot(snap, user_chain=_user_chain)

    # Rate-limit key — single key for the whole send (one email goes to N recipients)
    rate_key = recipients[0] if len(recipients) == 1 else f'manual:{",".join(sorted(recipients))}'

    from src.core.rate_limiter import check, record
    allowed, err_msg, retry_after = check(rate_key)
    if not allowed:
        return jsonify({
            'code': 42900,
            'message': err_msg,
            'data': {'retry_after': retry_after}
        }), 429

    # Build relay config
    relay_config = dict(ch['config'])
    relay_config['to_list'] = recipients
    relay_config['name'] = f"{ch.get('name', 'email')} → {','.join(recipients)}"
    relay_config['_channel_id'] = ch['id']
    relay_config['_customer_id'] = customer_id or 0
    relay_config['_email_hourly_limit'] = ch.get('email_hourly_limit', 0)
    relay_config['_email_daily_limit'] = ch.get('email_daily_limit', 0)

    if customer_id:
        from src.models.customer import get_by_id as get_cust
        cust = get_cust(customer_id)
        if cust:
            cust_attach_mb = cust.get('attachment_max_mb', 0)
            if cust_attach_mb > 0:
                relay_config['attachment_max_mb'] = str(cust_attach_mb)
                logger.info(f'[DEBUG] push_email: set attachment_max_mb to {cust_attach_mb} for customer {customer_id}')
    limits = _get_email_rate_settings()
    relay_config['_cust_hourly_limit'] = limits['cust_hourly']
    relay_config['_cust_daily_limit'] = limits['cust_daily']
    relay_config['_global_hourly_limit'] = limits['global_hourly']
    relay_config['_global_daily_limit'] = limits['global_daily']

    # Inject SMTP trace writer
    log_path = f'/tmp/email_push_{ch["id"]}.log'
    relay_config['_test_log_writer'] = PushLogWriter(
        ch['id'], relay_config.get('name', ch.get('name', 'email')), log_path,
    )

    result = notifier.send(message, relay_config)

    # Log delivery (one row per push, regardless of recipient count)
    # channel_name 只存渠道名(不带邮箱),收件人单独存 recipient 列 — 避免前端两列重复
    # sender 存 SMTP 发件邮箱(从 result.sender 读,email.py 已填)
    log_delivery(
        snapshot_id=sid,
        channel_id=ch['id'],
        channel_type='email',
        channel_name=ch.get('name', 'email'),
        customer_id=customer_id or 0,
        status='sent' if result.success else 'failed',
        error=result.error_message,
        recipient=','.join(recipients),
        sender=getattr(result, 'sender', '') or '',
        attachment_status=getattr(result, 'attachment_status', '') or '',
        attachment_size=getattr(result, 'attachment_size', 0) or 0,
    )
    record(rate_key)

    results = [{
        'channel': ch.get('name', 'email'),
        'smtp_channel_name': ch.get('name', 'email'),
        'smtp_host': (ch.get('config') or {}).get('smtp_host', ''),
        'recipients': recipients,
        'success': result.success,
        'error': result.error_message,
        'log_path': log_path,
        'attachment_status': getattr(result, 'attachment_status', '') or '',
        'attachment_size': getattr(result, 'attachment_size', 0) or 0,
    }]

    return jsonify({
        'code': 0 if result.success else 50001,
        'data': {
            'results': results,
            'total': 1,
            'success': 1 if result.success else 0,
            'smtp_channel_name': ch.get('name', 'email'),
        },
        'message': '已发送' if result.success else f'发送失败: {result.error_message}',
    })


# ── Options API (dynamic dropdowns) ──────────────────────────

bp_options = Blueprint('options', __name__, url_prefix='/api/options')


@bp_options.route('/products', methods=['GET'])
@require_auth
def get_products():
    """Get list of monitored products from content_sources."""
    from src.models.database import query
    rows = query("SELECT name FROM content_sources WHERE is_active=1 ORDER BY name")
    products = [r['name'] for r in rows]
    if not products:
        products = ['WEB应用防护系统(WAF)', '网络入侵防护系统(IPS)', '网络入侵检测系统(IDS)', '远程安全评估系统(RSAS)', '下一代防火墙(NF/SG)', '绿盟综合威胁探针(UTS)']
    return jsonify({'code': 0, 'data': products})


@bp_options.route('/products/all', methods=['GET'])
@require_auth
def get_all_products():
    """Get all products with is_active status for management page."""
    from src.models.database import query
    rows = query("""
        SELECT id, name, display_name, source_type, category,
               is_active, health_status, last_collected_at, created_at
        FROM content_sources
        ORDER BY is_active DESC, name ASC
    """)
    return jsonify({'code': 0, 'data': [dict(r) for r in rows]})


@bp_options.route('/products/<int:product_id>', methods=['PATCH'])
@require_auth
def update_product(product_id):
    """Update a single product (enable/disable)."""
    from src.models.database import query, execute
    product = query("SELECT id FROM content_sources WHERE id=?", (product_id,))
    if not product:
        return jsonify({'code': 40400, 'message': '产品不存在'}), 404
    body = request.get_json() or {}
    if 'is_active' in body:
        execute("UPDATE content_sources SET is_active=? WHERE id=?", (int(bool(body['is_active'])), product_id))
    return jsonify({'code': 0, 'message': '更新成功'})


@bp_options.route('/products/batch', methods=['POST'])
@require_auth
def batch_update_products():
    """Batch enable/disable products. Body: {ids: [1,2,3], action: 'enable'|'disable'}"""
    from src.models.database import query, execute
    body = request.get_json() or {}
    ids = body.get('ids', [])
    action = body.get('action', '')
    if not ids:
        return jsonify({'code': 40000, 'message': '未指定产品'}), 400
    if action not in ('enable', 'disable'):
        return jsonify({'code': 40000, 'message': 'action 必须是 enable 或 disable'}), 400
    is_active = 1 if action == 'enable' else 0
    placeholders = ','.join('?' * len(ids))
    execute(f"UPDATE content_sources SET is_active={is_active} WHERE id IN ({placeholders})", tuple(ids))
    return jsonify({'code': 0, 'message': f'已{action} {len(ids)} 个产品'})


@bp_options.route('/versions', methods=['GET'])
@require_auth
def get_versions():
    """Get versions for a product from snapshots."""
    product = request.args.get('product', '')
    from src.models.database import query
    if product:
        rows = query(
            "SELECT DISTINCT version_branch FROM snapshots WHERE product_name=? AND status='active' ORDER BY version_branch",
            (product,))
    else:
        rows = query("SELECT DISTINCT product_name, version_branch FROM snapshots WHERE status='active' ORDER BY product_name, version_branch")
    versions = [r['version_branch'] for r in rows]
    return jsonify({'code': 0, 'data': versions})


@bp_options.route('/package-types', methods=['GET'])
@require_auth
def get_package_types():
    """Get package types from snapshots."""
    product = request.args.get('product', '')
    version = request.args.get('version', '')
    from src.models.database import query
    conditions = ["status='active'"]
    params = []
    if product:
        conditions.append("product_name=?")
        params.append(product)
    if version:
        conditions.append("version_branch=?")
        params.append(version)
    sql = f"SELECT DISTINCT package_type FROM snapshots WHERE {' AND '.join(conditions)} ORDER BY package_type"
    rows = query(sql, tuple(params))
    types = [r['package_type'] for r in rows]
    if not types:
        types = ['sys', 'rule', 'nti', 'av', 'url', 'special']
    return jsonify({'code': 0, 'data': types})


# ── Latest Snapshots (data page display) ─────────────────────

bp_latest = Blueprint('latest', __name__, url_prefix='/api/latest')

# 2.4MB payload rebuilt on every data-page visit; invalidated by the DB file
# stamp, so any collection/push/status write naturally refreshes it.
_latest_snapshots_cache = DBStampCache()


@bp_latest.route('/online-packages', methods=['GET'])
@require_auth
def online_packages():
    """在线读取：直接抓取绿盟站点已发现的列表页，返回全部升级包信息（不写库）。

    Query: source_id 必填；chain 可选（JSON 数组，按选中节点 chain 前缀过滤路径）。
    返回字段：名称 file_name / 版本 version / MD5 / 大小 size / 描述 description /
    发布时间 published_at / 包类型 package_type / 列表页 url。
    """
    import json as _json
    from src.models.database import query as db_query
    from src.models.user_session import get_active_sessions
    from src.collectors.nsfocus import NsfocusCollector

    source_id = request.args.get('source_id', type=int)
    if not source_id:
        return jsonify({'code': 1, 'message': '缺少 source_id'}), 400
    chain_prefix = None
    chain_raw = request.args.get('chain', '')
    if chain_raw:
        try:
            arr = _json.loads(chain_raw)
            if isinstance(arr, list) and arr:
                chain_prefix = [str(s) for s in arr]
        except Exception:
            chain_prefix = None

    sessions = get_active_sessions() or []
    cookie = None
    for s in sessions:
        if s.get('purpose') == 'collect':
            cookie = s['cookie_value']
            break
    if not cookie and sessions:
        cookie = sessions[0]['cookie_value']
    if not cookie:
        return jsonify({'code': 1, 'message': '没有可用的绿盟站点会话，请先在会话管理中登录站点'})

    collector = NsfocusCollector()
    collector._set_cookie(cookie)
    result = collector.fetch_online_items(source_id, chain_prefix)
    items = []
    for ti in result.get('items', []):
        items.append({
            'file_name': ti.file_name,
            'version': ti.package_version or ti.version_branch or '',
            'md5': ti.md5_hash or '',
            'size': ti.file_size or 0,
            'description': ti.description_raw or '',
            'published_at': ti.published_at or '',
            'package_type': ti.package_type or '',
            'url': ti.source_url or '',
            'download_id': ti.download_id or 0,
        })
    return jsonify({'code': 0, 'data': {
        'product': result.get('product', ''),
        'items': items,
        'errors': result.get('errors', []),
        'cached_pages': result.get('cached_pages', 0),
    }})


def _latest_json_response(body, stamp):
    resp = current_app.response_class(body, content_type='application/json; charset=utf-8')
    etag = DBStampCache.etag(stamp)
    if etag:
        resp.set_etag(etag)
        # Store the body, but always revalidate: the stamp ETag changes on any
        # write, so a 304 is only returned while the data is truly unchanged.
        resp.headers['Cache-Control'] = 'private, no-cache'
    return resp


@bp_latest.route('/snapshots', methods=['GET'])
@require_auth
def get_latest_snapshots():
    """Get latest snapshots grouped by source (product).

    Returns dict keyed by source_id, each containing:
      - name, is_active, package_type (paths for tree building)
      - snapshots list (only is_active=true sources, all snapshots kept in DB)
    """
    import json as _json
    from src.models import database as _db
    from src.models.database import query
    from src.models.snapshot import list_sources

    stamp = DBStampCache.stamp(_db.DB_PATH)
    etag = DBStampCache.etag(stamp)
    if etag:
        # Flask-Compress appends "<algo>" to ETags of compressed responses, so a
        # browser that cached gzip sends back "…:gzip". Match both variants and
        # answer 304 here — otherwise the full body is recompressed just to be
        # discarded by Flask-Compress's own conditional check.
        for candidate in (etag, etag + ':gzip'):
            if request.if_none_match.contains(candidate):
                resp = current_app.response_class(status=304)
                resp.set_etag(candidate)
                resp.headers['Cache-Control'] = 'private, no-cache'
                return resp
    cached = _latest_snapshots_cache.get(stamp)
    if cached is not None:
        return _latest_json_response(cached, stamp)

    # 一次返回所有状态(active/superseded/withdrawn),前端按 status 给最新包/撤回/替代打 badge
    status_filter = "status IN ('active', 'superseded', 'withdrawn')"

    # Get all active sources with their package_type paths
    sources = list_sources('nsfocus')
    # Leaf-only icon hints (超期/疑似停更/未采到数据) keyed by (source_id, full_url).
    # Only confirmed package_type paths are rendered by the tree, so prefer that.
    # 升级包超期检测默认关闭：关闭时不返回任何超期/停更提示，避免残留旧状态误导。
    from src.core import release_watch as _release_watch
    from src.core.scheduler import _get_setting as _scheduler_setting
    if _scheduler_setting('release_watch_enabled', '0') == '1':
        _leaf_hints = _release_watch.build_leaf_hints(sources, prefer_discovered=False)
    else:
        _leaf_hints = {}
    # Build source metadata map
    source_map = {}
    for s in sources:
        if not s.get('is_active'):
            continue
        pt = s.get('package_type', '')
        if isinstance(pt, str) and pt:
            try:
                pt = _json.loads(pt)
            except Exception:
                pt = None
        else:
            pt = None
        final_pt = pt or {'types': [], 'paths': [], 'modes': {}}
        # Attach two path_ids to each path so the frontend can distinguish
        # multi-chain shared URLs without breaking URL dedup at the DB layer:
        #   path_id        = MD5(full_url)[:12]       (URL-only, matches DB)
        #   path_id_chain  = MD5(full_url + JSON(chain))[:12]  (chain-aware)
        # The frontend uses path_id_chain to filter/group snaps to the
        # specific chain leaf the user clicked; path_id stays as the URL-
        # level identity for any code that still needs the URL-only key.
        #
        # path_id_chain is computed once here (server-side, from chain
        # in content_sources.package_type.paths[]) and is stable —
        # content_sources paths are user-managed, not vendor-controlled,
        # so the chain text here doesn't drift like vendor chain labels.
        import hashlib as _hashlib
        import json as _json
        _base = get_base_url()
        for _p in final_pt.get('paths', []) or []:
            _u = _p.get('url') or ''
            if not _u:
                continue
            _full = _u if _u.startswith('http') else (_base + _u if _u.startswith('/') else _base + '/' + _u)
            _p['path_id'] = _hashlib.md5(_full.encode()).hexdigest()[:12]
            # Chain-aware id: include chain in the hash so two paths
            # sharing the same URL get different path_id_chain values.
            _chain = _p.get('chain') or []
            _chain_key = _json.dumps(_chain, ensure_ascii=False, sort_keys=True)
            _p['path_id_chain'] = _hashlib.md5((_full + _chain_key).encode()).hexdigest()[:12]
            _hint = _leaf_hints.get((int(s['id']), _full))
            if _hint:
                _p['hint'] = _hint
        source_map[s['id']] = {
            'id': s['id'],
            'name': s['name'],
            'entry_url': (lambda u: u[len(_base):] if u.startswith(_base) else u)(s.get('entry_url') or ''),
            'display_name': s.get('display_name') or s['name'],
            'is_active': bool(s.get('is_active')),
            'package_type': final_pt,
            'last_collected_at': s.get('last_collected_at'),
            'snapshots': [],
        }

    if not source_map:
        body = current_app.json.dumps(
            {'code': 0, 'data': {}}, ensure_ascii=False, separators=(',', ':')
        ) + '\n'
        _latest_snapshots_cache.put(stamp, body)
        return _latest_json_response(body, stamp)

    # Get all snapshots for active sources, with last delivery time
    source_ids = list(source_map.keys())
    placeholders = ','.join(['?'] * len(source_ids))
    rows = query(
        f"""SELECT s.*, dl.last_sent
           FROM snapshots s
           LEFT JOIN (
               SELECT snapshot_id, MAX(sent_at) AS last_sent
               FROM delivery_log
               WHERE delivery_status = 'sent'
               GROUP BY snapshot_id
           ) dl ON dl.snapshot_id = s.id
           WHERE s.source_id IN ({placeholders}) AND {status_filter}
           ORDER BY s.source_id, s.last_seen_at DESC""",
        tuple(source_ids)
    )

    for r in rows:
        sid = r['source_id']
        if sid in source_map:
            rec = dict(r)
            rec['last_delivered_at'] = r.get('last_sent') or None
            # Strip heavy detail-only fields from list response
            # description_raw kept on backend only; data page search calls
            # dedicated /api/data/search endpoint to avoid 2.4MB payload on
            # /latest/snapshots list response.
            rec.pop('description_raw', None)
            rec.pop('md5_hash', None)
            rec.pop('page_hash', None)
            rec.pop('description_parsed', None)
            rec.pop('min_sys_version', None)
            rec.pop('restart_required', None)
            rec.pop('prev_page_hash', None)
            rec.pop('rollback_confirmed_at', None)
            rec.pop('rollback_cycles', None)
            rec.pop('product_name', None)
            rec.pop('source_id', None)  # grouping key already in source_map
            # Keep path_id in response — needed by frontend dataBuildFeed to group
            # rows by (path_id = MD5(url + chain)) so multi-chain shared URLs
            # show as separate rows instead of collapsing into N "same files".
            # rec.pop('path_id', None)
            rec.pop('file_size', None)
            del rec['last_sent']
            # Normalize source_url to path only (strip 站点基础地址 prefix) for tree matching
            src_url = rec.get('source_url') or ''
            _base = get_base_url()
            if src_url.startswith(_base):
                rec['source_url'] = src_url[len(_base):]
            source_map[sid]['snapshots'].append(rec)

    # ensure_ascii=False + compact: ~16% smaller raw body (2.4MB → 2.0MB) and
    # less client parse work; JSON is UTF-8 per RFC 8259.
    body = current_app.json.dumps(
        {'code': 0, 'data': source_map}, ensure_ascii=False, separators=(',', ':')
    ) + '\n'
    _latest_snapshots_cache.put(stamp, body)
    return _latest_json_response(body, stamp)


# ── Snapshot Search (dedicated endpoint for full-text incl. description) ──
# Used by data page search box. Runs LIKE on description_raw (full text, no
# truncation) so users can match CVE / 漏洞 / 规则号 keywords regardless of
# where they appear in the description. Performance: SQLite LIKE on 2.3k
# description rows averages ~14ms (measured 2026-08-01).
#
# Query params:
#   q      (required, min 2 chars): search keyword
#   field  (optional, default 'all'): one of
#             description, product_name, version_branch, package_type, file_name, all
#   limit  (optional, default 50, max 200)
ALLOWED_SEARCH_FIELDS = {
    'description', 'product_name', 'version_branch', 'package_type', 'file_name', 'all'
}

@bp_latest.route('/search', methods=['GET'])
@require_auth
def search_snapshots():
    from src.models.database import query
    q = (request.args.get('q') or '').strip()
    field = (request.args.get('field') or 'all').strip()
    limit = min(int(request.args.get('limit') or 50), 200)
    if field not in ALLOWED_SEARCH_FIELDS:
        return jsonify({'code': 1, 'message': f'invalid field: {field}'}), 400
    if not q or len(q) < 2:
        return jsonify({'code': 0, 'data': {'snapshots': [], 'query': q, 'field': field, 'truncated': False}})
    like_q = f'%{q}%'
    if field == 'all':
        # 6 字段全查 (description_raw + 5 个结构字段, 含 package_version)
        # version_branch + package_version 都查是因为 "版本号" 可能是产品线或包版本
        rows = query(
            """SELECT s.id, s.source_id, s.product_name, s.version_branch,
                      s.package_type, s.package_version, s.file_name, s.published_at,
                      s.status, s.urgency, s.source_url
               FROM snapshots s
               WHERE s.description_raw LIKE ?
                  OR s.file_name        LIKE ?
                  OR s.version_branch   LIKE ?
                  OR s.package_version  LIKE ?
                  OR s.package_type     LIKE ?
                  OR s.product_name     LIKE ?
               ORDER BY s.published_at DESC
               LIMIT ?""",
            (like_q, like_q, like_q, like_q, like_q, like_q, limit)
        )
    else:
        # 单字段精确查询
        # 'description' 字段实际列名为 description_raw, 映射到真实列
        # 'version_branch' 字段 OR package_version — 用户搜"版本号"时, 实际意图可能是产品系列 (version_branch) 或包版本号 (package_version)
        if field == 'description':
            actual_col = 'description_raw'
            rows = query(
                f"""SELECT s.id, s.source_id, s.product_name, s.version_branch,
                           s.package_type, s.package_version, s.file_name, s.published_at,
                           s.status, s.urgency, s.source_url
                    FROM snapshots s
                    WHERE s.{actual_col} LIKE ?
                    ORDER BY s.published_at DESC
                    LIMIT ?""",
                (like_q, limit)
            )
        elif field == 'version_branch':
            # 'version_branch' UI 标签是"版本号", 但 SQL 实际列是 package_version (包版本号)
            # version_branch 是产品线名 (如 "网络入侵防护系统 5.6.8"), 不是用户预期的"版本号"
            rows = query(
                """SELECT s.id, s.source_id, s.product_name, s.version_branch,
                          s.package_type, s.package_version, s.file_name, s.published_at,
                          s.status, s.urgency, s.source_url
                 FROM snapshots s
                 WHERE s.package_version LIKE ?
                 ORDER BY s.published_at DESC
                 LIMIT ?""",
                (like_q, limit)
            )
        else:
            actual_col = field
            rows = query(
                f"""SELECT s.id, s.source_id, s.product_name, s.version_branch,
                           s.package_type, s.package_version, s.file_name, s.published_at,
                           s.status, s.urgency, s.source_url
                    FROM snapshots s
                    WHERE s.{actual_col} LIKE ?
                    ORDER BY s.published_at DESC
                    LIMIT ?""",
                (like_q, limit)
            )
    snapshots = []
    # 2026-08-21: 同同一物理文件 + 多 chain 共享 URL 时,后端按 source_url 反查
    # content_sources.package_type.paths[] 的所有 chain,返回前端展开成 N 行。
    # 不参与 search过滤,仅作为附加信息。
    for r in rows:
        rec = dict(r)
        src_url = rec.get('source_url') or ''
        _base = get_base_url()
        if src_url.startswith(_base):
            rec['source_url'] = src_url[len(_base):]
        # 反查该 URL 在 content_sources 里的所有 chain
        rec['chains'] = _lookup_chains_for_url(rec.get('source_id'), src_url)
        snapshots.append(rec)
    return jsonify({'code': 0, 'data': {
        'snapshots': snapshots,
        'query': q,
        'field': field,
        'count': len(snapshots),
        'truncated': len(snapshots) >= limit
    }})


# ── Snapshot Detail ──────────────────────────────────────────────
bp_snap = Blueprint('snap', __name__, url_prefix='/api/snapshot')

@bp_snap.route('/<int:snapshot_id>', methods=['GET'])
@require_auth
def get_snapshot_detail(snapshot_id: int):
    """Get full snapshot detail including description_raw, md5_hash, page_hash."""
    from src.models.snapshot import get_snapshot
    snap = get_snapshot(snapshot_id)
    if not snap:
        return jsonify({'code': 40400, 'message': '快照不存在'}), 404
    # Normalize source_url to path
    src_url = snap.get('source_url') or ''
    _base = get_base_url()
    if src_url.startswith(_base):
        snap['source_url'] = src_url[len(_base):]
    return jsonify({'code': 0, 'data': snap})


bp_settings = Blueprint('settings', __name__, url_prefix='/api/settings')

@bp_settings.route('/scheduler', methods=['GET'])
@require_auth
def get_scheduler():
    from src.core.scheduler import get_status
    from src.models.database import query
    status = get_status()
    # last_run = MAX(last_collected_at) from content_sources（不依赖内存，重启后仍准确）
    last_row = query("SELECT MAX(last_collected_at) as m FROM content_sources WHERE last_collected_at IS NOT NULL")
    status['last_run'] = last_row[0]['m'] if last_row and last_row[0]['m'] else None
    from src.models.snapshot import collection_baseline_ready
    status['collection_baseline_ready'] = collection_baseline_ready(bool(status.get('is_running')))
    return jsonify({'code': 0, 'data': status})


@bp_settings.route('/scheduler/trigger', methods=['POST'])
@require_auth
def trigger_collection():
    from src.core.scheduler import run_now
    import threading
    # Run in background to avoid blocking the request
    result = {'status': 'started'}
    def _run():
        run_now()
    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return jsonify({'code': 0, 'data': result, 'message': '采集任务已触发，请查看日志'})


@bp_settings.route('/cleanup', methods=['POST'])
@require_auth
def trigger_cleanup():
    """手动触发数据库清理（清空 heartbeat_log，清理 30 天前的 audit_log 和 90 天前的 delivery_log）。"""
    from src.core.scheduler import _run_db_cleanup
    import threading
    result = {'status': 'started'}
    def _run():
        _run_db_cleanup()
    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return jsonify({'code': 0, 'data': result, 'message': '数据库清理已在后台执行，请查看日志'})


@bp_settings.route('/attachment-cache/clear', methods=['POST'])
@require_auth
def clear_attachment_cache():
    """清空附件缓存；下次发送会重新下载。"""
    from src.notifiers import attachment_cache
    result = attachment_cache.clear()
    _audit('attachment_cache_clear', result)
    return jsonify({
        'code': 0,
        'data': result,
        'message': f'已清理 {result["removed"]} 个缓存文件，释放 {result["freed"] // 1024}KB',
    })


@bp_settings.route('/config', methods=['GET'])
@require_auth
def get_config():
    """Get all system settings."""
    from src.models.database import query
    rows = query("SELECT key, value FROM system_settings ORDER BY key")
    config = {r['key']: r['value'] for r in rows}
    # 兼容旧版「API 仅限本机 / API 白名单」：未配置新键时按其状态与列表展示
    if 'web_allowlist_enabled' not in config:
        config['web_allowlist_enabled'] = config.get('api_allowlist_enabled', config.get('api_localhost_only', '0'))
    if 'web_allowlist' not in config:
        config['web_allowlist'] = config.get('api_allowlist', '')
    config['current_remote_ip'] = request.remote_addr or ''
    # 站点域名始终返回当前生效值（未配置时展示默认域名 / 环境变量覆盖值）
    config['vendor_base_url'] = get_base_url()
    # 备份参数走钳制后的有效值，未设置时也能展示默认值；总占用按磁盘实时统计
    try:
        from src.core import db_backup
        config['backup_interval_days'] = str(db_backup.get_interval_days())
        config['backup_keep_count'] = str(db_backup.get_keep_count())
        config['backup_total_size'] = str(db_backup.total_size())
    except Exception:
        pass
    # 附件缓存展示：未配置时也返回默认值，占用按磁盘实时统计
    try:
        from src.notifiers import attachment_cache
        cache_cfg = attachment_cache.get_settings()
        cache_stats = attachment_cache.stats()
        config['attachment_cache_enabled'] = '1' if cache_cfg['enabled'] else '0'
        config['attachment_cache_ttl_hours'] = str(cache_cfg['ttl_hours'])
        config['attachment_cache_max_mb'] = str(cache_cfg['max_mb'])
        config['attachment_cache_count'] = str(cache_stats['count'])
        config['attachment_cache_total_size'] = str(cache_stats['bytes'])
        disk = attachment_cache.disk_info()
        config['attachment_cache_free_bytes'] = str(disk['free_bytes'])
        config['attachment_cache_min_free_bytes'] = str(disk['min_free_bytes'])
    except Exception:
        pass
    return jsonify({'code': 0, 'data': config})


@bp_settings.route('/force-stop', methods=['POST'])
@require_auth
def force_stop_and_save():
    """强制停止采集并保存系统配置。"""
    data = dict(request.get_json() or {})
    if 'attachment_max_mb' in data:
        clamped = _clamp_attach_mb(data.get('attachment_max_mb'))
        data['attachment_max_mb'] = str(clamped or 10)
    err = _normalize_vendor_base_payload(data)
    if err:
        return jsonify({'code': 400, 'message': err}), 400
    err = _normalize_web_allowlist_payload(data)
    if err:
        return jsonify({'code': 400, 'message': err}), 400
    old_vendor_base = get_base_url(force=True)
    from src.models.database import execute

    # Step 1: 强制停止采集（清 collection_running + 临时关闭调度器）
    try:
        import json
        running_val = json.dumps({'status': '0', 'started_at': '', 'mode': ''})
        execute("INSERT OR REPLACE INTO system_settings (key, value, updated_at) VALUES ('collection_running', ?, datetime('now'))",
               (running_val,))
        # 临时将 scheduler_enabled 设为 0，防止保存配置时触发采集
        execute("INSERT OR REPLACE INTO system_settings (key, value, updated_at) VALUES ('scheduler_enabled', '0', datetime('now'))")
    except Exception:
        pass  # 忽略错误，继续保存配置

    # Step 2: 保存所有配置项
    for key, value in data.items():
        execute("INSERT OR REPLACE INTO system_settings (key, value, updated_at) VALUES (?, ?, datetime('now'))",
                (key, str(value)))

    _audit('force_stop_settings', {'keys': list(data.keys())})
    _after_vendor_base_saved(old_vendor_base, data)

    if 'backup_keep_count' in data:
        from src.core.db_backup import sync_retention
        sync_retention()

    if data.get('release_watch_enabled') == '0':
        # 关闭超期检测时把未解决超期事件一并归档（与正常保存路径一致）
        try:
            from src.models.event_log import resolve_events
            resolve_events(event_type='release_overdue', resolved_by='auto')
        except Exception:
            pass

    # Step 3: 重新调度（如果用户开了调度器）
    if data.get('scheduler_enabled') == '1':
        from src.core.scheduler import refresh_scheduler_jobs
        refresh_scheduler_jobs()

    if data.get('collect_interval'):
        from src.core.scheduler import reschedule_collect
        reschedule_collect()
    if data.get('heartbeat_enabled') == '1' and data.get('heartbeat_interval'):
        from src.core.scheduler import reschedule_heartbeat
        reschedule_heartbeat()

    return jsonify({'code': 0, 'message': '采集已停止，配置已保存'})


@bp_settings.route('/config', methods=['PUT'])
@require_auth
def update_config():
    """Update system settings."""
    data = dict(request.get_json() or {})
    if 'attachment_max_mb' in data:
        # 全局附件上限同样受 100MB 硬上限约束；0/非法值回落到默认 10MB
        clamped = _clamp_attach_mb(data.get('attachment_max_mb'))
        data['attachment_max_mb'] = str(clamped or 10)
    err = _normalize_vendor_base_payload(data)
    if err:
        return jsonify({'code': 400, 'message': err}), 400
    err = _normalize_web_allowlist_payload(data)
    if err:
        return jsonify({'code': 400, 'message': err}), 400
    old_vendor_base = get_base_url(force=True)
    from src.models.database import execute
    for key, value in data.items():
        execute("INSERT OR REPLACE INTO system_settings (key, value, updated_at) VALUES (?, ?, datetime('now'))",
                (key, str(value)))
    _audit('settings_update', {'keys': list(data.keys())})
    _after_vendor_base_saved(old_vendor_base, data)
    if 'backup_keep_count' in data:
        from src.core.db_backup import sync_retention
        sync_retention()
    # Reschedule collector if interval changed
    if 'collect_interval' in data:
        from src.core.scheduler import reschedule_collect
        reschedule_collect()
    if 'heartbeat_enabled' in data and 'heartbeat_interval' in data:
        if data.get('heartbeat_enabled') == '1':
            from src.core.scheduler import reschedule_heartbeat
            reschedule_heartbeat()
        else:
            from src.core.scheduler import refresh_scheduler_jobs
            refresh_scheduler_jobs()
    if 'scheduler_enabled' in data or 'channel_health_enabled' in data or 'release_watch_enabled' in data:
        from src.core.scheduler import refresh_scheduler_jobs
        refresh_scheduler_jobs()
    if data.get('release_watch_enabled') == '0':
        # 关闭超期检测时把仍处于未解决状态的超期事件一并归档，避免事件中心残留
        try:
            from src.models.event_log import resolve_events
            resolve_events(event_type='release_overdue', resolved_by='auto')
        except Exception:
            pass
    if {'attachment_cache_enabled', 'attachment_cache_ttl_hours',
            'attachment_cache_max_mb'} & set(data):
        from src.notifiers import attachment_cache
        attachment_cache.cleanup()
    return jsonify({'code': 0, 'message': '配置已保存'})


@bp_settings.route('/classification', methods=['GET'])
@require_auth
def get_classification():
    """Get package classification config."""
    from src.notifiers.router import _load_classification_config
    config = _load_classification_config()

    # Also return known product+type combinations from snapshots
    from src.models.database import query
    combos = query(
        "SELECT DISTINCT product_name, package_type FROM snapshots WHERE status='active' ORDER BY product_name, package_type"
    )
    known_types = [{'product': r['product_name'], 'type': r['package_type']} for r in combos]

    return jsonify({
        'code': 0,
        'data': {
            'config': config,
            'known_types': known_types,
        }
    })


@bp_settings.route('/classification', methods=['PUT'])
@require_auth
def update_classification():
    """Update package classification config."""
    data = request.get_json() or {}
    import json
    from src.models.database import execute
    config_json = json.dumps(data, ensure_ascii=False)
    execute(
        "INSERT OR REPLACE INTO system_settings (key, value, updated_at) VALUES ('package_classification', ?, datetime('now'))",
        (config_json,)
    )
    _audit('classification_update', {'keys': list(data.keys())})
    return jsonify({'code': 0, 'message': '分类配置已保存'})


# ── System Event Config ───────────────────────────────────

@bp_settings.route('/event-config', methods=['GET'])
@require_auth
def get_event_config():
    """获取系统事件通知配置"""
    from src.models.event_log import get_config
    return jsonify({'code': 0, 'data': get_config()})


@bp_settings.route('/event-config', methods=['PUT'])
@require_auth
def update_event_config():
    """更新系统事件通知配置"""
    data = request.get_json() or {}
    from src.models.event_log import update_config

    enabled = data.get('enabled')
    channel_id = data.get('channel_id')
    event_types = data.get('event_types')

    # Handle enabled: can be None (no update), True, or False
    if enabled is not None:
        enabled = bool(enabled)

    result = update_config(
        enabled=enabled,
        channel_id=channel_id,
        event_types=event_types
    )
    _audit('event_config_update', {
        'enabled': enabled,
        'channel_id': channel_id,
        'event_types': event_types,
    })
    return jsonify({'code': 0, 'data': result, 'message': '配置已保存'})


# ── Notification Template Preview ─────────────────────────

@bp_settings.route('/template-preview', methods=['GET'])
@require_auth
def template_preview():
    """订阅规则通知模板预览：用内置样例走真实渲染路径，返回前端展示数据。"""
    from src.notifiers.preview import build_template_preview
    channel_type = (request.args.get('channel_type') or '').strip()
    template = (request.args.get('template') or '').strip() or None
    sample = (request.args.get('sample') or 'normal').strip()
    attach_mb = request.args.get('attach_mb')
    attach_limit_mb = request.args.get('attach_limit_mb')
    try:
        data = build_template_preview(channel_type, template, sample,
                                      attach_mb=attach_mb, attach_limit_mb=attach_limit_mb)
    except ValueError as e:
        return jsonify({'code': 1, 'message': str(e)}), 400
    return jsonify({'code': 0, 'data': data})


@bp_settings.route('/template-preview/email-frame', methods=['GET'])
@require_auth
def template_preview_email_frame():
    """邮件模板预览 iframe：返回与真实发送同源的 HTML 文档。

    仅允许内联样式（邮件正文大量 style=""），禁止脚本/外链；配合前端
    iframe sandbox 使用。CSP 由本响应单独声明，apply_security_headers
    不会覆盖已有 CSP。
    """
    from src.notifiers.preview import build_template_preview
    sample = (request.args.get('sample') or 'normal').strip()
    attach_mb = request.args.get('attach_mb')
    attach_limit_mb = request.args.get('attach_limit_mb')
    try:
        data = build_template_preview('email', 'email_full', sample,
                                      attach_mb=attach_mb, attach_limit_mb=attach_limit_mb)
    except ValueError as e:
        return Response(str(e), status=400, mimetype='text/plain')
    resp = Response(data['html'], mimetype='text/html')
    resp.headers['Content-Security-Policy'] = (
        "default-src 'none'; style-src 'unsafe-inline'; img-src data:;"
    )
    resp.headers['Cache-Control'] = 'no-store'
    return resp
