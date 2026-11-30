"""Pinned local custody replay and read-only PR #66 assurance."""

import argparse
from hashlib import sha256
from importlib import util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / ".github/ci/archivist-chassis"))
import assure_012b as inherited

GIT = inherited.git
PROOF = inherited.proof
REQUIRE = inherited.require
COMPAT = inherited.COMPAT
PR66 = inherited.PR66
BASELINE = "1938343e2ae3fac154ffacfaa707d700b0c7a5f6"
RECONCILIATION = "5969f8aa5c4039ba911e180658df6e242a6d7232"
RECONCILIATION_TREE = "2b4c91f48d0fcc19d3430cbb1e42935ca66b8dc1"
REVIEWED_014 = "7dc0b7456bd74cae4afa64f1beadfccb34099f90"
REVIEWED_014_TREE = "b73c52e00f62974b310f3f59867c4367e02d19a5"
PR65 = "25b28b393d83d041a00abba36cfd1154fd2f654e"
BASES = {"main": BASELINE, "review/forge-chassis-probe-20261125": PR65}
LANE = Path(".github/ci/archivist-custody/014")
CI_PATHS = {str(LANE / "verify.py"): "A", ".github/workflows/archivist-custody-tests.yml": "A"}
PAGES_CONFIG = "_config.yml"
PUBLICATION_PATHS = {str(LANE / "verify.py"): "M", PAGES_CONFIG: "A"}
PAGES_EXCLUDED = ("compatibility/forge_return/custody/", "compatibility/forge_return/retained/")
README = str(COMPAT / "README.md")
SEALED_README = "238e5156fa0125a3b0225a2074d0668a285222d9"
REVIEWED_README = "a932af72654c6aaead9a38fcd5b1b49dfb14e943"

# This child runs the frozen custody entrypoint with its original imports.
# It additionally rejects network/process events and calls to the workload controller.
READBACK_GUARD = """
from pathlib import Path
import runpy
import sys
entry = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(entry.parent))
import chassis_probe as probe

def deny_workload(*args, **kwargs):
    raise RuntimeError("historical readback cannot execute the callable")

probe.run_probe = probe.supervise = deny_workload

def audit(event, args):
    if event.startswith("socket.") or event in {
        "subprocess.Popen", "os.fork", "os.forkpty", "os.posix_spawn", "os.exec", "os.system"
    }:
        raise RuntimeError("historical readback event denied: " + event)

sys.addaudithook(audit)
sys.argv = sys.argv[1:]
runpy.run_path(str(entry), run_name="__main__")
"""


def attest(head, base_ref=None, base=None, test_merge=None, *, allow_integrated_replay=False):
    REQUIRE(GIT(ROOT, "rev-parse", "HEAD") == head, "Custody checkout identity mismatch")
    REQUIRE(not GIT(ROOT, "status", "--porcelain=v1", "--untracked-files=all"), "Dirty custody checkout")
    REQUIRE(inherited.commit_identity(RECONCILIATION) == [RECONCILIATION, RECONCILIATION_TREE, PR66, BASELINE],
            "Custody reconciliation identity mismatch")
    REQUIRE(inherited.commit_identity(REVIEWED_014) == [REVIEWED_014, REVIEWED_014_TREE, RECONCILIATION],
            "Reviewed custody CI identity mismatch")
    _, tree, *parents = inherited.commit_identity(head)
    candidate = head
    if allow_integrated_replay and len(parents) == 2:
        integration_base, candidate = parents
        REQUIRE(integration_base == BASELINE, "Wrong historical replay integration base")
    _, candidate_tree, *candidate_parents = inherited.commit_identity(candidate)
    REQUIRE(candidate_parents == [REVIEWED_014] and candidate_tree == tree,
            "Wrong publication-boundary candidate lineage or tree")
    inherited_blobs = inherited.exact_git_delta(RECONCILIATION, REVIEWED_014, CI_PATHS)
    changed_blobs = inherited.exact_git_delta(REVIEWED_014, candidate, PUBLICATION_PATHS)
    expected_config = ("exclude:\n" + "".join(f"  - {path}\n" for path in PAGES_EXCLUDED)).encode()
    REQUIRE((ROOT / PAGES_CONFIG).read_bytes() == expected_config, "Unexpected Pages exclusion configuration")
    receipt = {"profile": "custody-replay/014", "head": head, "tree": tree, "ordered_parents": parents,
               "reviewed_ci_candidate": candidate,
               "reconciliation_parents": [PR66, BASELINE], "ci_blobs": inherited_blobs,
               "publication_boundary": {"preserved_014": REVIEWED_014, "changed_blobs": changed_blobs,
                                        "pages_only_exclusions": list(PAGES_EXCLUDED),
                                        "artifact_build_verified_by_this_attestation": False}}
    if base_ref is not None:
        REQUIRE(BASES.get(base_ref) == base and base is not None, "Unapproved custody event base")
        REQUIRE(GIT(ROOT, "merge-base", base, head) == base, "Event base is outside custody lineage")
        inherited.ensure_object(test_merge)
        REQUIRE(inherited.commit_identity(test_merge) == [test_merge, tree, base, head],
                "Wrong custody test-merge tree or ordered parents")
        receipt.update(event_base_ref=base_ref, event_base=base, event_test_merge=test_merge,
                       event_test_merge_parents=[base, head])
    PROOF(receipt)


