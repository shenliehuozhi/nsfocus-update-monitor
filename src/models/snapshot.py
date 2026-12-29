"""ContentSource model + Snapshot model."""

# ── ContentSource ────────────────────────────────────────────

SCHEMA_CONTENT_SOURCE = """
CREATE TABLE IF NOT EXISTS content_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type IN ('nsfocus', 'rss', 'wechat_mp')),
    entry_url TEXT DEFAULT '',
    strategy TEXT DEFAULT 'auto',
    category TEXT DEFAULT '',
    config TEXT DEFAULT '{}',
    is_active INTEGER DEFAULT 1,
    is_manual INTEGER DEFAULT 0,
    created_by INTEGER REFERENCES users(id),
    display_name TEXT DEFAULT '',
    last_collected_at TEXT,
    health_status TEXT DEFAULT 'unknown',
    package_type TEXT DEFAULT '',
    package_type_discovered TEXT DEFAULT '',
    package_type_changed INTEGER DEFAULT 0,
    force_type TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now'))
)
"""


def create_source(name: str, source_type: str, created_by: int = None, category: str = '', config: dict = None) -> int:
    from src.models.database import execute
    import json
    return execute(
        "INSERT INTO content_sources (name, source_type, category, config, created_by) VALUES (?, ?, ?, ?, ?)",
        (name, source_type, category, json.dumps(config or {}, ensure_ascii=False), created_by)
    )


def get_source(source_id: int) -> dict | None:
    from src.models.database import query
    rows = query("SELECT * FROM content_sources WHERE id = ?", (source_id,))
    return rows[0] if rows else None


def get_source_by_name(name: str) -> dict | None:
    from src.models.database import query
    rows = query("SELECT * FROM content_sources WHERE name = ?", (name,))
    return rows[0] if rows else None


def get_source_by_url(entry_url: str) -> dict | None:
    from src.models.database import query
    rows = query("SELECT * FROM content_sources WHERE entry_url = ?", (entry_url,))
    return rows[0] if rows else None


def list_sources(source_type: str = None) -> list:
    from src.models.database import query
    if source_type:
        return query("SELECT * FROM content_sources WHERE source_type = ? ORDER BY id", (source_type,))
    return query("SELECT * FROM content_sources ORDER BY id")


def update_source_health(source_id: int, status: str, last_collected_at: str = None):
    from src.models.database import execute
    execute(
        "UPDATE content_sources SET health_status = ?, last_collected_at = COALESCE(?, last_collected_at) WHERE id = ?",
        (status, last_collected_at, source_id)
    )

def touch_active_snapshots(source_ids: list):
    """Update last_seen_at for all active snapshots of given sources (batch).

    Called after quick/full collection to reflect that collection ran,
    even when pages were unchanged. Uses a single SQL for all sources
    to minimize SQLite lock contention."""
    if not source_ids:
        return
    from src.models.database import execute
    placeholders = ','.join(['?'] * len(source_ids))
    execute(
        f"UPDATE snapshots SET last_seen_at = datetime('now') WHERE source_id IN ({placeholders}) AND status = 'active'",
        tuple(source_ids)
    )


def set_source_active(source_id: int, active: bool):
    from src.models.database import execute
    execute("UPDATE content_sources SET is_active = ? WHERE id = ?", (int(active), source_id))


