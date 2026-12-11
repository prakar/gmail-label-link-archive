"""The command line must exit non-zero, and change nothing it should not, when the world is broken."""
import imaplib, json, os, shutil, tempfile, unittest
from unittest import mock
from linkarchive import __main__ as cli

HERE = os.path.dirname(__file__)
PROFILE = os.path.join(HERE, '..', 'config', 'profiles', 'example-newsletter.toml')


def make_config(**extra):
    t = tempfile.mkdtemp(); os.makedirs(t + '/cfg/profiles'); shutil.copy(PROFILE, t + '/cfg/profiles/example-newsletter.toml')
    acc = {'title': 't', 'out_dir': t + '/out', 'data_dir': t + '/data', 'accounts': [{'name': 'p', 'user': 'u@example.com', 'labels': [
        {'label': 'L', 'source': 'src', 'profile': 'example-newsletter'}]}], **extra}
    json.dump(acc, open(t + '/cfg/accounts.json', 'w')); json.dump({'p': {'app_password': 'wrong'}}, open(t + '/cfg/credentials.json', 'w')); os.chmod(t + '/cfg/credentials.json', 0o600)
    return t


class LoudFailures(unittest.TestCase):
    def test_gmail_login_failure_exits_non_zero_and_builds_nothing(self):
        t = make_config()
        with mock.patch('imaplib.IMAP4_SSL') as M:
            M.return_value.login.side_effect = imaplib.IMAP4.error('[AUTHENTICATIONFAILED] Invalid credentials')
            with self.assertRaises(imaplib.IMAP4.error): cli.main(['update', '--config', t + '/cfg'])
        self.assertFalse(os.path.exists(t + '/out'))

    def test_missing_credentials_file_exits_non_zero(self):
        t = make_config(); os.remove(t + '/cfg/credentials.json')
        with self.assertRaises(SystemExit) as cm: cli.main(['backfill', '--config', t + '/cfg'])
        self.assertIn('credentials', str(cm.exception))

    def test_unknown_label_exits_non_zero(self):
        t = make_config()
        with mock.patch('imaplib.IMAP4_SSL') as M:
            M.return_value.select.return_value = ('NO', [b'nope'])
            with self.assertRaises(SystemExit) as cm: cli.main(['backfill', '--config', t + '/cfg'])
        self.assertIn('Cannot open label', str(cm.exception))

    def test_missing_profile_exits_non_zero(self):
        t = make_config(); os.remove(t + '/cfg/profiles/example-newsletter.toml')
        with self.assertRaises(SystemExit): cli.main(['build', '--config', t + '/cfg'])

    def test_fetch_with_dead_endpoints_exits_non_zero_and_keeps_last_feed(self):
        t = make_config(http_sources=[{'source': 'ff', 'title': 'FF', 'endpoints': ['http://127.0.0.1:9/never'], 'timeout': 2}])
        os.makedirs(t + '/out'); open(t + '/out/ff.xml', 'w').write('LAST GOOD FEED')
        with self.assertRaises(SystemExit) as cm: cli.main(['fetch', '--config', t + '/cfg'])
        self.assertIn('FAILED', str(cm.exception)); self.assertEqual(open(t + '/out/ff.xml').read(), 'LAST GOOD FEED')

    def test_fetch_with_nothing_configured_exits_non_zero(self):
        with self.assertRaises(SystemExit): cli.main(['fetch', '--config', make_config() + '/cfg'])


if __name__ == '__main__': unittest.main()