def run_cli(checkout, arguments, expected_code=None):
    result = subprocess.run([sys.executable, "-I", "-B", "-c", READBACK_GUARD, *map(str, arguments)],
                            cwd=checkout, env=inherited.original.ENV, capture_output=True, timeout=40)
    report = json.loads(result.stdout)
    REQUIRE(not result.stderr and report.get("institutional_effect") == "none", "Invalid custody CLI result")
    if expected_code is None:
        REQUIRE(result.returncode == 0, "Historical custody readback failed")
    else:
        REQUIRE(result.returncode == 1 and report.get("error_code") == expected_code,
                "Incorrect historical custody refusal")
    return report


def historical_replay(work):
    custody = inherited.original.fetch(work, "historic66", "Tyme-Lab", PR66)
    records = inherited.archived_blobs(custody)
    locator = COMPAT / "custody" / f"{inherited.ASSIGNMENT}.json"
    bundle = COMPAT / "retained" / inherited.MANIFEST
    retained = [row for row in records if row["commit"] == inherited.BUNDLE or
                row["commit"] == PR66 and row["path"] == str(locator)]
    REQUIRE(len(retained) == 15, "Wrong historical evidence set")
    snapshot_before = {}
    for row in retained:
        path = row["path"]
        candidate = ROOT / path
        REQUIRE(candidate.is_file() and not candidate.is_symlink(), f"Missing historical evidence: {path}")
        data = candidate.read_bytes()
        REQUIRE(GIT(ROOT, "rev-parse", f"HEAD:{path}") == row["git_blob"] and
                sha256(data).hexdigest() == row["sha256"] and len(data) == row["bytes"],
                f"Integrated historical evidence mismatch: {path}")
        snapshot_before[path] = row["sha256"]
    REQUIRE({str(p.relative_to(ROOT)) for p in (ROOT / bundle).iterdir()} ==
            set(snapshot_before) - {str(locator)}, "Unexpected member in the historical bundle")
    inherited.replay_custody(work, custody, records)

    replay = (COMPAT / "chassis_custody.py", "replay", "--snapshot", work / "historical-responses.json",
              "--locator-commit", PR66, "--locator-sha256", inherited.LOCATOR,
              "--bundle-commit", inherited.BUNDLE, "--manifest-sha256", inherited.MANIFEST,
              "--assignment-id", inherited.ASSIGNMENT, "--request-id", inherited.REQUEST)
    legacy = run_cli(custody, replay)
    readback = legacy["readback"]
    inherited.original.assert_gate(readback["monitor_gate"])
    REQUIRE(legacy["verifier_source_reference"] == inherited.original.PARENTS[0] and
            legacy["locator_sha256"] == inherited.LOCATOR and readback["manifest_sha256"] == inherited.MANIFEST and
            readback["reader_pid"] > 0 and readback["semantic_output"] == "pass" and
            legacy["acquisition"]["source"] == "supplied_response_replay" and
            legacy["acquisition"]["fetched_file_count"] == 15 and not legacy["live_retrieval_claim"] and
            not legacy["acquisition"]["reader_identity_authenticated"] and
            not legacy["acquisition"]["commit_membership_authenticated"] and
            readback["authenticated_custody"] == "not_established" and
            readback["institutional_independence"] == "not_established" and
            not readback["forge_production_runtime_executed"] and not readback["model_inference_executed"],
            "Historical replay authority or readback mismatch")
    direct = run_cli(ROOT, replay, "bundle_readback_rejected:source_drift")
    profile_args = (COMPAT / "chassis_probe.py", "readback", "--bundle", ROOT / bundle,
                    "--manifest-sha256", inherited.MANIFEST, "--assignment-id", inherited.ASSIGNMENT,
                    "--request-id", inherited.REQUEST, "--monitor-profile", inherited.original.PROFILE)
    integrated = run_cli(ROOT, profile_args, "monitor_profile_binding_changed")
    REQUIRE(all(sha256((ROOT / p).read_bytes()).hexdigest() == digest for p, digest in snapshot_before.items()),
            "Integrated replay changed the historical evidence")
    PROOF({"profile": "custody-replay/014", "historical_custody_checkout": PR66,
           "historical_probe_source": inherited.original.PARENTS[0], "bundle_commit": inherited.BUNDLE,
           "existing_retained_paths_verified": snapshot_before, "integrated_pr66_adapter_refusal": direct,
           "integrated_profile_refusal": integrated, "readback": readback,
           "readback_child_network_and_process_events_denied": True, "original_callable_rerun": False,
           "git_commit_membership_independently_verified": True,
           "historical_repository_fetch": "read-only canonical Git pinned checkout",
           "semantic_readback_acquisition": "saved_response_replay",
           "authenticated_custody": "not_established", "institutional_independence": "not_established"})