def update_source(source_id: int, *, name: str = None, entry_url: str = None,
                  strategy: str = None, is_active: bool = None, category: str = None,
                  display_name: str = None, package_type: str = None,
                  force_type: str = None,
                  package_type_discovered: str = None, package_type_changed: int = None):
    """Update one or more fields of a content source. Only provided fields are updated."""
    from src.models.database import execute
    fields, vals = [], []
    if name is not None:
        fields.append("name = ?")
        vals.append(name)
    if entry_url is not None:
        fields.append("entry_url = ?")
        vals.append(entry_url)
    if strategy is not None:
        fields.append("strategy = ?")
        vals.append(strategy)
    if is_active is not None:
        fields.append("is_active = ?")
        vals.append(int(is_active))
    if category is not None:
        fields.append("category = ?")
        vals.append(category)
    if display_name is not None:
        fields.append("display_name = ?")
        vals.append(display_name)
    if package_type is not None:
        fields.append("package_type = ?")
        vals.append(package_type)
    if force_type is not None:
        fields.append("force_type = ?")
        vals.append(force_type)
    if package_type_discovered is not None:
        fields.append("package_type_discovered = ?")
        vals.append(package_type_discovered)
    if package_type_changed is not None:
        fields.append("package_type_changed = ?")
        vals.append(int(package_type_changed))
    if not fields:
        return
    vals.append(source_id)
    execute(f"UPDATE content_sources SET {', '.join(fields)} WHERE id = ?", tuple(vals))


def upsert_source(name: str, source_type: str, entry_url: str, strategy: str,
                  created_by: int = None, category: str = 'security',
                  display_name: str = None, is_active: bool = True,
                  is_manual: bool = False, package_type: str = None,
                  force_type: str = None, package_type_discovered: str = None) -> int:
    """Insert or update a content source by name. Returns source id."""
    from src.models.database import execute, query
    existing = query("SELECT id FROM content_sources WHERE name = ?", (name,))
    if existing:
        source_id = existing[0]['id']
        fields = ['entry_url=?', 'strategy=?', 'source_type=?', 'category=?',
                  'display_name=?', 'is_active=?', 'is_manual=?',
                  'package_type=?', 'force_type=?']
        vals = [entry_url, strategy, source_type, category, display_name,
                int(is_active), int(is_manual), package_type, force_type]
        if package_type_discovered is not None:
            fields.append('package_type_discovered=?')
            vals.append(package_type_discovered)
        vals.append(source_id)
        execute(f"UPDATE content_sources SET {', '.join(fields)} WHERE id=?", tuple(vals))
        return source_id
    return execute(
        "INSERT INTO content_sources (name, source_type, entry_url, strategy, category, created_by, display_name, is_active, is_manual, package_type, force_type, package_type_discovered) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (name, source_type, entry_url, strategy, category, created_by, display_name,
         int(is_active), int(is_manual), package_type, force_type, package_type_discovered)
    )


def delete_source(source_id: int):
    """Delete a content source and all its snapshots."""
    from src.models.database import execute
    execute("DELETE FROM snapshots WHERE source_id = ?", (source_id,))
    execute("DELETE FROM content_sources WHERE id = ?", (source_id,))


def discover_products_from_index() -> list[dict]:
    """Fetch the NSFOCUS update index page and extract all product links.

    Returns list of dicts: [{'name': str, 'entry_url': str, 'display_name': str}, ...]
    The entry_url is the relative path (e.g. '/update/wafIndex').
    The display_name is the Chinese name extracted from the page text.
    """
    import requests, re
    from bs4 import BeautifulSoup

    from src.core.site_url import get_site_url
    resp = requests.get(get_site_url(), timeout=30,
                        headers={'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36'})
    resp.raise_for_status()
    # Always decode as UTF-8, replacing broken chars; GBK fallback no longer needed
    if resp.encoding != 'utf-8':
        resp.encoding = 'utf-8'
    soup = BeautifulSoup(resp.text, 'html.parser')

    products = []
    # The software upgrade section contains links in the format /update/[xxx]
    for a in soup.find_all('a', href=True):
        href = a['href']
        if not href.startswith('/update/'):
            continue
        # Skip non-product paths (these are navigation/selector pages, not products)
        path = href.split('?')[0].rstrip('/')
        if path in ('/update', '/update/'):
            continue
        # Skip selector/navigation paths that are not actual products
        seg = path.split('/')[-1].lower()
        if seg in ('prolist', 'selectpro') or seg.startswith('selectpro'):
            continue
        raw_text = a.get_text(strip=True)
        # Skip entries with empty text (these are UI fragments, not products)
        if not raw_text:
            continue
        display_name = raw_text  # Chinese name from page text
        if not display_name:
            # Fallback: derive name from path
            seg = path.split('/')[-1]
            for prefix in ('list', 'index', 'detail', 'waf', 'ips', 'ids', 'nf', 'uts', 'bsa'):
                if seg.lower().startswith(prefix):
                    seg = seg[len(prefix):]
            display_name = seg.strip('_/-').title()
        products.append({'name': display_name, 'entry_url': path, 'display_name': display_name})

    # Deduplicate by entry_url, keep first (longest text = most likely Chinese name)
    seen, result = set(), []
    for p in products:
        if p['entry_url'] not in seen:
            seen.add(p['entry_url'])
            result.append(p)
    return result


