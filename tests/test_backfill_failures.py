import sqlite3, unittest
from unittest import mock
from linkarchive import archive


class FakeIMAP:
    def __init__(self, fail): self.fail = fail
    def uid(self, cmd, *a):
        if cmd == 'SEARCH': return 'OK', [b'1 2 3']
        raise OSError('connection reset') if self.fail else AssertionError
    def logout(self): pass


class BackfillFailures(unittest.TestCase):
    def test_unfetchable_emails_raise_incomplete_instead_of_passing_silently(self):
        db = sqlite3.connect(':memory:'); db.executescript(archive.SCHEMA)
        with mock.patch.object(archive, 'connect', lambda *a: FakeIMAP(True)), mock.patch.object(archive.time, 'sleep', lambda s: None):
            with self.assertRaises(archive.Incomplete) as cm: archive.backfill(db, 'u', 'p', 'L', 'src', None)
        self.assertIn('3 of 3', str(cm.exception))


if __name__ == '__main__': unittest.main()
