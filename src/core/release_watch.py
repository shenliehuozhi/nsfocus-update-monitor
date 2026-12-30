"""升级包发布节奏守护。

对每个已配置的升级包页面 URL，用 snapshots.published_at 的日期序列学习发布
间隔（最近至多 6 个间隔的中位数），超过预期仍未收到新包时提醒管理员核对路径。

只有"仍在活跃"的路径才告警：
- 最近 180 天内有包；
- 没有明显落后同类型包 90 天以上（后者通常是被厂商淘汰的旧版本页面）。

超期分级（expected = 学到的间隔天数）：
- WARNING  overdue >= max(1.5 * expected, expected + 5d)
- CRITICAL overdue >= max(3.0 * expected, 30d)

从未采到数据的路径：功能上线时已存在的路径只建立基线，不告警；上线后新增或
URL 变更后的路径，观察 14 天仍为空给 WARNING，30 天仍为空给 CRITICAL。
这样既不会在部署时把历史空页面全部报出来，又能发现新出现的路径漂移。
"""

import json
import statistics
from datetime import date, datetime, timedelta

from src.core.logger import get_logger
from src.core.site_url import join_url
from src.core.timeutil import parse_ts, to_utc, utc_now

logger = get_logger('release_watch')

ACTIVE_WINDOW_DAYS = 180
MAX_LAG_DAYS = 90
MIN_SAMPLES = 4
MAX_GAPS = 6
NEVER_COLLECTED_WARNING_DAYS = 14
NEVER_COLLECTED_CRITICAL_DAYS = 30
RENOTIFY_DAYS = 7
COLLECTION_STALE_HOURS = 48


def _full_url(url: str) -> str:
    if not url:
        return ''
    return join_url(url)


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    dt = parse_ts(value)
    return dt.date() if dt else None


def _utc_or_none(value):
    dt = parse_ts(value)
    return to_utc(dt) if dt else None


def _is_history_chain(chain) -> bool:
    return any('历史' in str(part) for part in (chain or []))


def learn_cadence(publish_dates) -> tuple[float | None, int]:
    """从发布日序列学习发布间隔，返回 (中位间隔天数, 样本日期数)。

    同一天发布多个包只算一个日期；样本少于 4 个日期时返回 None（不猜）。
    """
    dates = sorted({d for d in (_as_date(v) for v in publish_dates) if d})
    if len(dates) < MIN_SAMPLES:
        return None, len(dates)
    gaps = [(b - a).days for a, b in zip(dates, dates[1:]) if (b - a).days > 0]
    if len(gaps) < MIN_SAMPLES - 1:
        return None, len(dates)
    return float(statistics.median(gaps[-MAX_GAPS:])), len(dates)


def publish_dates_from_items(items) -> list[str]:
    """从页面解析出的全量条目提取去重发布日期（升序 ISO 字符串）。"""
    dates = set()
    for item in items or []:
        published = (item.get('published_at') if isinstance(item, dict)
                     else getattr(item, 'published_at', ''))
        d = _as_date(published)
        if d:
            dates.add(d.isoformat())
    return sorted(dates)


def record_publish_baseline(source_id: int, url: str, items, *,
                            persist: bool = True) -> tuple[float | None, int]:
    """采集页面后写入全量发布日期基线，并即时重算该路径发布节奏。

    页面已解析出全部升级包（含滑出跟踪窗口/快照保留窗口的历史包），
    因此这里保存的是完整日期序列，不受快照清理影响；每次采集到新包时
    基线随页面刷新，节奏值也跟着动态调整。
    """
    dates = publish_dates_from_items(items)
    if not dates:
        return None, 0
    cadence, sample_count = learn_cadence(dates)
    if persist:
        from src.models import release_watch as state_model
        state_model.save_baseline(source_id, url, dates, len(dates))
        state_model.update_cadence(source_id, url, cadence or 0, sample_count)
    return cadence, sample_count


def overdue_thresholds(expected_days: float) -> tuple[float, float]:
    expected = max(1.0, float(expected_days or 0))
    return (max(expected * 1.5, expected + 5.0),
            max(expected * 3.0, 30.0))


def severity_for(overdue_days: float, expected_days: float) -> str:
    warn_at, crit_at = overdue_thresholds(expected_days)
    if overdue_days >= crit_at:
        return 'CRITICAL'
    if overdue_days >= warn_at:
        return 'WARNING'
    return ''


def never_collected_severity(observed_days: float) -> str:
    if observed_days >= NEVER_COLLECTED_CRITICAL_DAYS:
        return 'CRITICAL'
    if observed_days >= NEVER_COLLECTED_WARNING_DAYS:
        return 'WARNING'
    return ''