def detect_product_strategy(session_cookie: str, entry_url: str) -> str:
    """Detect whether a product uses 'standard' or 'recursive' strategy.

    Fetches the product's start page and checks if it has a 3-level
    structure (version → package type → table) or variable depth.
    Returns 'standard' or 'recursive'.
    """
    import requests, re
    from bs4 import BeautifulSoup

    from src.core.site_url import get_base_url, get_host
    base = get_base_url()
    full_url = base + entry_url

    s = requests.Session()
    s.cookies.set('PHPSESSID', session_cookie, domain=get_host())

    resp = s.get(full_url, timeout=30)
    html = resp.text

    # Recursive products (RSAS/NF) have links that don't follow strict version→pkg hierarchy
    # Standard products have distinct "package type" links (sys/rule/nti/...)
    pkg_type_indicators = {'sys', 'rule', 'nti', 'av', 'apprule', 'url', 'wcs', 'judge', 'geo'}
    link_texts = set()
    for a in BeautifulSoup(html, 'html.parser').find_all('a', href=True):
        link_texts.add(a.get_text(strip=True).lower())

    matched = link_texts & pkg_type_indicators
    if matched:
        return 'standard'
    return 'recursive'


# ── Snapshot ─────────────────────────────────────────────────

SCHEMA_SNAPSHOT = """
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES content_sources(id),
    product_name TEXT NOT NULL,
    version_branch TEXT NOT NULL,
    package_type TEXT NOT NULL,
    file_name TEXT NOT NULL,
    package_version TEXT DEFAULT '',
    md5_hash TEXT NOT NULL,
    file_size INTEGER DEFAULT 0,
    description_raw TEXT DEFAULT '',
    description_parsed TEXT DEFAULT '{}',
    min_sys_version TEXT DEFAULT '',
    restart_required INTEGER DEFAULT 0,
    urgency TEXT DEFAULT 'normal' CHECK(urgency IN ('normal', 'high', 'critical')),
    download_id INTEGER DEFAULT 0,
    published_at TEXT DEFAULT '',
    first_seen_at TEXT DEFAULT (datetime('now')),
    last_seen_at TEXT DEFAULT (datetime('now')),
    status TEXT DEFAULT 'active' CHECK(status IN ('active', 'superseded', 'withdrawn')),
    rollback_confirmed_at TEXT,
    page_hash TEXT DEFAULT '',
    prev_page_hash TEXT DEFAULT '',
    source_url TEXT DEFAULT '',
    path_id TEXT DEFAULT '',
    rollback_cycles INTEGER DEFAULT 0
)
"""

