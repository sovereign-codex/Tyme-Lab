"""Verify the opt-in Forge compatibility profile against the integrated PR #64 checkout."""

import argparse
import hashlib
from importlib import import_module, util
import json
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


FORGE_RETURN = Path("compatibility/forge_return")
PROFILE_ROOT = FORGE_RETURN / "profiles/007"
SELF = Path(__file__).resolve()
CANDIDATE = SELF.parents[4]
CHECKER = Path("adapters/monitor_circuit_readback_v0.py")
VALIDATOR = Path("validators/tyme_work_surface_orientation_v0.py")


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def read_json(path):
    return json.loads(path.read_bytes())


def blob(raw):
    return hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def verify_checkout(root, pins):
    require(git(root, "rev-parse", "HEAD") == pins["commit"], f"Commit mismatch for {root}")
    require(not git(root, "status", "--porcelain=v1", "--untracked-files=all"), f"Unclean checkout: {root}")
    verify_pins(root, pins["files"])


def verify_pins(root, files):
    for path, expected in files.items():
        require(git(root, "rev-parse", f"HEAD:{path}") == expected, f"Wrong Git blob: {root / path}")
        require(blob((root / path).read_bytes()) == expected, f"Wrong working bytes: {root / path}")


def call(root, script, *args):
    command = [sys.executable, "-B", str(script), *map(str, args)]
    print(f"{root} $ {shlex.join(command)}", flush=True)
    result = subprocess.run(command, cwd=root, capture_output=True, check=False)
    print(result.stdout.decode(), end="", flush=True)
    print(result.stderr.decode(), end="", flush=True)
    print(f"exit={result.returncode}")
    require(result.returncode == 0, f"Failed: {script}")
    return result.stdout


def historical_verifier(pr64):
    verifier_path = pr64 / FORGE_RETURN / "verify.py"
    spec = util.spec_from_file_location("historical_forge_verify", verifier_path)
    verifier = util.module_from_spec(spec)
    spec.loader.exec_module(verifier)
    return verifier


def review_historical_lock(pr64, forge, candidate):
    verifier = historical_verifier(pr64)
    verifier.check_sources({"forge": forge, "lab": pr64})
    try:
        verifier.check_sources({"forge": forge, "lab": candidate})
    except SystemExit as error:
        expected = f"Source differs from reviewed revision: lab/{CHECKER}"
        require(str(error) == expected, f"Unexpected historical refusal: {error}")
        print(f"Historical lock rejected the candidate as expected: {error}")
    else:
        raise SystemExit("Historical source lock unexpectedly accepted the candidate")


def candidate_monitor(candidate):
    from adapters import monitor_circuit_readback_v0 as monitor
    from validators import tyme_work_surface_orientation_v0 as orientation

    require(Path(monitor.__file__).resolve() == candidate / CHECKER, f"Unexpected import: {monitor.__file__}")
    require(Path(orientation.__file__).resolve() == candidate / VALIDATOR, f"Unexpected import: {orientation.__file__}")
    return monitor


def candidate_suite(candidate, profile, test_counts):
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for path, count in test_counts.items():
        require(path in profile["checkouts"]["candidate"]["files"], f"Unpinned candidate test: {path}")
        path = Path(path)
        module = import_module(path.stem)
        require(Path(module.__file__).resolve() == candidate / path, f"Unexpected import: {module.__file__}")
        tests = loader.loadTestsFromModule(module)
        require(tests.countTestCases() == count, f"Expected {count} tests in {path}")
        print(f"{path} tests={count}", flush=True)
        suite.addTests(tests)
    require(not loader.errors, "Candidate suite failed to load: " + "\n".join(loader.errors))
    return suite


def candidate_forge_tests(forge, candidate, profile):
    sys.addaudithook(historical_verifier(candidate).offline)
    sys.path[:0] = [str(forge / "python"), str(candidate), str(candidate / "tests"), str(candidate / FORGE_RETURN)]
    candidate_monitor(candidate)
    from avot_core import sib_bridge
    import adapter
    import cases

    for module, exact in (
        (adapter, candidate / FORGE_RETURN / "adapter.py"),
        (cases, candidate / FORGE_RETURN / "cases.py"),
        (sib_bridge, forge / "python/avot_core/sib_bridge.py"),
    ):
        require(Path(module.__file__).resolve() == exact, f"Unexpected import: {module.__file__}")

    suite = candidate_suite(candidate, profile, profile["candidate_tests"])
    forge_tests = unittest.defaultTestLoader.loadTestsFromModule(cases)
    require(forge_tests.countTestCases() == 12, "Expected 12 Forge tests")
    suite.addTests(forge_tests)
    require(unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful(), "Candidate suite failed")
    with TemporaryDirectory(prefix="forge-transition-") as temporary:
        root = Path(temporary)
        adapter.build(root)
        result = (json.dumps(adapter.assess(root), indent=2) + "\n").encode()
        expected = (candidate / FORGE_RETURN / "expected-report.json").read_bytes()
        require(result == expected, "Candidate changed the historical synthetic compatibility report")
        print(f"PR #64 candidate report matches frozen report: {hashlib.sha256(result).hexdigest()}")


def candidate_regression_tests(candidate, profile):
    sys.path[:0] = [str(candidate), str(candidate / "tests")]
    candidate_monitor(candidate)
    suite = candidate_suite(candidate, profile, profile["candidate_regressions"])
    require(suite.countTestCases() > 0, "Missing monitor consistency regression tests")
    require(unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful(), "Candidate regression suite failed")