def _load_paths(sources, *, prefer_discovered: bool = True) -> dict:
    """收集 (source_id, full_url) → 展示信息；同一 URL 的多条 chain 合并类型。"""
    paths = {}
    for src in sources:
        if prefer_discovered:
            raw = src.get('package_type_discovered') or src.get('package_type')
        else:
            raw = src.get('package_type') or src.get('package_type_discovered')
        if not raw:
            continue
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            continue
        for p in (data.get('paths') or []):
            if not isinstance(p, dict):
                continue
            url = _full_url(p.get('url') or '')
            if not url:
                continue
            key = (int(src['id']), url)
            chain = p.get('chain') or []
            types = set(p.get('types') or [])
            entry = paths.get(key)
            if entry is None:
                paths[key] = {
                    'product_name': src.get('name') or '',
                    'chain': chain,
                    'types': types,
                    'source': src,
                }
            else:
                entry['types'] |= types
                if len(chain) > len(entry['chain']):
                    entry['chain'] = chain
    return paths


def _load_snapshot_dates() -> tuple[dict, dict]:
    """返回 ({key: [发布日期]}, {key: 最近发布时间})，key=(source_id, url)。"""
    from src.models.database import query

    rows = query(
        "SELECT source_id, source_url, substr(published_at, 1, 10) AS d, "
        "MAX(published_at) AS mp FROM snapshots "
        "WHERE published_at IS NOT NULL AND published_at != '' "
        "GROUP BY source_id, source_url, d"
    )
    dates_by_key, last_by_key = {}, {}
    for row in rows:
        key = (int(row['source_id']), row['source_url'])
        d = _as_date(row['d'])
        if not d:
            continue
        dates_by_key.setdefault(key, []).append(d)
        last = _utc_or_none(row['mp'])
        if last and (key not in last_by_key or last > last_by_key[key]):
            last_by_key[key] = last
    return dates_by_key, last_by_key


def _newest_by_type(paths, last_by_key) -> dict:
    newest = {}
    for key, info in paths.items():
        last = last_by_key.get(key)
        if not last:
            continue
        for pkg_type in info['types']:
            tk = (key[0], pkg_type)
            if tk not in newest or last > newest[tk]:
                newest[tk] = last
    return newest


def _newest_by_source(last_by_key) -> dict:
    newest = {}
    for (sid, _url), last in last_by_key.items():
        if sid not in newest or last > newest[sid]:
            newest[sid] = last
    return newest


def _source_ok(src, now: datetime) -> bool:
    if src.get('health_status') == 'error':
        return False
    last = _utc_or_none(src.get('last_collected_at'))
    if not last:
        return False
    return now - last <= timedelta(hours=COLLECTION_STALE_HOURS)


def _lag_ok(sid: int, types, newest_by_type, last_published: datetime) -> bool:
    """同类型还有明显更新的包时，当前 URL 多半是旧版本页面，跳过告警。"""
    if not types:
        return True
    lags = [(newest_by_type[(sid, t)] - last_published).days
            for t in types if (sid, t) in newest_by_type]
    return not lags or min(lags) <= MAX_LAG_DAYS


def _type_alive(sid: int, types, newest_by_type, newest_by_source,
                now: datetime) -> bool:
    if not types:
        last = newest_by_source.get(sid)
        return bool(last) and (now - last).days <= MAX_LAG_DAYS
    for pkg_type in types:
        last = newest_by_type.get((sid, pkg_type))
        if last and (now - last).days <= MAX_LAG_DAYS:
            return True
    return False


def _chain_label(chain) -> str:
    parts = [str(x) for x in (chain or []) if x]
    return ' › '.join(parts[-2:]) if parts else ''


def _leaf_hint(sid: int, types, state, newest_by_type,
               now: datetime) -> dict | None:
    """单条路径的叶子图标提示；只在真正需要关注时返回。

    低频 / 沉寂属于原有「活跃」口径的展示，不在这里重复提示。
    """
    if not state:
        return None
    last = _utc_or_none(state.get('last_package_at'))
    if not last:
        if int(state.get('baseline') or 0) != 0:
            return None
        first_seen = _utc_or_none(state.get('first_seen_at')) or now
        observed = (now - first_seen).total_seconds() / 86400
        severity = never_collected_severity(observed)
        if not severity:
            return None
        return {'state': 'never_collected', 'days': round(observed, 1),
                'expected_days': 0, 'severity': severity}

    cadence = float(state.get('cadence_days') or 0)
    if cadence < 1:
        return None
    age_days = (now - last).total_seconds() / 86400
    if (age_days > ACTIVE_WINDOW_DAYS
            or not _lag_ok(sid, types, newest_by_type, last)):
        return None
    severity = severity_for(age_days, cadence)
    if not severity:
        return None
    return {
        'state': 'suspected_eol' if severity == 'CRITICAL' else 'overdue',
        'days': round(age_days, 1),
        'expected_days': round(cadence, 1),
        'severity': severity,
    }