# Indexes
SNAPSHOT_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_snapshots_source ON snapshots(source_id)",
    "CREATE INDEX IF NOT EXISTS idx_snapshots_product ON snapshots(product_name, version_branch)",
    "CREATE INDEX IF NOT EXISTS idx_snapshots_status ON snapshots(status)",
    "CREATE INDEX IF NOT EXISTS idx_snapshots_md5 ON snapshots(md5_hash)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_snapshots_unique ON snapshots(source_id, source_url, path_id, file_name, md5_hash) WHERE status='active'",
    # 2026-07-22 复合索引 — save_snapshot 第二查 (sid,url,path_id,status) 走这条
    # 不加这条的话,第二查会退化成 idx_snapshots_source 单列索引然后扫 status
    "CREATE INDEX IF NOT EXISTS idx_snapshots_url_status ON snapshots(source_id, source_url, path_id, status)",
]


def create_tables(db):
    db.execute(SCHEMA_CONTENT_SOURCE)
    db.execute(SCHEMA_SNAPSHOT)
    for idx in SNAPSHOT_INDEXES:
        db.execute(idx)

    # Migration: add prev_page_hash column if missing (added in later schema versions)
    _add_column_if_missing(db, 'snapshots', 'prev_page_hash', 'TEXT DEFAULT ''')
    _add_column_if_missing(db, 'snapshots', 'path_id', 'TEXT DEFAULT ''')
    _add_column_if_missing(db, 'snapshots', 'rollback_cycles', 'INTEGER DEFAULT 0')


def _add_column_if_missing(db, table: str, column: str, definition: str):
    """Add a column only if it doesn't already exist (-safe for existing DBs)."""
    existing = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
    if column not in existing:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


# 回填抑制窗口：发布时间比「开始监控该路径」还早 N 天以上 → 历史包，
# 入库但不判 NEW、不推送（解析器升级后首次看到的历史包不再刷屏）。
BACKFILL_GRACE_DAYS = 7
# 同批次判定：同一发布日（北京时间）内发布的多个文件视为同一批，
# 都保留 active；发布日更早的包标记 superseded（已替代）。
# 之前按「与最新包相差 ≤7 天」判定，周更产品（如 UTS 规则库，间隔 5~7 天）
# 会把上一版也当成同批，同一路径下出现两条「最新包」。
RELEASE_BATCH_TZ_HOURS = 8


def _norm_ts(value) -> str:
    """统一成 'YYYY-MM-DD HH:MM:SS'，便于跨格式比较（DB 里 'T'/空格两种都有）。"""
    if not value:
        return ''
    return str(value).strip().replace('T', ' ')[:19]


def _parse_ts(value):
    from datetime import datetime
    v = _norm_ts(value)
    if not v:
        return None
    try:
        return datetime.fromisoformat(v)
    except ValueError:
        return None


def _release_day(value):
    """发布时间换算成北京时间后的日期，用作「同批发布」的判定键。"""
    from datetime import timedelta
    dt = value if hasattr(value, 'date') else _parse_ts(value)
    if not dt:
        return None
    return (dt + timedelta(hours=RELEASE_BATCH_TZ_HOURS)).date()


