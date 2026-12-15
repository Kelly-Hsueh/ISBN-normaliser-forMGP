#!/usr/bin/env python3
"""SQLite snapshot cache for transcludedin pages."""
from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DB_PATH = Path("data/wikibot.db")

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS pages (
    page_id INTEGER PRIMARY KEY,
    ns INTEGER NOT NULL,
    title TEXT NOT NULL,
    latest_revision_id INTEGER NOT NULL,
    wiki_sha1 TEXT,
    content TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class CachedPage:
    page_id: int
    ns: int
    title: str
    latest_revision_id: int
    wiki_sha1: str | None
    content: str


def compute_content_sha1(text: str) -> str:
    """Return the lowercase hex SHA-1 digest matching MediaWiki rvprop=sha1."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def init_db(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open or create the SQLite cache database and ensure schema exists."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=DELETE;")
    conn.execute(_SCHEMA_SQL)
    conn.commit()
    return conn


def close_db(conn: sqlite3.Connection) -> None:
    """Verify database integrity and close the SQLite connection."""
    try:
        row = conn.execute("PRAGMA integrity_check;").fetchone()
        status = row[0] if row else None
        if status != "ok":
            raise RuntimeError(f"SQLite integrity_check failed: {status!r}")
    finally:
        conn.close()


def is_cache_empty(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT 1 FROM pages LIMIT 1;").fetchone()
    return row is None


def load_cached_pages(conn: sqlite3.Connection) -> dict[int, CachedPage]:
    """Load all cached page records keyed by page_id."""
    cursor = conn.execute(
        "SELECT page_id, ns, title, latest_revision_id, wiki_sha1, content "
        "FROM pages;")
    pages: dict[int, CachedPage] = {
        page_id:
        CachedPage(
            page_id=page_id,
            ns=ns,
            title=title,
            latest_revision_id=revid,
            wiki_sha1=wiki_sha1,
            content=content,
        )
        for page_id, ns, title, revid, wiki_sha1, content in cursor
    }
    return pages


def iter_cached_pages(conn: sqlite3.Connection) -> list[CachedPage]:
    """Return all cached pages ordered by page_id for offline processing."""
    cursor = conn.execute(
        "SELECT page_id, ns, title, latest_revision_id, wiki_sha1, content "
        "FROM pages ORDER BY page_id;")
    return [
        CachedPage(
            page_id=page_id,
            ns=ns,
            title=title,
            latest_revision_id=revid,
            wiki_sha1=wiki_sha1,
            content=content,
        ) for page_id, ns, title, revid, wiki_sha1, content in cursor
    ]


def upsert_page(
    conn: sqlite3.Connection,
    *,
    page_id: int,
    ns: int,
    title: str,
    latest_revision_id: int,
    wiki_sha1: str | None,
    content: str,
    commit: bool = True,
) -> None:
    conn.execute(
        """
        INSERT INTO pages (
            page_id, ns, title, latest_revision_id, wiki_sha1, content
        )
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(page_id) DO UPDATE SET
            ns = excluded.ns,
            title = excluded.title,
            latest_revision_id = excluded.latest_revision_id,
            wiki_sha1 = excluded.wiki_sha1,
            content = excluded.content;
        """,
        (page_id, ns, title, latest_revision_id, wiki_sha1, content),
    )
    if commit:
        conn.commit()


def upsert_pages_batch(
    conn: sqlite3.Connection,
    rows: list[tuple[int, int, str, int, str | None, str]],
) -> None:
    if not rows:
        return
    conn.executemany(
        """
        INSERT INTO pages (
            page_id, ns, title, latest_revision_id, wiki_sha1, content
        )
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(page_id) DO UPDATE SET
            ns = excluded.ns,
            title = excluded.title,
            latest_revision_id = excluded.latest_revision_id,
            wiki_sha1 = excluded.wiki_sha1,
            content = excluded.content;
        """,
        rows,
    )
    conn.commit()


def update_page_metadata_batch(
    conn: sqlite3.Connection,
    rows: list[tuple[int, str, int, int]],
) -> None:
    """Update (ns, title, latest_revision_id) for unchanged-content pages.

    Each tuple in *rows* is (ns, title, latest_revision_id, page_id).
    """
    if not rows:
        return
    conn.executemany(
        """
        UPDATE pages
        SET ns = ?, title = ?, latest_revision_id = ?
        WHERE page_id = ?;
        """,
        rows,
    )
    conn.commit()


def delete_stale_pages(
    conn: sqlite3.Connection,
    active_page_ids: set[int],
) -> int:
    """Delete cached pages whose page_id is not in *active_page_ids*."""
    cached_ids = {
        row[0]
        for row in conn.execute("SELECT page_id FROM pages;").fetchall()
    }
    stale_ids = sorted(cached_ids - active_page_ids)
    if not stale_ids:
        return 0
    conn.executemany(
        "DELETE FROM pages WHERE page_id = ?;",
        [(pid, ) for pid in stale_ids],
    )
    conn.commit()
    return len(stale_ids)
