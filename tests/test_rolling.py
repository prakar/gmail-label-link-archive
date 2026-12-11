import json, os, sqlite3, tempfile, unittest, urllib.error
import xml.etree.ElementTree as ET
from linkarchive import rolling

CFG = {'source': 'stories', 'title': 'Stories', 'link': 'https://example.org/', 'description': 'd', 'keep': 3,
       'endpoints': ['https://a.example/api?locale={locale}&region={region}&count={count}', 'https://b.example/api'],
       'params': {'locale': 'en', 'region': 'IN', 'count': '30'}}


def story(n, **kw): return {'url': f'https://site.example/{n}?utm_source=x&id={n}', 'title': f'Story {n}', 'publisher': 'Pub', 'excerpt': 'e', **kw}


def getter(responses):
    """responses: {url-prefix: data-or-exception}"""
    def get(url, ua, timeout):
        for k, v in responses.items():
            if url.startswith(k):
                if isinstance(v, Exception): raise v
                return 200, v
        raise urllib.error.URLError('no route ' + url)
    return get


class Rolling(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.db = sqlite3.connect(':memory:')

    def items(self):
        return ET.parse(os.path.join(self.d, 'stories.xml')).getroot().findall('./channel/item')

    def test_both_response_shapes_and_cleaning(self):
        cfg = {**rolling.DEFAULTS, **CFG}
        a = rolling.stories_of({'recommendations': [story(1)]}, cfg); b = rolling.stories_of({'data': [story(1)]}, cfg); c = rolling.stories_of([story(1)], cfg)
        self.assertEqual(a, b); self.assertEqual(a, c)
        self.assertEqual(a[0]['url'], 'https://site.example/1?id=1'); self.assertEqual(a[0]['domain'], 'Pub')

    def test_odd_schemes_and_untitled_rows_are_dropped(self):
        cfg = {**rolling.DEFAULTS, **CFG}
        rows = [story(1, url='javascript:alert(1)'), story(2, url='file:///etc/passwd'), story(3, title=''), 'junk', story(4)]
        self.assertEqual([s['title'] for s in rolling.stories_of(rows, cfg)], ['Story 4'])

    def test_run_writes_feed_remembers_and_trims(self):
        rolling.run(self.db, CFG, self.d, get=getter({'https://a.example': {'recommendations': [story(1, published_timestamp=1_700_000_000)]}}))
        rolling.run(self.db, CFG, self.d, get=getter({'https://a.example': {'recommendations': [story(2, published_timestamp=1_700_000_100), story(3, published_timestamp=1_700_000_200), story(4, published_timestamp=1_700_000_300)]}}))
        titles = [i.findtext('title') for i in self.items()]
        self.assertEqual(titles, ['Story 4 (Pub)', 'Story 3 (Pub)', 'Story 2 (Pub)'])       # newest 3 kept (keep=3); story 1 trimmed
        self.assertEqual(self.items()[0].findtext('guid'), 'https://site.example/4?id=4')

    def test_second_run_adds_only_new_and_keeps_first_seen(self):
        g = getter({'https://a.example': {'recommendations': [story(1), story(2)]}})
        n1, _ = rolling.run(self.db, CFG, self.d, get=g); first = self.db.execute('select first_seen from rolling_items where title="Story 1"').fetchone()
        n2, k2 = rolling.run(self.db, CFG, self.d, get=g)
        self.assertEqual((n1, n2, k2), (2, 0, 2)); self.assertEqual(first, self.db.execute('select first_seen from rolling_items where title="Story 1"').fetchone())

    def test_falls_back_to_second_endpoint(self):
        rolling.run(self.db, CFG, self.d, get=getter({'https://a.example': urllib.error.URLError('down'), 'https://b.example': {'data': [story(1)]}}))
        self.assertEqual(len(self.items()), 1)

    def test_retries_without_optional_params(self):
        seen = []
        def get(url, ua, timeout):
            seen.append(url)
            if 'region=' in url: raise urllib.error.HTTPError(url, 400, 'bad', {}, None)
            return 200, {'data': [story(1)]}
        rolling.run(self.db, CFG, self.d, get=get); self.assertEqual(len(seen), 2)

    def test_everything_failing_exits_loudly_and_leaves_last_feed(self):
        rolling.run(self.db, CFG, self.d, get=getter({'https://a.example': {'data': [story(1)]}}))
        before = open(os.path.join(self.d, 'stories.xml')).read()
        with self.assertRaises(SystemExit) as cm:
            rolling.run(self.db, CFG, self.d, get=getter({'https://a.example': urllib.error.URLError('x'), 'https://b.example': ValueError('bad json')}))
        self.assertIn('FAILED', str(cm.exception)); self.assertEqual(before, open(os.path.join(self.d, 'stories.xml')).read())

    def test_answer_with_no_usable_stories_is_a_failure_not_an_empty_feed(self):
        for bad in ({'data': []}, {'unexpected': 'shape'}, [], [{'title': 'no url'}]):
            with self.assertRaises(SystemExit): rolling.run(self.db, CFG, self.d, get=getter({'https://a.example': bad, 'https://b.example': bad}))
        self.assertFalse(os.path.exists(os.path.join(self.d, 'stories.xml')))

    def test_missing_config_keys_fail(self):
        with self.assertRaises(SystemExit): rolling.run(self.db, {'source': 's'}, self.d)

    def test_seed_from_old_state_file_keeps_history(self):
        sf = os.path.join(self.d, 'old.json')
        json.dump({'https://old.example/1': {'url': 'https://old.example/1', 'title': 'Old one', 'domain': 'D', 'excerpt': '', 'published': '', 'first_seen': '2026-01-01T00:00:00+00:00'}}, open(sf, 'w'))
        rolling.run(self.db, {**CFG, 'seed_state_file': sf}, self.d, get=getter({'https://a.example': {'data': [story(9)]}}))
        self.assertEqual(sorted(i.findtext('title') for i in self.items()), ['Old one (D)', 'Story 9 (Pub)'])

    def test_probe_writes_nothing(self):
        rolling.run(self.db, CFG, self.d, probe=True, get=getter({'https://a.example': {'data': [story(1)]}}))
        self.assertFalse(os.path.exists(os.path.join(self.d, 'stories.xml')))


if __name__ == '__main__': unittest.main()
