"""Offline controls for the consistency of retained monitor evidence."""
import json
from itertools import product
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from adapters.monitor_circuit_readback_v0 import ReadbackError, check_bundle
from test_monitor_circuit_readback_v0 import NOW, make_bundle, properties, rehash, write_json


class MonitorEvidenceConsistencyCases(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)

    def update_documents(self, updates):
        for name, fields in updates.items():
            path = self.base / name
            record = json.loads(path.read_bytes())
            record.update(fields)
            write_json(path, record)
        rehash(self.base)

    def check_bundle(self):
        return check_bundle(self.base, observed_at=NOW)

    def assert_rejected(self, code):
        with self.assertRaises(ReadbackError) as caught:
            self.check_bundle()
        self.assertEqual(caught.exception.code, code)

    def set_source_and_outcome(self, source, outcome):
        packet = json.loads((self.base / "phase-packet.json").read_bytes())
        packet["original_execution_outcome"] = outcome
        packet["original_execution_handoff_ready"] = outcome == "completed"
        packet["substantive_candidate_ready"] = (
            outcome == "completed" and packet["substantive_candidate_ready"]
        )
        self.update_documents({
            "readback-context.json": {"source_status": source},
            "phase-packet.json": packet,
            "tracker-properties.json": properties(packet),
        })

    def assert_cli_failure(self, observed_at=NOW, bundle=None):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "adapters.monitor_circuit_readback_v0",
             str(self.base if bundle is None else bundle),
             "--observed-at", observed_at],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True, text=True, timeout=15, check=False,
        )
        self.assertEqual(result.stderr, "", result.stderr)
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(report["packet_consistency"], "failed")
        self.assertEqual(report["institutional_effect"], "none")
        self.assertIsInstance(report["error_code"], str)
        self.assertTrue(report["error_code"])
        return report

    def test_contradiction_requires_a_retained_reference(self):
        make_bundle(self.base)
        self.update_documents({"signal.json": {
            "contradicts_prior_assumption": True,
            "contradiction_refs": ["evidence:synthetic-contradiction"],
        }})
        self.assert_rejected("missing_evidence")

    def test_retained_contradiction_reference_preserves_material_report(self):
        make_bundle(self.base)
        reference = "evidence:synthetic-contradiction"
        evidence = self.base / "contradiction.txt"
        evidence.write_text("Synthetic evidence of a changed assumption.\n", encoding="utf-8")
        manifest_path = self.base / "file-manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest.append({"path": evidence.name, "ref": reference})
        write_json(manifest_path, manifest)
        self.update_documents({"signal.json": {
            "contradicts_prior_assumption": True, "contradiction_refs": [reference],
        }})
        report = self.check_bundle()
        self.assertEqual(report["packet_consistency"], "pass")
        self.assertEqual(report["evidence_return_result"], "material_signal")
        self.assertEqual(report["institutional_effect"], "none")
        self.assertIn(evidence.name, report["retained_file_sha256"])

    def test_source_available_cannot_confirm_source_unavailable_outcome(self):
        make_bundle(self.base, "failed", unavailable=True)
        self.set_source_and_outcome("available", "source_unavailable")
        report = self.check_bundle()
        self.assertEqual(report["disposition"], "state_conflict")
        self.assertEqual(report["packet_consistency"], "not_checked")

    def test_source_state_execution_outcome_and_terminal_result_agree(self):
        source_outcomes = {
            ("available", "completed"): {
                "material_signal": "substantive_readback_candidate",
                "no_material_change": "no_substantive_candidate",
            },
            ("available", "failed"): {"failed": "failed"},
            ("failed", "failed"): {"failed": "failed"},
            ("unavailable", "source_unavailable"): {"failed": "source_unavailable"},
        }
        for source, outcome, result in product(
            ("available", "failed", "unavailable"),
            ("completed", "failed", "source_unavailable"),
            ("material_signal", "no_material_change", "failed"),
        ):
            with self.subTest(source=source, outcome=outcome, result=result):
                for evidence in self.base.iterdir():
                    evidence.unlink()
                make_bundle(self.base, result)
                self.set_source_and_outcome(source, outcome)
                expected = source_outcomes.get((source, outcome))
                if expected is None:
                    report = self.check_bundle()
                    self.assertEqual(report["disposition"], "state_conflict")
                    self.assertEqual(report["packet_consistency"], "not_checked")
                elif result not in expected:
                    self.assert_rejected("false_completion")
                else:
                    report = self.check_bundle()
                    self.assertEqual(report["disposition"], expected[result])
                    self.assertEqual(report["evidence_return_result"], result)
                    self.assertEqual(report["packet_consistency"], "pass")
                    self.assertEqual(report["institutional_effect"], "none")

    def test_unverified_authorization_precedes_source_state_check(self):
        make_bundle(self.base, "failed")
        self.set_source_and_outcome("available", "source_unavailable")
        self.update_documents({"readback-context.json": {"authorization_verified": False}})
        (self.base / "evidence-return.json").unlink()
        report = self.check_bundle()
        self.assertEqual(report["disposition"], "blocked_authorization")
        self.assertEqual(report["packet_consistency"], "not_checked")

    def test_signal_observation_requires_rfc3339(self):
        make_bundle(self.base)
        for stamp in (
            "2026-11-20 22:00:00Z",
            "2026-11-20T22:00Z",
            "2026-11-20T22:00:00+0000",
            "2026-11-20T22:00:00+00:60",
            "2026-02-30T22:00:00Z",
        ):
            with self.subTest(stamp=stamp):
                self.update_documents({"signal.json": {"observed_at": stamp}})
                with self.assertRaises(ReadbackError):
                    self.check_bundle()

    def test_return_timestamp_requires_rfc3339(self):
        make_bundle(self.base)
        for field, stamp in (
            ("started_at", "2026-11-20 22:00:00Z"),
            ("completed_at", "2026-11-20T22:01Z"),
        ):
            with self.subTest(field=field):
                self.update_documents({"evidence-return.json": {field: stamp}})
                with self.assertRaises(ReadbackError):
                    self.check_bundle()
                self.update_documents({"evidence-return.json": {
                    "started_at": "2026-11-20T22:00:00Z",
                    "completed_at": "2026-11-20T22:01:00Z",
                }})

    def test_rfc3339_fractional_seconds_offsets_and_lowercase_are_valid(self):
        make_bundle(self.base)
        self.update_documents({
            "signal.json": {"observed_at": "2026-11-20t22:00:00.125z"},
            "evidence-return.json": {
                "started_at": "2026-11-20T23:00:00+01:00",
                "completed_at": "2026-11-20T22:01:00.25Z",
            },
        })
        self.assertEqual(self.check_bundle()["packet_consistency"], "pass")

    def test_execution_interval_preserves_submicrosecond_order(self):
        make_bundle(self.base)
        self.update_documents({"evidence-return.json": {
            "started_at": "2026-11-20T22:00:00.0000002Z",
            "completed_at": "2026-11-20T23:00:00.0000001+01:00",
        }})
        self.assert_rejected("time_reversed")

    def test_signal_leap_second_must_match_a_published_utc_instant(self):
        make_bundle(self.base)
        observed_at = "2017-01-01T00:01:00Z"
        self.update_documents({
            "assignment.json": {
                "valid_from": "2016-12-31T23:00:00Z",
                "expires_at": "2017-01-01T01:00:00Z",
            },
            "evidence-return.json": {
                "started_at": "2016-12-31T23:59:00Z",
                "completed_at": "2017-01-01T00:00:30Z",
            },
            "signal.json": {"observed_at": "2017-01-01T00:59:60+01:00"},
        })
        report = check_bundle(self.base, observed_at=observed_at)
        self.assertEqual(report["packet_consistency"], "pass")

        self.update_documents({"signal.json": {"observed_at": "2017-01-01T00:59:60Z"}})
        with self.assertRaises(ReadbackError) as caught:
            check_bundle(self.base, observed_at=observed_at)
        self.assertEqual(caught.exception.code, "contract_invalid")

    def test_malformed_tool_reference_produces_structured_cli_failure(self):
        make_bundle(self.base)
        for field in ("tool_implementation_ref", "tool_schema_ref"):
            for malformed in ([], {}, 7, False, None, ""):
                with self.subTest(field=field, malformed=malformed):
                    self.update_documents({"readback-context.json": {field: malformed}})
                    self.assert_cli_failure()
            self.update_documents({"readback-context.json": {
                "tool_implementation_ref": "evidence:synthetic-implementation",
                "tool_schema_ref": "evidence:synthetic-tool-schema",
            }})

    def test_out_of_range_utc_conversion_produces_structured_cli_failure(self):
        make_bundle(self.base)
        for stamp in ("0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00"):
            with self.subTest(observed_at=stamp):
                report = self.assert_cli_failure(observed_at=stamp)
                self.assertEqual(report["error_code"], "invalid_time")

    def test_cli_failure_detail_omits_invalid_evidence_value(self):
        make_bundle(self.base)
        invalid_value = "SYNTHETIC_INVALID_EVIDENCE_" * 200
        self.update_documents({"signal.json": {"material_change": invalid_value}})
        report = self.assert_cli_failure()
        self.assertEqual(report["error_code"], "contract_invalid")
        self.assertLessEqual(len(report["detail"]), 240)
        self.assertNotIn("SYNTHETIC_INVALID_EVIDENCE_", report["detail"])

    def test_unresolvable_bundle_root_produces_structured_cli_failure(self):
        loop = self.base / "unresolvable-root"
        loop.symlink_to(loop.name, target_is_directory=True)
        report = self.assert_cli_failure(bundle=loop)
        self.assertEqual(report["error_code"], "unsafe_path")
