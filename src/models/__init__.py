"""Models package — schema initialization."""

from src.models.database import get_db, execute


def init_all_tables():
    """Create all tables if they don't exist."""
    from src.models.database import get_db
    db = get_db()

    from src.models import user
    user.create_tables(db)

    from src.models import customer
    customer.create_tables(db)

    from src.models import user_session
    user_session.create_tables(db)

    from src.models import channel
    channel.create_tables(db)

    from src.models import snapshot
    snapshot.create_tables(db)

    from src.models import cve
    cve.create_tables(db)

    from src.models import subscription
    subscription.create_tables(db)

    from src.models import attachment_alert
    attachment_alert.create_tables(db)

    from src.models import audit
    audit.create_tables(db)

    from src.models import event_log
    event_log.create_tables(db)

    from src.models import release_watch
    release_watch.create_tables(db)

    from src.models import site_probe
    site_probe.create_tables(db)

    # system_settings: key-value config store (used by app.py, scheduler.py, router.py, etc.)
    db.execute("""
        CREATE TABLE IF NOT EXISTS system_settings (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TEXT DEFAULT (datetime('now'))
        )
    """)

    from src.core.rate_limiter import create_tables as create_rate_limit_table
    create_rate_limit_table(db)

    from src.core.email_rate_limiter import create_tables as create_email_rate_table
    # Migration: drop old single-key schema and recreate with composite PK
    # NOTE: only run once — check if old schema exists before dropping
    try:
        db.execute("SELECT email FROM email_rate_counters LIMIT 1")
        db.execute("DROP TABLE IF EXISTS email_rate_counters")
    except Exception:
        pass
    create_email_rate_table(db)

    # Initialize schema version
    rows = db.execute("SELECT MAX(version) as v FROM schema_version").fetchall()
    current = rows[0]['v'] if rows and rows[0]['v'] else 0
    if current == 0:
        db.execute("INSERT INTO schema_version (version, description) VALUES (1, 'Initial schema')")
        db.commit()

    # Initialize nsfocus product data from bundled JSON (first deployment convenience)
    _init_content_sources(db)

    # One-time: unify delayed_queue timestamps to UTC (local-time legacy rows)
    from src.core.timeutil import migrate_delayed_queue_to_utc
    migrate_delayed_queue_to_utc()


def _init_content_sources(db):
    """Bootstrap nsfocus content sources from bundled initial_sources.json.

    Only inserts sources that don't already exist in the DB.
    Discovered paths are bundled so first deployment shows full product tree
    without needing manual "discover" step.
    """
    import json, os

    # 候选顺序：环境变量指定 > 本地/常规数据目录 > Docker 镜像内置种子目录
    # Docker 部署时若把空 ./data 绑定挂载到 /app/data，会遮蔽镜像里的 /app/data/initial_sources.json，
    # 因此镜像额外把同一份文件放在 /app/seed/（不会被挂载覆盖），保证全新部署也能自动引导产品树。
    seed_candidates = [
        os.environ.get('MONITOR_SEED_FILE') or '',
        os.path.join(os.path.dirname(__file__), '..', '..', 'data', 'initial_sources.json'),
        '/app/seed/initial_sources.json',
    ]
    seed_path = next((p for p in seed_candidates if p and os.path.isfile(p)), None)
    if not seed_path:
        return

    with open(seed_path, encoding='utf-8') as f:
        sources = json.load(f)

    existing = set()
    for row in db.execute("SELECT name FROM content_sources WHERE source_type=?", ('nsfocus',)):
        existing.add(row['name'])

    from src.models.snapshot import upsert_source
    for src in sources:
        if src['name'] in existing:
            continue
        pt = src.get('package_type') or {}
        ptd = src.get('package_type_discovered')
        pkg_json = json.dumps(pt) if pt.get('paths') else None
        ptd_json = json.dumps(ptd) if ptd else None
        upsert_source(
            name=src['name'],
            source_type='nsfocus',
            entry_url=src.get('entry_url', ''),
            strategy=src.get('strategy', 'standard'),
            category=src.get('category', 'security'),
            display_name=src.get('display_name', src['name']),
            is_active=src.get('is_active', 1),
            is_manual=src.get('is_manual', 0),
            package_type=pkg_json,
            package_type_discovered=ptd_json,
        )
