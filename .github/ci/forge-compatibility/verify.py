"""Verify the CI-only PR #64 change and exercise the frozen compatibility profiles."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[3]
FORGE_RETURN = Path("compatibility/forge_return")
LAB_URL = "https://github.com/sovereign-codex/Tyme-Lab.git"
FORGE_URL = "https://github.com/sovereign-codex/AVOT-forge.git"
LAB_COMMITS = {
    "historical": "996fa78ac471547ddeea8074819628bff2ce8ddf",
    "006": "c43d5527950afa2841aef7125ac6729376f6c6de",
    "007": "9d838ae62473586db88979cd13191f71dcf2790a",
}
FORGE_COMMIT = "5c58918435d469193121fbd6ef02ccb8a876a9ee"
HISTORICAL_CHECKER = "f3a24c311656dd8229afec1c13b024df3960b3f9"
REPORT_SHA256 = "e4bc3094074dd0cd13578e4a3257bdc04753155c7d9a154c705e45db057fe5b9"
CI_PATHS = {
    ".github/ci/forge-compatibility/requirements.txt",
    ".github/ci/forge-compatibility/verify.py",
    ".github/workflows/forge-compatibility-profile-tests.yml",
}


def require(condition, detail):
    if not condition:
        raise SystemExit(detail)


def run(argv, cwd):
    argv = list(map(str, argv))
    print(f"{cwd} $ {shlex.join(argv)}", flush=True)
    result = subprocess.run(argv, cwd=cwd, capture_output=True, timeout=120, check=False)
    print(result.stdout.decode(), end="", flush=True)
    print(result.stderr.decode(), end="", flush=True)
    print(f"exit={result.returncode}", flush=True)
    return result


def checked(argv, cwd):
    result = run(argv, cwd)
    require(result.returncode == 0, f"Failed command: {argv[0]}")
    return result.stdout


def git(cwd, *args):
    return checked(["git", "-c", "credential.helper=", "-c", "core.askPass=", *args], cwd).decode().strip()


def verify_ci_delta(expected_head):
    require(git(ROOT, "rev-parse", "HEAD") == expected_head, "CI checkout differs from the expected head")
    require(git(ROOT, "show", "-s", "--format=%P", "HEAD") == LAB_COMMITS["007"],
            "Expected the exact sealed 007 adoption as the only parent")
    require(not git(ROOT, "status", "--porcelain=v1", "--untracked-files=all"), "CI checkout is dirty")
    changes = set(git(ROOT, "diff", "--name-status", "HEAD^1", "HEAD").splitlines())
    require(changes == {f"A\t{path}" for path in CI_PATHS}, "CI delta includes unexpected files")
    git(ROOT, "diff", "--check", "HEAD^1", "HEAD")


def fetch(repository, url, commits):
    repository.mkdir()
    git(repository, "init", "--bare", "--quiet")
    refspecs = [f"{sha}:refs/sources/{name}" for name, sha in commits.items()]
    git(repository, "fetch", "--no-tags", "--no-recurse-submodules", url, *refspecs)
    for name, sha in commits.items():
        require(git(repository, "rev-parse", f"refs/sources/{name}^{{commit}}") == sha,
                f"Fetched commit differs: {name}")


def checkout(repository, destination, sha):
    git(repository, "worktree", "add", "--detach", destination, sha)
    require(git(destination, "rev-parse", "HEAD") == sha, "Detached checkout differs from the pinned source")
    require(not git(destination, "status", "--porcelain=v1", "--untracked-files=all"), "Pinned checkout is dirty")
    return destination


def legacy(historical, forge):
    prefix = [sys.executable, "-B", FORGE_RETURN / "verify.py", "--forge-root", forge]
    checked(prefix, historical)
    report = checked([*prefix, "--report"], historical)
    require(report == (historical / FORGE_RETURN / "expected-report.json").read_bytes(), "Frozen report bytes differ")
    sha256 = hashlib.sha256(report).hexdigest()
    require(sha256 == REPORT_SHA256, "Frozen report digest differs")
    fields = json.loads(report)
    require(fields["classification"] == "synthetic_readback_only" and fields["avot_executed"] is False
            and fields["authority_effect"] == "none", "Unexpected report posture")
    print(f"Frozen report SHA-256 {sha256}", flush=True)


def profile_command(version, sha, historical, forge, profile=None):
    directory = FORGE_RETURN / "profiles" / version
    return [sys.executable, "-B", directory / "verify.py", "--profile", profile or directory / "profile.json",
            "--expect-head", sha, "--historical-lab-root", historical, "--forge-root", forge]


def reject(label, detail, argv, cwd):
    result = run(argv, cwd)
    combined = (result.stdout + result.stderr).decode()
    require(result.returncode == 1 and detail in combined and "Ran " not in combined,
            f"Rejection control failed: {label}")
    print(f"Rejected before tests: {label}", flush=True)


def false_pin(root, profile_path, document):
    profile_path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")
    git(root, "add", profile_path)
    tree = git(root, "write-tree")
    parent = git(root, "rev-parse", LAB_COMMITS["007"] + "^1")
    sha = git(root, "-c", "user.name=CI fixture", "-c", "user.email=ci-fixture@example.invalid",
              "commit-tree", tree, "-p", parent, "-m", "Disposable Forge profile rejection fixture")
    git(root, "switch", "--detach", sha)
    return sha


def negative_controls(root, historical, forge):
    expected = LAB_COMMITS["007"]
    prefix = profile_command("007", expected, historical, forge)
    reject("stale adoption SHA", "Candidate HEAD differs from --expect-head",
           profile_command("007", LAB_COMMITS["006"], historical, forge), root)
    reject("substituted historical checkout", "Commit mismatch for", profile_command("007", expected, root, forge), root)
    reject("wrong profile version", "Expected the checked-in 007 profile",
           profile_command("007", expected, historical, forge, FORGE_RETURN / "profiles/006/profile.json"), root)

    profile_path = root / FORGE_RETURN / "profiles/007/profile.json"
    original = profile_path.read_bytes()
    profile_path.unlink()
    reject("missing profile", "Missing checked-in file", prefix, root)

    checker_drift = json.loads(original)
    checker_drift["checkouts"]["candidate"]["files"]["adapters/monitor_circuit_readback_v0.py"] = HISTORICAL_CHECKER
    profile_path.write_text(json.dumps(checker_drift, indent=2, sort_keys=True) + "\n")
    reject("dirty profile", "Working profile file differs from HEAD", prefix, root)
    wrong_checker = false_pin(root, profile_path, checker_drift)
    reject("wrong committed checker pin", "Wrong Git blob:",
           profile_command("007", wrong_checker, historical, forge), root)

    wrong_lineage = json.loads(original)
    wrong_lineage["previous_adoption"]["commit"] = LAB_COMMITS["historical"]
    wrong_parent = false_pin(root, profile_path, wrong_lineage)
    reject("wrong committed lineage", "Unexpected integration parents",
           profile_command("007", wrong_parent, historical, forge), root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-head", required=True)
    args = parser.parse_args()
    os.environ.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    print(sys.version, flush=True)
    verify_ci_delta(args.expect_head)
    with TemporaryDirectory(prefix="forge-compatibility-ci-") as directory:
        work = Path(directory)
        lab_repository, forge_repository = work / "lab.git", work / "forge.git"
        fetch(lab_repository, LAB_URL, LAB_COMMITS)
        fetch(forge_repository, FORGE_URL, {"forge": FORGE_COMMIT})
        historic = checkout(lab_repository, work / "historical", LAB_COMMITS["historical"])
        forge = checkout(forge_repository, work / "forge", FORGE_COMMIT)
        legacy(historic, forge)
        for version in ("006", "007"):
            source = checkout(lab_repository, work / version, LAB_COMMITS[version])
            checked(profile_command(version, LAB_COMMITS[version], historic, forge), source)
        negative = checkout(lab_repository, work / "negative", LAB_COMMITS["007"])
        negative_controls(negative, historic, forge)
    print("All seven rejection controls passed. Institutional effect is none.", flush=True)


if __name__ == "__main__":
    main()
