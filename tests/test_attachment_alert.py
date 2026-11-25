"""附件上限告警：记录对端体积拒收，并在订阅规则列表按当前口径提示。"""
import json

import pytest


@pytest.fixture
def db(tmp_path, monkeypatch):
    import src.models.database as db_mod

    monkeypatch.setattr(db_mod, 'DB_PATH', str(tmp_path / 'nsfocus.db'))
    if hasattr(db_mod._local, 'conn'):
        monkeypatch.setattr(db_mod._local, 'conn', None)
    db_mod.get_db()
    from src.models import init_all_tables
    init_all_tables()
    return db_mod


def _seed_rule(customer_attach_mb=0, channel_attach_mb=40):
    from src.models.database import execute
    execute("INSERT INTO users (id, username, password_hash) VALUES (1, 'u1', 'x')")
    execute("INSERT INTO customers (id, name, email, attachment_max_mb) VALUES (1, '华兴银行', 'a@b.com', ?)",
            (customer_attach_mb,))
    execute("INSERT INTO channels (id, user_id, name, type, config) VALUES (5, 1, '绿盟科技', 'email', ?)",
            (json.dumps({'smtp_host': 'smtp.example.com'}),))
    execute("INSERT INTO subscription_rules (id, user_id, name, enabled, customer_id) VALUES (1013, 1, '规则A', 1, 1)")
    execute("INSERT INTO rule_channels (rule_id, channel_id, customer_id, customer_emails, attachment_max_mb) "
            "VALUES (1013, 5, 1, 'x@y.com', ?)", (channel_attach_mb,))


def test_record_reject_upserts_count_and_last_at(db):
    from src.models.attachment_alert import record_reject
    from src.models.database import query

    record_reject(1013, 5, 1, attachment_mb=40, smtp_code=552, file_name='a.bin')
    record_reject(1013, 5, 1, attachment_mb=40, smtp_code=552, file_name='b.bin')
    rows = query("SELECT * FROM attachment_limit_alerts")
    assert len(rows) == 1
    assert rows[0]['count'] == 2
    assert rows[0]['file_name'] == 'b.bin'
    assert rows[0]['last_at'] >= rows[0]['first_at']


def test_record_reject_requires_rule_and_channel(db):
    from src.models.attachment_alert import record_reject
    from src.models.database import query

    record_reject(0, 5, 1)
    record_reject(1013, 0, 1)
    assert query("SELECT * FROM attachment_limit_alerts") == []


def test_list_rules_attaches_alert_when_limit_matches(db):
    from src.models.attachment_alert import record_reject
    from src.models.subscription import list_rules

    _seed_rule(channel_attach_mb=40)
    record_reject(1013, 5, 1, attachment_mb=40, smtp_code=552, file_name='big.bin')
    group = list_rules()[0]['notification_groups'][0]
    assert group['attachment_alert']['attachment_mb'] == 40
    assert group['attachment_alert']['count'] == 1
    assert group['attachment_alert']['smtp_code'] == 552


def test_list_rules_hides_alert_after_limit_lowered(db):
    from src.models.attachment_alert import record_reject
    from src.models.database import execute
    from src.models.subscription import list_rules

    _seed_rule(channel_attach_mb=40)
    record_reject(1013, 5, 1, attachment_mb=40)
    execute("UPDATE rule_channels SET attachment_max_mb = 25 WHERE rule_id = 1013")
    group = list_rules()[0]['notification_groups'][0]
    assert 'attachment_alert' not in group


def test_list_rules_alert_uses_customer_limit_fallback(db):
    from src.models.attachment_alert import record_reject
    from src.models.subscription import list_rules

    _seed_rule(customer_attach_mb=40, channel_attach_mb=0)
    record_reject(1013, 5, 1, attachment_mb=40)
    group = list_rules()[0]['notification_groups'][0]
    assert group['attachment_alert']['attachment_mb'] == 40


def test_recent_for_rules_expires_old_alerts(db):
    from src.models.attachment_alert import record_reject, recent_for_rules
    from src.models.database import execute

    record_reject(1013, 5, 1, attachment_mb=40)
    execute("UPDATE attachment_limit_alerts SET last_at = '2026-01-01 00:00:00'")
    assert recent_for_rules([1013]) == {}
    assert (1013, 5, 1) in recent_for_rules([1013], days=3650)
