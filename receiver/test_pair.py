# SPDX-License-Identifier: GPL-2.0-or-later
import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import openrazer_pair as p  # noqa: E402


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = f'{tmp.name}/0003:1532:0296.0001'
        os.mkdir(self.dir)
        self.set_paired('0x009C\n0x0296\n')
        for patch in (mock.patch.object(p, 'find_receiver', return_value=self.dir), mock.patch.object(p, 'names', return_value={}),
                      mock.patch.object(p, 'WAIT_SECONDS', 0.01), mock.patch.object(p.time, 'sleep')):
            patch.start()
            self.addCleanup(patch.stop)

    def set_paired(self, text):
        with open(f'{self.dir}/{p.PREFIX}paired_pids', 'w', encoding='ascii') as file:
            file.write(text)

    def written(self):
        return sorted(f[len(p.PREFIX):] for f in os.listdir(self.dir) if not f.endswith('paired_pids'))

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                p.main(argv)
            except SystemExit as stop:
                return str(stop.code)
        return out.getvalue()

    def test_list(self):
        self.assertIn('0296  unknown model  (the receiver itself)', self.run_main())

    def test_keyboard_is_never_unpaired(self):
        self.assertIn('stays paired', self.run_main('unpair', '0296', '--yes'))
        self.assertEqual(self.written(), [])

    def test_unpair_asks_first(self):
        with mock.patch('builtins.input', return_value=''):
            self.assertIn('Nothing changed', self.run_main('unpair', '009c'))
        self.assertEqual(self.written(), [])

    def test_unconfirmed_is_an_error(self):
        self.assertIn("didn't confirm", self.run_main('unpair', '009C', '--yes'))
        self.assertEqual(self.written(), ['unpair'])

    def test_pair(self):
        self.set_paired('0x0296\n')

        def write(_, action, pid):
            self.assertEqual((action, pid), ('pair', 0x9C))
            self.set_paired('0x0296\n0x009C\n')
        with mock.patch.object(p, 'write', write):
            self.assertIn('009C  unknown model paired.', self.run_main('pair', '0x009c'))
        self.assertIn('already paired', self.run_main('pair', '009C'))


if __name__ == '__main__':
    unittest.main()