def verify_candidate(candidate, profile):
    require(not git(candidate, "status", "--porcelain=v1", "--untracked-files=all"), "Unclean candidate checkout")
    baseline = profile["integration"]
    parent_list = git(candidate, "show", "-s", "--format=%P", "HEAD").split()
    require(parent_list == [baseline["commit"]], "Unexpected adoption parent")
    require(git(candidate, "rev-parse", "HEAD^1^{tree}") == baseline["tree"], "Unexpected integration tree")
    parents = git(candidate, "show", "-s", "--format=%P", "HEAD^1").split()
    previous = profile["previous_adoption"]
    require(parents == [previous["commit"], profile["merged_main"]["commit"]],
            "Unexpected integration parents")
    require(git(candidate, "rev-parse", "HEAD^1^1^{tree}") == previous["tree"], "Unexpected prior adoption tree")
    require(git(candidate, "rev-parse", "HEAD^1^2^{tree}") == profile["merged_main"]["tree"],
            "Unexpected merged main tree")
    adoption = {f"A\t{PROFILE_ROOT / name}" for name in ("README.md", "profile.json", "verify.py")}
    require(set(git(candidate, "diff", "--name-status", "HEAD^1", "HEAD").splitlines()) == adoption,
            "Adoption changes outside the versioned profile")

    historical_files = {path: sha for path, sha in profile["checkouts"]["pr64"]["files"].items()
                        if Path(path).is_relative_to(FORGE_RETURN)}
    preserved = {**historical_files, **previous["files"]}
    added = {f"A\t{path}" for path in preserved}
    require(set(git(candidate, "diff", "--name-status", "HEAD^1^2", "HEAD^1").splitlines()) == added,
            "Integration changes outside the preserved PR #64 files")
    candidate_pins = profile["checkouts"]["candidate"]["files"]
    require(str(VALIDATOR) in candidate_pins and str(CHECKER) in candidate_pins, "Missing checker or validator pin")
    require(all(candidate_pins.get(path) == sha for path, sha in preserved.items()),
            "Preserved compatibility file pins differ")
    require(all(git(candidate, "rev-parse", f"HEAD^1^1:{path}") == sha for path, sha in preserved.items()),
            "Preserved files differ from the prior adoption")
    verify_pins(candidate, candidate_pins)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--expect-head", required=True, help="The reviewed adoption commit ID")
    parser.add_argument("--historical-lab-root", type=Path, required=True)
    parser.add_argument("--forge-root", type=Path, required=True)
    parser.add_argument("--review-phase", choices=("forge", "regressions"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    profile_path = args.profile.resolve()
    require(profile_path == CANDIDATE / PROFILE_ROOT / "profile.json", "Expected the checked-in 007 profile")
    require(git(CANDIDATE, "rev-parse", "HEAD") == args.expect_head, "Candidate HEAD differs from --expect-head")
    for path in (SELF, profile_path):
        require(path.is_file(), f"Missing checked-in file: {path}")
        expected = git(CANDIDATE, "rev-parse", f"HEAD:{path.relative_to(CANDIDATE)}")
        require(blob(path.read_bytes()) == expected, f"Working profile file differs from HEAD: {path}")
    profile = read_json(profile_path)
    require(profile["profile_version"] == "forge-return/007", "Unknown compatibility profile")
    verify_candidate(CANDIDATE, profile)
    historical, forge = args.historical_lab_root.resolve(), args.forge_root.resolve()
    verify_checkout(historical, profile["checkouts"]["pr64"])
    verify_checkout(forge, profile["checkouts"]["forge"])
    lock_path = historical / FORGE_RETURN / "sources.json"
    require(blob(lock_path.read_bytes()) == profile["historical_lock_blob"], "Unexpected historical source lock")
    require(read_json(lock_path)["lab"]["commit"] == profile["historical_lab_commit"], "Unexpected historical Lab pin")

    if args.review_phase == "forge":
        candidate_forge_tests(forge, CANDIDATE, profile)
        return
    if args.review_phase == "regressions":
        candidate_regression_tests(CANDIDATE, profile)
        return

    print(f"profile={profile['profile_version']} profile_blob={blob(profile_path.read_bytes())}")
    print(f"profile_sha256={hashlib.sha256(profile_path.read_bytes()).hexdigest()}")
    print(f"runner_sha256={hashlib.sha256(SELF.read_bytes()).hexdigest()}")
    print(f"candidate_commit={args.expect_head} candidate_tree={git(CANDIDATE, 'rev-parse', 'HEAD^{tree}')}")
    print(f"checker_blob={blob((CANDIDATE / CHECKER).read_bytes())}")
    review_historical_lock(historical, forge, CANDIDATE)
    verifier = FORGE_RETURN / "verify.py"
    call(historical, verifier, "--forge-root", forge)
    historical_report = call(historical, verifier, "--forge-root", forge, "--report")
    require(historical_report == (historical / FORGE_RETURN / "expected-report.json").read_bytes(),
            "Historical report drift")
    for phase in ("regressions", "forge"):
        call(CANDIDATE, SELF, "--profile", profile_path, "--expect-head", args.expect_head,
             "--historical-lab-root", historical, "--forge-root", forge, "--review-phase", phase)
    print("institutional_effect=none")


if __name__ == "__main__":
    main()
