"""附件体积被对端拒收的告警记录。

邮件通道在对端以尺寸超限拒收附件后会去掉附件重发；这里留存最近一次拒收，
供订阅规则列表提示「附件限制过大」，避免用户长期不知道上限设置不合理。
记录按 (rule_id, channel_id, customer_id) 唯一，多次拒收累加次数。
"""
import os
from datetime import datetime, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS attachment_limit_alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    customer_id INTEGER DEFAULT 0,
    attachment_mb INTEGER DEFAULT 0,
    smtp_code INTEGER DEFAULT 0,
    file_name TEXT DEFAULT '',
    count INTEGER DEFAULT 1,
    first_at TEXT DEFAULT '',
    last_at TEXT DEFAULT '',
    UNIQUE(rule_id, channel_id, customer_id)
)
"""

INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_attach_alert_last ON attachment_limit_alerts(last_at)",
]


def create_tables(db):
    db.execute(SCHEMA)
    for idx in INDEXES:
        db.execute(idx)


def default_attachment_mb() -> int:
    """全局默认附件上限（MB），与 email.ATTACHMENT_MAX_SIZE 同源。"""
    try:
        size = int(os.getenv('MONITOR_ATTACHMENT_MAX_SIZE', '10485760'))
    except ValueError:
        size = 10485760
    return max(1, size // 1048576)


def record_reject(rule_id: int, channel_id: int, customer_id: int = 0,
                  attachment_mb: int = 0, smtp_code: int = 0,
                  file_name: str = '') -> None:
    if not rule_id or not channel_id:
        return
    from src.models.database import execute

    now = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    execute(
        """INSERT INTO attachment_limit_alerts
           (rule_id, channel_id, customer_id, attachment_mb, smtp_code,
            file_name, count, first_at, last_at)
           VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
           ON CONFLICT(rule_id, channel_id, customer_id) DO UPDATE SET
               attachment_mb = excluded.attachment_mb,
               smtp_code = excluded.smtp_code,
               file_name = excluded.file_name,
               count = attachment_limit_alerts.count + 1,
               last_at = excluded.last_at""",
        (rule_id, channel_id, customer_id or 0, attachment_mb or 0,
         smtp_code or 0, file_name or '', now, now),
    )


def recent_for_rules(rule_ids, days: int = 30) -> dict:
    """返回 {(rule_id, channel_id, customer_id): row}；只取窗口内的告警。"""
    ids = sorted({int(r) for r in rule_ids if r})
    if not ids:
        return {}
    from src.models.database import query

    since = (datetime.utcnow() - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    placeholders = ','.join('?' * len(ids))
    rows = query(
        f"SELECT * FROM attachment_limit_alerts WHERE rule_id IN ({placeholders}) AND last_at >= ?",
        (*ids, since),
    )
    return {
        (int(r['rule_id']), int(r['channel_id'] or 0), int(r['customer_id'] or 0)): r
        for r in rows
    }