def save_snapshot(snap: dict) -> int:
    """Insert or update a snapshot. Match on unique key. Returns snapshot id.

    Three-tier identity matching (2026-07-22):
      1. active 命中 → UPDATE (first_seen 保留, last_seen=now)
         → detector 判 UNCHANGED → 不推 NEW ✓
      2. superseded/withdrawn 命中 (第二查,仅当 1 没命中)
         → UPDATE 但 status 按 old_status 决定:
              withdrawn  → 保持 withdrawn(撤回不复活)
              superseded → active(本次重现且仍是新包) / superseded(仍是老包)
         → first_seen 保留, last_seen=now
         → detector 判 UNCHANGED → 不推 NEW ✓
      3. 都没命中 → INSERT
         → 真新包: first_seen=last_seen=now → detector 判 NEW ✓
         → 历史回填(发布时间早于本路径开始监控): first_seen=published_at
           → detector 判 UNCHANGED,不推送 ✓
         → 冒泡接位者(is_resurrection): first_seen=cycle_resurrect_ts → UNCHANGED ✓

    多包页语义:
      - 同一路径（同 URL）里只有「最新一个发布日」的包保持 active；
        发布日更早的（典型是旧解析器漏掉、现在才被全表解析看到的历史包，
        或周更产品的上一版）以 superseded 入库，不推 NEW。
      - 同一发布日发布多个包（如 x86/ARM 双架构）全部 active、都判 NEW。
    """
    import json
    from datetime import datetime, timedelta
    from src.models.database import execute, query

    # ── Defensive guard: skip "half-parsed" items (file_name empty but md5 present) ──
    if not snap.get('file_name', ''):
        return 0

    desc_parsed = snap.get('description_parsed', {})
    if not isinstance(desc_parsed, str):
        desc_parsed = json.dumps(desc_parsed, ensure_ascii=False)

    source_id = snap.get('source_id', 0)
    source_url = snap.get('source_url', '')
    path_id = snap.get('path_id', '')
    pub = _norm_ts(snap.get('published_at', ''))
    pub_dt = _parse_ts(pub)

    # ── 路径上下文: 开始监控时间 + 当前最新 active 包的发布时间 ──────
    path_row = query(
        """SELECT MIN(first_seen_at) AS watch_start,
                  MAX(CASE WHEN status = 'active' AND published_at <> ''
                           THEN published_at END) AS max_pub
           FROM snapshots
           WHERE source_id = ? AND source_url = ? AND path_id = ?""",
        (source_id, source_url, path_id))[0]
    watch_start = _parse_ts(path_row['watch_start']) if path_row else None
    max_pub = _norm_ts(path_row['max_pub']) if path_row else ''

    # 历史回填：发布时间早于开始监控该路径，或早于当前时间一个宽限期。
    # 后者覆盖「首次接入某路径，整页都是历史包」——此时 watch_start 还不存在，
    # 不能让路径里最新那个老包以 NEW 推送（线上首轮实测仍有 2010 年的包被推）。
    is_backfill = bool(
        pub_dt and pub_dt < (watch_start or datetime.utcnow())
        - timedelta(days=BACKFILL_GRACE_DAYS))

    # 比路径内最新 active 包早一个发布日 → 已是上一批，不能算 active/最新
    target_status = 'active'
    if pub_dt and max_pub:
        max_dt = _parse_ts(max_pub)
        if max_dt and _release_day(pub_dt) < _release_day(max_dt):
            target_status = 'superseded'

    # ── 第一查: active (高频路径,99% 命中这里) ─────────────────────
    existing_active = query(
        """SELECT id, first_seen_at FROM snapshots
           WHERE source_id = ? AND source_url = ? AND path_id = ?
             AND file_name = ? AND md5_hash = ? AND status = 'active'""",
        (source_id, source_url, path_id, snap.get('file_name', ''), snap['md5_hash'])
    )

    # ── 第二查: superseded/withdrawn (第一查没命中时) ─────
    # 处理: 老 superseded 冒泡(场景 1) + 撤回撤销(同 md5 又挂上)
    # 2026-07-27: 移除 rollback (跨 cycle 累积确认分支已删除,见 change.py A 方案)
    existing_other = None
    if not existing_active:
        existing_other = query(
            """SELECT id, status, first_seen_at FROM snapshots
               WHERE source_id = ? AND source_url = ? AND path_id = ?
                 AND file_name = ? AND md5_hash = ?
                 AND status IN ('superseded','withdrawn')""",
            (source_id, source_url, path_id, snap.get('file_name', ''), snap['md5_hash'])
        )

    if existing_active:
        sid = existing_active[0]['id']
        execute("""
            UPDATE snapshots SET
                version_branch = ?, package_type = ?,
                file_name = ?, package_version = ?, file_size = ?,
                description_raw = ?, description_parsed = ?,
                min_sys_version = ?, restart_required = ?, urgency = ?,
                download_id = ?, published_at = ?, last_seen_at = datetime('now'),
                status = ?, rollback_cycles = 0, page_hash = ?, source_url = ?
            WHERE id = ?
        """, (
            snap.get('version_branch', ''), snap.get('package_type', ''),
            snap.get('file_name', ''), snap.get('package_version', ''), snap.get('file_size', 0),
            snap.get('description_raw', ''),
            desc_parsed, snap.get('min_sys_version', ''),
            int(snap.get('restart_required', False)),
            snap.get('urgency', 'normal'), snap.get('download_id', 0),
            snap.get('published_at', ''), target_status, snap.get('page_hash', ''),
            source_url,
            sid
        ))
    elif existing_other:
        sid = existing_other[0]['id']
        old_status = existing_other[0]['status']
        # 撤回不复活；superseded 只有仍是当前批次/最新包时才恢复 active
        new_status = 'withdrawn' if old_status == 'withdrawn' else target_status
        execute("""
            UPDATE snapshots SET
                version_branch = ?, package_type = ?,
                file_name = ?, package_version = ?, file_size = ?,
                description_raw = ?, description_parsed = ?,
                min_sys_version = ?, restart_required = ?, urgency = ?,
                download_id = ?, published_at = ?, last_seen_at = datetime('now'),
                status = ?, rollback_cycles = 0, page_hash = ?, source_url = ?
            WHERE id = ?
        """, (
            snap.get('version_branch', ''), snap.get('package_type', ''),
            snap.get('file_name', ''), snap.get('package_version', ''), snap.get('file_size', 0),
            snap.get('description_raw', ''),
            desc_parsed, snap.get('min_sys_version', ''),
            int(snap.get('restart_required', False)),
            snap.get('urgency', 'normal'), snap.get('download_id', 0),
            snap.get('published_at', ''), new_status, snap.get('page_hash', ''),
            source_url,
            sid
        ))
    else:
        # ── 第三段: INSERT ──────────────────────────────────────────
        # first_seen_at 默认 datetime('now')（真新包 → detector 判 NEW）；
        # 历史回填用 published_at，冒泡接位者用 cycle_resurrect_ts（两者都不推 NEW）。
        first_seen_override = None
        if snap.get('is_resurrection') and snap.get('cycle_resurrect_ts'):
            first_seen_override = snap['cycle_resurrect_ts']
        elif is_backfill:
            first_seen_override = pub

        sid = execute("""
            INSERT INTO snapshots
            (source_id, product_name, version_branch, package_type,
             file_name, package_version, md5_hash, file_size,
             description_raw, description_parsed, min_sys_version,
             restart_required, urgency, download_id, published_at, page_hash, source_url, path_id,
             status, first_seen_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, COALESCE(?, datetime('now')), datetime('now'))
        """, (
            snap['source_id'], snap['product_name'], snap['version_branch'],
            snap['package_type'], snap.get('file_name', ''),
            snap.get('package_version', ''), snap['md5_hash'], snap.get('file_size', 0),
            snap.get('description_raw', ''), desc_parsed, snap.get('min_sys_version', ''),
            int(snap.get('restart_required', False)),
            snap.get('urgency', 'normal'), snap.get('download_id', 0),
            snap.get('published_at', ''), snap.get('page_hash', ''),
            snap.get('source_url', ''), snap.get('path_id', ''),
            target_status, first_seen_override,
        ))

    # 保存了最新包 → 同路径更早发布日的 active 行降级（同一发布日的同批多文件保留）。
    # 不按固定天数窗口：周更产品间隔 5~7 天，按天数会把上一版留在「最新包」。
    if sid and target_status == 'active' and pub_dt:
        newest_day = _release_day(pub_dt).isoformat()
        execute("""
            UPDATE snapshots SET status = 'superseded'
            WHERE source_id = ? AND source_url = ? AND path_id = ?
              AND status = 'active' AND id <> ?
              AND published_at <> ''
              AND date(published_at, ?) < ?
        """, (source_id, source_url, path_id, sid,
              f'+{RELEASE_BATCH_TZ_HOURS} hours', newest_day))

    return sid


