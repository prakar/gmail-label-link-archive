"""HTTP JSON sources that only ever show "what is on right now": remembered in SQLite and written as a rolling RSS feed.

Configured under "http_sources" in accounts.json (no Gmail needed). Each fetch adds the stories not seen before, keeps the newest
`keep`, and rewrites OUT_DIR/<source>.xml. FAILS LOUDLY: if every endpoint fails or returns no usable story, the command exits
non-zero and the last good feed is left untouched."""
import json, os, re, sys, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone

from . import feeds

MAX_BYTES = 5_000_000
DEFAULTS = {'items_path': ['recommendations', 'data', 'items', 'stories'], 'keep': 300, 'timeout': 20,
            'strip_param_prefixes': ['utm_', 'fbclid', 'gclid', 'src'], 'user_agent': 'linkarchive-rolling/1.0 (personal feed reader)'}
SCHEMA = '''CREATE TABLE IF NOT EXISTS rolling_items(source TEXT NOT NULL, url TEXT NOT NULL, title TEXT NOT NULL, domain TEXT, excerpt TEXT,
            published TEXT, first_seen TEXT NOT NULL, PRIMARY KEY (source, url));'''


def http_json(url, ua, timeout):
    req = urllib.request.Request(url, headers={'User-Agent': ua, 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES: raise ValueError('response too large')
        return r.status, json.loads(body.decode('utf-8'))


def to_iso(stamp):
    try:
        n = float(stamp)
        if n > 1e11: n /= 1000                                   # milliseconds
        return datetime.fromtimestamp(n, timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return ''


def clean_url(url, prefixes):
    u = urllib.parse.urlparse(url)
    keep = [(k, v) for k, v in urllib.parse.parse_qsl(u.query) if not k.lower().startswith(tuple(prefixes))]
    return urllib.parse.urlunparse((u.scheme, u.netloc, u.path, u.params, urllib.parse.urlencode(keep), ''))


def stories_of(data, cfg):
    """Tolerant of several shapes: a bare list, or an object holding the list under one of cfg['items_path']."""
    rows = data if isinstance(data, list) else next((data[k] for k in cfg['items_path'] if isinstance(data, dict) and isinstance(data.get(k), list)), [])
    out = []
    for it in rows:
        if not isinstance(it, dict): continue
        url = clean_url(str(it.get('url') or it.get('rawUrl') or it.get('resolved_url') or '').strip(), cfg['strip_param_prefixes'])
        title = str(it.get('title') or '').strip()
        if not url.startswith(('http://', 'https://')) or not title: continue                  # fail closed on odd schemes
        stamp = it.get('published_timestamp') or it.get('publishedTimestamp') or it.get('time_to_read_timestamp')
        out.append({'url': url, 'title': title, 'published': to_iso(stamp), 'excerpt': str(it.get('excerpt') or it.get('description') or '').strip(),
                    'domain': str(it.get('domain') or it.get('publisher') or urllib.parse.urlparse(url).hostname or '').strip()})
    return out


def fetch_stories(cfg, probe=False, get=None):
    """-> (stories, endpoint). Tries each endpoint, then the same without the optional region/count parameters."""
    get = get or http_json; params = {k: urllib.parse.quote(str(v)) for k, v in cfg.get('params', {}).items()}; last = None
    for ep in cfg['endpoints']:
        full = ep.format(**params)
        for url in dict.fromkeys([full, re.sub(r'&(region|count)=[^&]*', '', full)]):
            try:
                status, data = get(url, cfg['user_agent'], cfg['timeout']); found = stories_of(data, cfg)
                if probe:
                    print(f'GET {url}\n  status {status}; keys: {list(data)[:12] if isinstance(data, dict) else "list"}; {len(found)} usable stories')
                    if found: print('  first story:', json.dumps(found[0], ensure_ascii=False)[:400])
                if found: return found, url
                last = f'{url}: answered but had no usable stories'
            except (urllib.error.URLError, ValueError, TimeoutError, OSError) as e:
                last = f'{url}: {type(e).__name__}: {e}'
                if probe: print(f'GET {url}\n  failed: {e}')
    return [], last


def seed_from_state(db, source, path):
    """One-time import of an older script's JSON state ({url: story}) so the feed keeps its history and first-seen dates."""
    if db.execute('SELECT 1 FROM rolling_items WHERE source=?', (source,)).fetchone() or not path: return 0
    try: state = json.load(open(path, encoding='utf-8'))
    except (OSError, ValueError): return 0
    n = 0
    for u, s in state.items():
        if isinstance(s, dict) and s.get('title') and s.get('first_seen'):
            db.execute('INSERT OR IGNORE INTO rolling_items VALUES (?,?,?,?,?,?,?)', (source, u, s['title'], s.get('domain', ''), s.get('excerpt', ''), s.get('published', ''), s['first_seen'])); n += 1
    db.commit(); return n


def feed_items(rows):
    return [{'title': t + (f' ({d})' if d else ''), 'link': u, 'guid': u, 'date': datetime.fromisoformat(fs), 'summary': ex} for u, t, d, ex, fs in rows]


def run(db, entry, out_dir, probe=False, get=None):
    """Fetch one http source. Returns (new, kept). Exits non-zero (and writes nothing) if nothing usable came back."""
    cfg = {**DEFAULTS, **entry}; src = cfg['source']; db.executescript(SCHEMA)
    for need in ('source', 'endpoints', 'title'):
        if not cfg.get(need): sys.exit(f'http source is missing "{need}" in accounts.json.')
    stories, used = fetch_stories(cfg, probe, get)
    if probe: return 0, 0
    if not stories: sys.exit(f'[{src}] FAILED: no stories fetched; the last good feed is untouched. Last problem: {used}')
    seed_from_state(db, src, cfg.get('seed_state_file') and os.path.expanduser(cfg['seed_state_file']))
    now, new = datetime.now(timezone.utc).isoformat(), 0
    for s in stories:
        cur = db.execute('INSERT OR IGNORE INTO rolling_items VALUES (?,?,?,?,?,?,?)', (src, s['url'], s['title'], s['domain'], s['excerpt'], s['published'], s['published'] or now))
        new += cur.rowcount
    db.execute('DELETE FROM rolling_items WHERE source=? AND url NOT IN (SELECT url FROM rolling_items WHERE source=? ORDER BY first_seen DESC, url LIMIT ?)', (src, src, int(cfg['keep'])))
    db.commit()
    rows = db.execute('SELECT url,title,domain,excerpt,first_seen FROM rolling_items WHERE source=? ORDER BY first_seen DESC, url', (src,)).fetchall()
    feeds.write_atomic(os.path.join(out_dir, f'{src}.xml'),
                       feeds.rss(cfg['title'], cfg.get('link', ''), cfg.get('description', ''), feed_items(rows)))
    return new, len(rows)