def build_leaf_hints(sources, now: datetime = None, *,
                     prefer_discovered: bool = False) -> dict:
    """返回 {(source_id, full_url): hint}，供采集数据页的叶子节点显示图标。"""
    from src.models import release_watch as state_model

    now = to_utc(now or utc_now())
    paths = _load_paths(sources, prefer_discovered=prefer_discovered)
    states = state_model.load_states()
    last_by_key = {}
    for key, state_row in states.items():
        last = _utc_or_none(state_row.get('last_package_at'))
        if last:
            last_by_key[key] = last
    newest_by_type = _newest_by_type(paths, last_by_key)

    hints = {}
    for (sid, url), info in paths.items():
        hint = _leaf_hint(sid, info['types'], states.get((sid, url)),
                          newest_by_type, now)
        if hint:
            hints[(sid, url)] = hint
    return hints


def _alert_title(alert: dict) -> str:
    label = _chain_label(alert.get('chain'))
    prefix = alert.get('product_name') or ''
    where = f'{prefix} › {label}' if label else (prefix or alert.get('source_url', ''))
    if alert.get('kind') == 'never_collected':
        return f'{where}：从未采到数据，请核对路径'
    return f'{where}：已 {alert.get("overdue_days", 0):.0f} 天未发布'


def _resolve_open_events(source_id: int, product_name: str, url: str) -> int:
    from src.models.event_log import resolve_events

    try:
        return resolve_events(event_type='release_overdue', source_url=url,
                              product_name=product_name, resolved_by='auto')
    except Exception as e:
        logger.warning(f'[release_watch] resolve events failed for {url}: {e}')
        return 0


def _load_bootstrapped_sources() -> set:
    """返回已完成首次基线扫描的产品 id。

    单独记 marker 而不是根据"状态表里有没有行"判断：首次扫描中途失败时，
    已写入的部分状态不能让剩余 URL 被误判成"上线后新增"。
    """
    from src.models.database import query

    rows = query("SELECT value FROM system_settings "
                 "WHERE key = 'release_watch_bootstrapped_sources'")
    if rows and rows[0]['value']:
        try:
            return {int(x) for x in json.loads(rows[0]['value'])}
        except (TypeError, ValueError):
            return set()
    return set()


def _save_bootstrapped_sources(source_ids) -> None:
    from src.models.database import execute

    execute(
        "INSERT INTO system_settings (key, value, updated_at) "
        "VALUES ('release_watch_bootstrapped_sources', ?, datetime('now')) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
        "updated_at = datetime('now')",
        (json.dumps(sorted(int(x) for x in source_ids)),),
    )