# 2026-07-27: 删除 mark_rollback_pending 跨 cycle 累积确认分支
# (ad203e5 设计意图保留,但 seen_ids 错位 + DB 永远没真写过 rollback 状态;
#  撤回事件统一改走 collector 当场识别 → status='withdrawn' 路径)


def reconcile_release_batches() -> int:
    """把每个路径的 active 快照收敛到最新一个发布日。

    判定口径从「相差 ≤7 天」改为「同一发布日」后，存量库里同一路径可能留下
    多条 active（如 UTS 规则库周更，上一版与新包只隔 5 天）。启动时跑一次，
    只降级发布日更早的行，不改 first_seen/delivery 记录。
    """
    from src.models.database import execute_rowcount, query

    groups = query("""
        SELECT source_id, source_url, path_id,
               MAX(date(published_at, ?)) AS newest_day
        FROM snapshots
        WHERE status = 'active' AND published_at <> ''
        GROUP BY source_id, source_url, path_id
        HAVING COUNT(*) > 1
    """, (f'+{RELEASE_BATCH_TZ_HOURS} hours',))
    total = 0
    for g in groups:
        total += execute_rowcount("""
            UPDATE snapshots SET status = 'superseded'
            WHERE source_id = ? AND source_url = ? AND path_id = ?
              AND status = 'active' AND published_at <> ''
              AND date(published_at, ?) < ?
        """, (g['source_id'], g['source_url'], g['path_id'],
              f'+{RELEASE_BATCH_TZ_HOURS} hours', g['newest_day']))
    return total


