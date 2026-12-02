import json
import re
import sqlite3
from pathlib import Path
from urllib.parse import urlparse

DB_PATH = Path(__file__).resolve().parent / "search.db"


def canonical_page_key(url):
    segment = urlparse(url).path.rstrip("/").rsplit("/", 1)[-1]
    match = re.fullmatch(r"(\d{4}\.\d{4,5})(?:v\d+)?", segment)
    return match.group(1) if match else url


def get_connection():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_connection() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS pages (
            url TEXT PRIMARY KEY, title TEXT NOT NULL, content TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '', headings TEXT NOT NULL DEFAULT '[]',
            content_type TEXT NOT NULL DEFAULT 'text/html', last_crawled TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        cols = {r[1] for r in conn.execute("PRAGMA table_info(pages)")}
        for name, definition in {
            "description": "TEXT NOT NULL DEFAULT ''", "headings": "TEXT NOT NULL DEFAULT '[]'",
            "content_type": "TEXT NOT NULL DEFAULT 'text/html'", "last_crawled": "TEXT NOT NULL DEFAULT ''"
        }.items():
            if name not in cols:
                conn.execute(f"ALTER TABLE pages ADD COLUMN {name} {definition}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pages_crawled ON pages(last_crawled)")
        conn.execute("UPDATE pages SET last_crawled=CURRENT_TIMESTAMP WHERE last_crawled=''")
        conn.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(
            url UNINDEXED, title, description, headings, content,
            tokenize='unicode61 remove_diacritics 2')""")
        if conn.execute("SELECT count(*) FROM pages_fts").fetchone()[0] != conn.execute("SELECT count(*) FROM pages").fetchone()[0]:
            conn.execute("DELETE FROM pages_fts")
            conn.execute("""INSERT INTO pages_fts(rowid,url,title,description,headings,content)
                SELECT rowid,url,title,description,headings,content FROM pages""")


def insert_page(url, title, content, description="", headings=None, content_type="text/html"):
    with get_connection() as conn:
        conn.execute("""INSERT INTO pages (url,title,content,description,headings,content_type,last_crawled)
            VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP) ON CONFLICT(url) DO UPDATE SET
            title=excluded.title, content=excluded.content, description=excluded.description,
            headings=excluded.headings, content_type=excluded.content_type, last_crawled=CURRENT_TIMESTAMP""",
            (url, title or url, content or "", description or "", json.dumps(headings or []), content_type))
        rowid = conn.execute("SELECT rowid FROM pages WHERE url=?", (url,)).fetchone()[0]
        conn.execute("DELETE FROM pages_fts WHERE rowid=?", (rowid,))
        conn.execute("INSERT INTO pages_fts(rowid,url,title,description,headings,content) VALUES (?,?,?,?,?,?)",
                     (rowid, url, title or url, description or "", " ".join(headings or []), content or ""))


def search_fts5(query, limit=100):
    """Rank matching pages with SQLite FTS5 BM25; title matches weigh most."""
    terms = re.findall(r"[\w]{2,}", query, flags=re.UNICODE)
    if not terms:
        return []
    match_query = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
    with get_connection() as conn:
        rows = conn.execute("""SELECT url FROM pages_fts WHERE pages_fts MATCH ?
            ORDER BY bm25(pages_fts, 0, 8, 3, 2, 1), url LIMIT ?""",
            (match_query, max(1, int(limit)))).fetchall()
    return [row[0] for row in rows]


def get_all_pages():
    with get_connection() as conn:
        rows = conn.execute("SELECT url,title,content,description,headings,content_type FROM pages").fetchall()
    return [(r["url"], r["title"], " ".join([r["content"], r["description"], " ".join(json.loads(r["headings"]))])) for r in rows]


def get_pages(urls):
    if not urls: return []
    with get_connection() as conn:
        rows = conn.execute(f"SELECT * FROM pages WHERE url IN ({','.join('?' for _ in urls)})", urls).fetchall()
    found = {r["url"]: {**dict(r), "headings": json.loads(r["headings"])} for r in rows}
    results, seen = [], set()
    for url in urls:
        if url not in found:
            continue
        key = canonical_page_key(url)
        if key not in seen:
            seen.add(key)
            results.append(found[url])
    return results


def filter_pages(pages, domain="", since=""):
    domain = domain.lower().strip()
    since = since.strip()
    if since:
        try:
            from datetime import date
            date.fromisoformat(since)
        except ValueError:
            since = ""
    return [p for p in pages if (not domain or domain in p["url"].lower()) and
            (not since or p.get("last_crawled", "")[:10] >= since)]


def prune_stale(days=30):
    with get_connection() as conn:
        stale = [row[0] for row in conn.execute("SELECT url FROM pages WHERE last_crawled < datetime('now', ?)",
                                                (f"-{int(days)} days",))]
        conn.executemany("DELETE FROM pages_fts WHERE url=?", [(url,) for url in stale])
        cur = conn.execute("DELETE FROM pages WHERE last_crawled < datetime('now', ?)", (f"-{int(days)} days",))
        return cur.rowcount


init_db()