def check_release_cadence(now: datetime = None, *, notify: bool = True) -> dict:
    """执行一次发布节奏检查，返回统计信息。

    now 仅用于测试注入；生产环境不传。
    """
    from src.models import release_watch as state_model
    from src.models.snapshot import list_sources

    now = to_utc(now or utc_now())
    sources = [s for s in list_sources('nsfocus') if s.get('is_active')]
    paths = _load_paths(sources)
    dates_by_key, last_by_key = _load_snapshot_dates()
    baselines = state_model.load_baselines()
    newest_by_type = _newest_by_type(paths, last_by_key)
    newest_by_source = _newest_by_source(last_by_key)
    states = state_model.load_states()
    bootstrapped = _load_bootstrapped_sources()
    processed_sources = set()

    stats = {'paths': len(paths), 'checked': 0, 'baselined': 0,
             'overdue': 0, 'recovered': 0, 'unhealthy_sources': 0}
    overdue_alerts, recovered_alerts = [], []
    unhealthy = set()

    for (sid, url), info in paths.items():
        src = info['source']
        product = info['product_name']
        chain = info['chain']
        types = info['types']
        key = (sid, url)
        state = states.get(key)
        checked_at = now.strftime('%Y-%m-%d %H:%M:%S')
        processed_sources.add(sid)

        if state is None:
            # 产品首次完整扫描：全部静默建基线；已完成基线的产品里
            # 缺失的 URL = 上线后新增 / URL 变更。
            baseline = 1 if sid not in bootstrapped else 0
            state = {
                'first_seen_at': checked_at,
                'baseline': baseline,
                'severity': '',
                'last_alert_at': '',
            }
            stats['baselined'] += 1

        first_seen = _utc_or_none(state.get('first_seen_at')) or now
        prev_severity = state.get('severity') or ''
        prev_alert_at = _utc_or_none(state.get('last_alert_at'))

        # 全量发布日期基线优先；没有基线（功能上线后尚未重新采集的路径）
        # 时退回快照里保留的发布日期。两者取并集，避免基线短暂缺失丢样本。
        base_dates = baselines.get(key) or []
        publish_dates = sorted({d.isoformat() for d in
                                ({_as_date(v) for v in base_dates} |
                                 set(dates_by_key.get(key, []))) if d})
        last_published = last_by_key.get(key)
        cadence, sample_count = learn_cadence(publish_dates)
        kind = ''
        overdue_days = 0.0
        new_severity = ''

        source_ok = _source_ok(src, now)
        if not source_ok:
            # 采集停摆时不再判断超期，保留原告警状态，避免误报/误恢复。
            if sid not in unhealthy:
                unhealthy.add(sid)
                stats['unhealthy_sources'] += 1
            new_severity = prev_severity
        elif _is_history_chain(chain):
            new_severity = ''
        elif last_published:
            age_days = (now - last_published).total_seconds() / 86400
            if (age_days <= ACTIVE_WINDOW_DAYS
                    and _lag_ok(sid, types, newest_by_type, last_published)
                    and cadence):
                new_severity = severity_for(age_days, cadence)
                if new_severity:
                    kind = 'overdue'
                    overdue_days = age_days
        else:
            observed_days = (now - first_seen).total_seconds() / 86400
            if (state.get('baseline') == 0
                    and _type_alive(sid, types, newest_by_type,
                                    newest_by_source, now)):
                new_severity = never_collected_severity(observed_days)
                if new_severity:
                    kind = 'never_collected'
                    overdue_days = observed_days

        should_emit = False
        if not source_ok:
            # 采集停摆时不判断超期/恢复，保留原告警状态，避免误报。
            new_severity = prev_severity
        elif new_severity:
            if new_severity != prev_severity:
                should_emit = True
            elif (prev_alert_at is None
                  or (now - prev_alert_at) >= timedelta(days=RENOTIFY_DAYS)):
                should_emit = True
        elif prev_severity:
            # 收到新包 / 路径不再活跃：关闭旧告警并补一条恢复记录。
            _resolve_open_events(sid, product, url)
            recovered_alerts.append({
                'source_id': sid,
                'product_name': product,
                'source_url': url,
                'chain': chain,
                'kind': 'recovered',
                'severity': 'INFO',
                'expected_days': round(cadence, 1) if cadence else 0,
                'overdue_days': 0,
                'last_published_at': (last_published.strftime('%Y-%m-%d %H:%M:%S')
                                      if last_published else ''),
                'sample_count': sample_count,
                'first_seen_at': first_seen.strftime('%Y-%m-%d %H:%M:%S'),
                'title': f'{_chain_label(chain) or url} 已恢复发布',
            })
            stats['recovered'] += 1

        if should_emit:
            # 同一路径保持最多一条未解决告警：升级/重发前先关闭旧记录。
            _resolve_open_events(sid, product, url)
            alert = {
                'source_id': sid,
                'product_name': product,
                'source_url': url,
                'chain': chain,
                'kind': kind,
                'severity': new_severity,
                'expected_days': round(cadence, 1) if cadence else 0,
                'overdue_days': round(overdue_days, 1),
                'last_published_at': (last_published.strftime('%Y-%m-%d %H:%M:%S')
                                      if last_published else ''),
                'sample_count': sample_count,
                'first_seen_at': first_seen.strftime('%Y-%m-%d %H:%M:%S'),
            }
            alert['title'] = _alert_title(alert)
            overdue_alerts.append(alert)
            stats['overdue'] += 1

        state_model.save_state(
            sid, url,
            product_name=product,
            chain=chain,
            first_seen_at=state.get('first_seen_at') or checked_at,
            baseline=int(state.get('baseline', 1)),
            last_package_at=(last_published.strftime('%Y-%m-%d %H:%M:%S')
                             if last_published else ''),
            cadence_days=cadence or 0,
            sample_count=sample_count,
            severity=new_severity,
            last_alert_at=(checked_at if should_emit
                           else state.get('last_alert_at') or ''),
            last_checked_at=checked_at,
        )
        stats['checked'] += 1

    # 所有路径处理成功后才标记产品已完成基线；中途异常不会留下半成品标记。
    if processed_sources - bootstrapped:
        try:
            _save_bootstrapped_sources(bootstrapped | processed_sources)
        except Exception as e:
            logger.warning(f'[release_watch] save bootstrap marker failed: {e}')

    if overdue_alerts or recovered_alerts:
        try:
            from src.core.event_handler import emit_release_watch
            emit_release_watch(overdue_alerts, recovered_alerts, send=notify)
        except Exception as e:
            logger.exception(f'[release_watch] emit failed: {e}')

    if stats['overdue'] or stats['recovered']:
        logger.info(f'[release_watch] checked={stats["checked"]} '
                    f'overdue={stats["overdue"]} recovered={stats["recovered"]} '
                    f'baselined={stats["baselined"]}')
    return stats