def integrated_forge(historical, forge):
    path = ROOT / COMPAT / "profiles/007"
    profile = json.loads((path / "profile.json").read_bytes())
    spec = util.spec_from_file_location("sealed_007", path / "verify.py")
    verifier = util.module_from_spec(spec)
    spec.loader.exec_module(verifier)
    pins = profile["checkouts"]["candidate"]["files"]
    REQUIRE(profile["profile_version"] == "forge-return/007" and pins[README] == SEALED_README,
            "Unexpected sealed Forge documentation pin")
    verifier.verify_checkout(historical, profile["checkouts"]["pr64"])
    verifier.verify_checkout(forge, profile["checkouts"]["forge"])
    verifier.verify_pins(ROOT, {**pins, README: REVIEWED_README})
    original = inherited.original
    REQUIRE(sha256((ROOT / COMPAT / "expected-report.json").read_bytes()).hexdigest() == original.FROZEN,
            "Frozen Forge report changed")
    PROOF({"profile": "custody-replay/014", "sealed_forge_profile": "forge-return/007",
           "only_documentation_pin_transition": {"path": README, "sealed": SEALED_README, "reviewed": REVIEWED_README}})
    verifier.review_historical_lock(historical, forge, ROOT)
    verifier.candidate_forge_tests(forge, ROOT, profile)


def inherited_assurance(work):
    original = inherited.original
    source65 = work / "sealed65"
    source65.mkdir()
    GIT(source65, "init", "--quiet", "--template=")
    GIT(source65, "fetch", "--no-tags", "--no-recurse-submodules", str(ROOT), PR65)
    GIT(source65, "switch", "--detach", PR65)
    REQUIRE(GIT(source65, "rev-parse", "HEAD") == PR65, "Wrong inherited lineage checkout")
    driver = inherited.CI / "lineage_controls_012d.py"
    captured = original.command(source65, driver, "--expect-head", PR65, timeout=180, capture=True)
    records = work / "inherited-lineage-records.jsonl"
    records.write_bytes(captured)
    print(captured.decode().rstrip(), flush=True)
    original.command(source65, driver, "--expect-head", PR65, "--check", records, timeout=30)

    original.command(ROOT, inherited.CI / "cleanup_cases.py", timeout=25)
    forge = original.fetch(work, "forge", "AVOT-forge", original.FORGE)
    archivist = original.fetch(work, "archivist", "AVOT-ARCHIVIST", original.ARCHIVIST)
    historic = original.fetch(work, "historic65", "Tyme-Lab", original.PARENTS[0])
    original.command(historic, COMPAT / "chassis_cases.py", "--forge-root", forge, "--archivist-root", archivist)
    original.chassis(work, forge, archivist)
    inherited.additional_refusals(work, forge, archivist)
    historical = original.fetch(work, "historic64", "Tyme-Lab", original.HISTORICAL)
    sealed = original.fetch(work, "sealed64", "Tyme-Lab", original.SEALED)
    original.command(sealed, ".github/ci/forge-compatibility/verify.py", "--expect-head", original.SEALED, timeout=420)
    integrated_forge(historical, forge)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--expect-head", required=True)
    cli.add_argument("--event-base-ref")
    cli.add_argument("--event-base")
    cli.add_argument("--event-test-merge")
    modes = cli.add_mutually_exclusive_group()
    modes.add_argument("--lineage-only", action="store_true")
    modes.add_argument("--custody-only", action="store_true")
    args = cli.parse_args()
    event = (args.event_base_ref, args.event_base, args.event_test_merge)
    if any(value is not None for value in event) and not all(event):
        cli.error("provide all three event identities together")
    attest(args.expect_head, *event, allow_integrated_replay=args.custody_only and not any(event))
    if not args.lineage_only:
        with TemporaryDirectory(prefix="archivist-custody-014-") as temp:
            work = Path(temp)
            historical_replay(work)
            if not args.custody_only:
                inherited_assurance(work)


if __name__ == "__main__":
    main()