def get_active_snapshots(source_id: int) -> list:
    from src.models.database import query
    return query(
        "SELECT * FROM snapshots WHERE source_id = ? AND status = 'active' ORDER BY product_name, version_branch",
        (source_id,)
    )


def get_snapshot(snapshot_id: int) -> dict | None:
    from src.models.database import query
    rows = query("SELECT * FROM snapshots WHERE id = ?", (snapshot_id,))
    return rows[0] if rows else None


def get_new_since(since: str) -> list:
    from src.models.database import query
    return query("SELECT * FROM snapshots WHERE first_seen_at > ? AND status = 'active' ORDER BY first_seen_at DESC", (since,))


def collection_baseline_ready(is_running: bool = False) -> bool:
    """是否已有一轮完整采集可作订阅基线。

    优先看 quick/full cycle 完成标记（只在整轮检测结束后写入）。
    旧库没有完成标记时回退到「已有快照」，但采集进行中不认快照——
    首轮采集会边采边写快照，此时建规则仍会把存量包当新增推送。
    """
    from src.models.database import query
    markers = query(
        "SELECT 1 FROM system_settings "
        "WHERE key IN ('last_quick_scan_at', 'last_full_scan_at') AND value <> '' LIMIT 1"
    )
    if markers:
        return True
    if is_running:
        return False
    return bool(query("SELECT 1 FROM snapshots LIMIT 1"))


def get_latest_by_product(source_id: int) -> list:
    """Get the latest snapshot for each product/version/package_type combo."""
    from src.models.database import query
    return query("""
        SELECT s.* FROM snapshots s
        INNER JOIN (
            SELECT product_name, version_branch, package_type, MAX(last_seen_at) as max_ts
            FROM snapshots WHERE source_id = ? AND status = 'active'
            GROUP BY product_name, version_branch, package_type
        ) latest ON s.product_name = latest.product_name 
            AND s.version_branch = latest.version_branch 
            AND s.package_type = latest.package_type
            AND s.last_seen_at = latest.max_ts
        WHERE s.source_id = ? AND s.status = 'active'
    """, (source_id, source_id))
