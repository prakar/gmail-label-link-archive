"""Command line: python3 -m linkarchive <command>. Run with -h for the commands."""
import argparse, email, os, sys
from datetime import datetime
from email import policy

from . import archive, feeds, rolling, search, site
from .config import Config, DEFAULT_DIR

HELP = '''commands
  backfill [--limit N]   read each configured label (read-only IMAP, newest first), store what is not stored yet. Resumable.
  resolve  [--limit N] [--delay S] [--retry-errors] [--all-kinds]
                         follow each distinct tracking link ONE hop (only for profiles with [resolve] hosts) and record the target.
                         --all-kinds also follows footer, puzzle and issue links (normally only the profile's [kinds] resolve list).
  build                  write OUT_DIR/archive/index.html and two RSS feeds per source
  update                 backfill the newest 30 + resolve + build (the cron command)
  reextract              redo link extraction from stored HTML after editing a profile
  stats                  counts per year and kind
  ingest FILE.eml ...    store saved emails (needs --source); no Gmail needed
  fetch [--probe]        fetch the "http_sources" of accounts.json (JSON stories, no Gmail) into a rolling feed OUT_DIR/<source>.xml.
                         Exits non-zero, leaving the last good feed untouched, if nothing usable comes back. --probe prints what each
                         endpoint returns and writes nothing.
  search WORDS ...       ranked full-text search of the stored links (SQLite FTS5); --kind K (repeatable), --source ID, --limit N (default 20).
                         The index is rebuilt by build, update and reextract.
'''


def main(argv=None):
    ap = argparse.ArgumentParser(prog='linkarchive', description='Build a searchable link archive from newsletters in your Gmail labels.',
                                 epilog=HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('cmd', choices=['backfill', 'resolve', 'build', 'update', 'reextract', 'stats', 'ingest', 'search', 'fetch'])
    ap.add_argument('files', nargs='*', help='ingest: .eml files; search: the query words')
    ap.add_argument('--kind', action='append', help='search: only this kind (repeatable); default: the profile kinds that go into the feed')
    ap.add_argument('--config', default=DEFAULT_DIR, help='config folder (default ./config)')
    ap.add_argument('--source', help='limit to one label entry (its "source" id in accounts.json)')
    ap.add_argument('--limit', type=int)
    ap.add_argument('--probe', action='store_true', help='fetch: show what each endpoint returns, write nothing')
    ap.add_argument('--delay', type=float, default=1.0, help='seconds between resolve requests (default 1.0)')
    ap.add_argument('--retry-errors', action='store_true')
    ap.add_argument('--all-kinds', action='store_true', help='resolve: also follow footer, puzzle, issue and other normally skipped kinds')
    a = ap.parse_intermixed_args(argv)

    cfg = Config(a.config)
    db = archive.open_db(cfg.data_dir)
    if a.cmd == 'fetch':
        todo = [e for e in cfg.settings.get('http_sources', []) if not a.source or e.get('source') == a.source]
        if not todo: sys.exit('No matching entry in "http_sources" of accounts.json.')
        for e in todo:
            new, kept = rolling.run(db, e, cfg.out_dir, probe=a.probe)
            if not a.probe: print(f'{datetime.now():%Y-%m-%d %H:%M} [{e["source"]}] {new} new, {kept} in feed')
        return
    pairs = [(acc, lab) for acc, lab in cfg.sources() if not a.source or lab['source'] == a.source]
    if not pairs: sys.exit('No matching label in accounts.json.')

    if a.cmd == 'search':
        keep = a.kind or sorted({k for _, l in pairs for k in cfg.profile(l['profile']).keep})
        if not search.has_index(db): sys.exit('No search index yet: run `build` (or `update`) once.')
        hits = search.search(db, ' '.join(a.files), kinds=keep, source=a.source, limit=a.limit or 20)
        for h in hits:
            who = ' | '.join(x for x in (h['publication'], h['author']) if x)
            print(f"{h['day']}  [{h['kind']}] {h['title']}" + (f'  ({who})' if who else '') + f"\n    {h['href']}")
        print(f'{len(hits)} result(s)'); return
    if a.cmd == 'ingest':
        if not a.source: sys.exit('ingest needs --source (which label entry, hence which profile, to use).')
        prof = cfg.profile(pairs[0][1]['profile'])
        n = 0
        for f in a.files:
            with open(f, 'rb') as fh: n += archive.ingest(db, email.message_from_binary_file(fh, policy=policy.default), a.source, prof)
        print(n, 'new emails stored'); return
    incomplete = []
    for acc, lab in pairs:
        src, prof = lab['source'], cfg.profile(lab['profile'])
        if a.cmd in ('backfill', 'update'):
            try: archive.backfill(db, acc['user'], cfg.password(acc['name']), lab['label'], src, prof, limit=a.limit or (30 if a.cmd == 'update' else None))
            except archive.Incomplete as e: incomplete.append(str(e))        # still resolve and build what was stored, then fail below
        if a.cmd in ('resolve', 'update'): archive.resolve(db, src, prof, a.limit if a.cmd == 'resolve' else None, a.delay, a.retry_errors, a.all_kinds)
        if a.cmd == 'reextract': print(f'[{src}]', archive.reextract(db, src, prof), 'emails re-extracted'); search.refresh_index(db)
        if a.cmd == 'stats': archive.stats(db, src)
        if a.cmd in ('build', 'update'):
            n_iss, n_art = feeds.build_feeds(archive.issues_from_db(db, src, prof), cfg.out_dir, src, cfg.title, cfg.base_url)
            print(f'{datetime.now():%Y-%m-%d %H:%M} [{src}] feeds: {n_iss} emails, {n_art} links')
    if a.cmd in ('build', 'update'):
        print('search index:', search.refresh_index(db), 'links')
        print('archive page:', site.build_site(db, cfg.out_dir, cfg.title, {l['source']: cfg.profile(l['profile']) for _, l in cfg.sources()}))
    if incomplete: sys.exit('FAILED: ' + '; '.join(incomplete))


if __name__ == '__main__':
    main()
