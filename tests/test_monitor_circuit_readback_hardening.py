"""Synthetic regression checks for evidence-root and strict JSON boundaries."""
import json
import os
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch
from pathlib import Path
import tempfile
import unittest

from adapters.monitor_circuit_readback_v0 import ReadbackError, check_bundle, main
from test_monitor_circuit_readback_v0 import NOW, make_bundle, rehash


class EvidenceBoundaryHardeningCases(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.outer = Path(self.tmp.name)
        self.base = self.outer / 'bundle'
        self.base.mkdir()
        make_bundle(self.base)

    def assert_rejected(self, code):
        with self.assertRaises(ReadbackError) as caught:
            check_bundle(self.base, observed_at=NOW)
        self.assertEqual(caught.exception.code, code)

    def move_outside(self, name):
        inside = self.base / name
        outside = self.outer / ('outside-' + name)
        inside.rename(outside)
        inside.symlink_to(outside)
        return outside

    def test_initial_context_outside_root_even_when_authorization_blocked(self):
        path = self.base / 'readback-context.json'
        context = json.loads(path.read_text())
        context['authorization_verified'] = False
        path.write_text(json.dumps(context))
        self.move_outside('readback-context.json')
        self.assert_rejected('unsafe_path')

    def test_manifest_itself_cannot_escape_root(self):
        self.move_outside('file-manifest.json')
        self.assert_rejected('unsafe_path')

    def test_duplicate_authorization_field_rejected_even_when_manifest_matches(self):
        path = self.base / 'readback-context.json'
        raw = path.read_text()
        assert '"authorization_verified": true' in raw
        path.write_text(raw.replace('{', '{"authorization_verified": false,', 1))
        rehash(self.base)
        self.assert_rejected('duplicate_json_key')

    def test_duplicate_manifest_field_rejected(self):
        path = self.base / 'file-manifest.json'
        raw = path.read_text()
        assert '"path":' in raw
        path.write_text(raw.replace('{', '{"path": "contradictory.json",', 1))
        self.assert_rejected('duplicate_json_key')


    def test_nested_duplicate_keys_are_rejected(self):
        path = self.base / 'tool-binding-presented.json'
        raw = path.read_text()
        path.write_text(raw.replace('"network": false', '"network": true, "network": false'))
        rehash(self.base)
        self.assert_rejected('duplicate_json_key')

    def test_nonfinite_numbers_are_rejected_even_in_unused_fields(self):
        path = self.base / 'readback-context.json'
        original = path.read_text()
        for number in ('NaN', 'Infinity', '-Infinity', '1e999'):
            with self.subTest(number=number):
                path.write_text(original.replace('{', '{"extra": ' + number + ',', 1))
                rehash(self.base)
                self.assert_rejected('nonfinite_json_number')

    def test_external_terminal_symlink_rejected(self):
        self.move_outside('evidence-return.json')
        self.assert_rejected('unsafe_path')

    def test_external_dangling_optional_symlink_rejected(self):
        for path in self.base.iterdir():
            path.unlink()
        make_bundle(self.base, 'no_material_change')
        (self.base / 'signal.json').symlink_to(self.outer / 'not-present.json')
        self.assert_rejected('unsafe_path')

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'FIFO creation not supported')
    def test_nonregular_initial_file_is_not_opened(self):
        path = self.base / 'readback-context.json'
        path.unlink()
        os.mkfifo(path)
        self.assert_rejected('source_unavailable')

    def test_in_root_symlink_remains_supported(self):
        inside = self.base / 'source.txt'
        relocated = self.base / 'source-original.txt'
        inside.rename(relocated)
        inside.symlink_to(relocated)
        self.assertEqual(check_bundle(self.base, observed_at=NOW)['packet_consistency'], 'pass')

    def test_malformed_utf_input_is_classified(self):
        (self.base / 'readback-context.json').write_bytes(b'\xff\xff')
        self.assert_rejected('unreadable_bundle')

    def test_duplicate_gate_still_avoids_terminal_reads(self):
        self.move_outside('evidence-return.json')
        result = check_bundle(self.base, observed_at=NOW, processed={('synthetic-assignment', '1')})
        self.assertEqual(result['disposition'], 'duplicate_skipped')
        self.assertEqual(result['packet_consistency'], 'not_checked')

    def test_cli_reports_non_authorizing_failure(self):
        self.move_outside('file-manifest.json')
        out = StringIO()
        with patch('sys.argv', ['readback', str(self.base), '--observed-at', NOW]), redirect_stdout(out):
            code = main()
        report = json.loads(out.getvalue())
        self.assertEqual(code, 1)
        self.assertEqual(report['error_code'], 'unsafe_path')
        self.assertEqual(report['packet_consistency'], 'failed')
        self.assertEqual(report['institutional_effect'], 'none')

if __name__ == '__main__':
    unittest.main()
