"""Ranked full-text search over the stored links, with SQLite FTS5 (standard library only).

The index table `links_fts` lives in the same database file, rowid = links.id. It is rebuilt from scratch by refresh_index() (about a second
for 20,000 links), which the CLI calls after build, update and reextract. search() only reads, so it can run on a read-only connection."""
import re
import sqlite3
from html import escape
from urllib.parse import urlparse

MARK_OPEN, MARK_CLOSE = '\x01', '\x02'          # sentinels: the text is HTML-escaped first, then these become <mark> tags
TOKENIZER = "porter unicode61 remove_diacritics 2"


def has_index(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='links_fts'").fetchone() is not None


def refresh_index(db):
    """Rebuild the whole index. Returns the number of links indexed."""
    db.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS links_fts USING fts5(title, blurb, author, publication, host, subject, tokenize='{TOKENIZER}')")
    db.execute('DELETE FROM links_fts')
    rows = db.execute('''SELECT l.id, l.title, l.blurb, l.author, l.publication, COALESCE(NULLIF(r.target, ''), l.url), i.subject
                         FROM links l JOIN issues i ON i.id = l.issue_id
                         LEFT JOIN resolutions r ON r.rkey = l.rkey AND r.status = 'ok' AND l.rkey != ''
                      ''').fetchall()
    db.executemany('INSERT INTO links_fts(rowid, title, blurb, author, publication, host, subject) VALUES (?,?,?,?,?,?,?)',
                   [(i, t or '', b or '', a or '', p or '', (urlparse(h or '').hostname or '').removeprefix('www.'), s or '') for i, t, b, a, p, h, s in rows])
    db.commit()
    return len(rows)


def fts_query(text):
    """Free text to a safe FTS5 expression: words ANDed, the last one a prefix ('orch' finds orchards). Empty if no words."""
    words = re.findall(r'\w+', text or '', re.UNICODE)[:12]
    if not words: return ''
    return ' '.join([f'"{w}"' for w in words[:-1]] + [f'"{words[-1]}"*'])


def _html(text):
    return escape(text or '').replace(MARK_OPEN, '<mark>').replace(MARK_CLOSE, '</mark>')


def search(db, text, kinds=None, source=None, limit=50):
    """Best matches first. Each result: dict with kind, href, day, subject, source, author, publication, published, flag, title_html, snippet_html
    (both HTML-safe, matches wrapped in <mark>). Returns [] for an empty or unusable query or when the index was never built."""
    q = fts_query(text)
    if not q or not has_index(db): return []
    sql = '''SELECT l.kind, l.title, COALESCE(NULLIF(r.target, ''), l.url), substr(i.date, 1, 10), i.subject, i.source, l.author, l.publication, l.published, l.flag,
                    highlight(links_fts, 0, ?, ?), snippet(links_fts, 1, ?, ?, ' ... ', 28)
             FROM links_fts f JOIN links l ON l.id = f.rowid JOIN issues i ON i.id = l.issue_id
             LEFT JOIN resolutions r ON r.rkey = l.rkey AND r.status = 'ok' AND l.rkey != ''
             WHERE links_fts MATCH ?'''
    args = [MARK_OPEN, MARK_CLOSE, MARK_OPEN, MARK_CLOSE, q]
    if source: sql += ' AND i.source = ?'; args.append(source)
    if kinds: sql += f' AND l.kind IN ({",".join("?" * len(kinds))})'; args += list(kinds)
    sql += ' ORDER BY bm25(links_fts, 8.0, 2.0, 3.0, 3.0, 1.0, 0.5), i.date DESC LIMIT ?'; args.append(limit)
    try:
        rows = db.execute(sql, args).fetchall()
    except sqlite3.OperationalError:
        return []
    keys = ('kind', 'title', 'href', 'day', 'subject', 'source', 'author', 'publication', 'published', 'flag')
    out = []
    for r in rows:
        d = dict(zip(keys, r[:10])); d['title_html'] = _html(r[10]); d['snippet_html'] = _html(r[11])
        out.append(d)
    return out
