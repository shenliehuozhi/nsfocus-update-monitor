"""升级包发布节奏的学习状态。

每 (source_id, url) 一行：
- first_seen_at  本功能首次看到该路径的时间（"从未采到数据"的宽限期基线）
- baseline       1=功能上线时已存在的路径，静默建立基线，不报"从未采到数据"
                 0=上线后新增 / URL 变更后的路径，宽限期内仍为空才告警
- last_package_at / cadence_days / sample_count  最近一次学习结果
- severity / last_alert_at  当前告警级别和上次通知时间（升级 / 去重 / 恢复用）

状态表不参与业务采集，只服务于超期提醒；删掉后下一次运行会重新建立基线。
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS release_watch_state (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL,
    url TEXT NOT NULL,
    product_name TEXT DEFAULT '',
    chain TEXT DEFAULT '[]',
    first_seen_at TEXT NOT NULL,
    last_package_at TEXT DEFAULT '',
    cadence_days REAL DEFAULT 0,
    sample_count INTEGER DEFAULT 0,
    baseline INTEGER DEFAULT 1,
    severity TEXT DEFAULT '',
    last_alert_at TEXT DEFAULT '',
    last_checked_at TEXT DEFAULT '',
    UNIQUE(source_id, url)
)
"""

BASELINE_SCHEMA = """
CREATE TABLE IF NOT EXISTS release_publish_baseline (
    source_id INTEGER NOT NULL,
    url TEXT NOT NULL,
    publish_dates TEXT DEFAULT '[]',
    package_count INTEGER DEFAULT 0,
    updated_at TEXT DEFAULT '',
    PRIMARY KEY(source_id, url)
)
"""

INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_release_watch_severity "
    "ON release_watch_state(severity, last_checked_at)",
]


def create_tables(db):
    db.execute(SCHEMA)
    db.execute(BASELINE_SCHEMA)
    for idx in INDEXES:
        db.execute(idx)


def load_states() -> dict:
    """返回 {(source_id, url): row}，供一次检查批量读写。"""
    from src.models.database import query
    rows = query("SELECT * FROM release_watch_state")
    return {(int(r['source_id']), r['url']): r for r in rows}


def save_state(source_id: int, url: str, *, product_name: str,
               chain: list, first_seen_at: str, baseline: int,
               last_package_at: str, cadence_days: float, sample_count: int,
               severity: str, last_alert_at: str, last_checked_at: str) -> None:
    import json
    from src.models.database import execute

    execute(
        """INSERT INTO release_watch_state
           (source_id, url, product_name, chain, first_seen_at,
            last_package_at, cadence_days, sample_count, baseline,
            severity, last_alert_at, last_checked_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(source_id, url) DO UPDATE SET
               product_name = excluded.product_name,
               chain = excluded.chain,
               last_package_at = excluded.last_package_at,
               cadence_days = excluded.cadence_days,
               sample_count = excluded.sample_count,
               severity = excluded.severity,
               last_alert_at = excluded.last_alert_at,
               last_checked_at = excluded.last_checked_at""",
        (source_id, url, product_name or '',
         json.dumps(chain or [], ensure_ascii=False),
         first_seen_at, last_package_at or '', float(cadence_days or 0),
         int(sample_count or 0), int(baseline), severity or '',
         last_alert_at or '', last_checked_at or ''),
    )


def save_baseline(source_id: int, url: str, publish_dates: list,
                  package_count: int = 0) -> None:
    """保存某路径页面上的全量发布日期基线（去重、升序 ISO 日期）。"""
    import json
    from datetime import datetime, timezone
    from src.models.database import execute

    dates = sorted({str(d) for d in (publish_dates or []) if d})
    execute(
        """INSERT INTO release_publish_baseline
           (source_id, url, publish_dates, package_count, updated_at)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(source_id, url) DO UPDATE SET
               publish_dates = excluded.publish_dates,
               package_count = excluded.package_count,
               updated_at = excluded.updated_at""",
        (int(source_id), url, json.dumps(dates),
         int(package_count or len(dates)),
         datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')),
    )


def load_baselines() -> dict:
    """返回 {(source_id, url): [发布日期字符串]}。"""
    import json
    from src.models.database import query

    rows = query("SELECT source_id, url, publish_dates FROM release_publish_baseline")
    result = {}
    for row in rows:
        try:
            dates = json.loads(row['publish_dates'] or '[]')
        except (TypeError, ValueError):
            dates = []
        if isinstance(dates, list) and dates:
            result[(int(row['source_id']), row['url'])] = dates
    return result


def update_cadence(source_id: int, url: str, cadence_days: float,
                   sample_count: int) -> None:
    """采集后即时刷新已存在状态的节奏值；状态行由超期检查创建。"""
    from src.models.database import execute

    execute(
        "UPDATE release_watch_state SET cadence_days=?, sample_count=? "
        "WHERE source_id=? AND url=?",
        (float(cadence_days or 0), int(sample_count or 0), int(source_id), url),
    )


def clear_all() -> int:
    """测试 / 重置用：清空学习状态。"""
    from src.models.database import query, execute
    rows = query("SELECT COUNT(*) AS c FROM release_watch_state")
    count = rows[0]['c'] if rows else 0
    if count:
        execute("DELETE FROM release_watch_state")
    execute("DELETE FROM release_publish_baseline")
    return count
