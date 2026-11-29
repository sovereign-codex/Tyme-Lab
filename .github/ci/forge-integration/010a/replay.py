"""Replay sealed history and run the retained Forge checks on the exact new head."""
import argparse
from hashlib import sha256
from importlib import util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from lineage import ENV, MANIFEST, ROOT, git, oid, require, verify

LAB_URL = "https://github.com/sovereign-codex/Tyme-Lab.git"
FORGE_URL = "https://github.com/sovereign-codex/AVOT-forge.git"
PROFILE_DIR = ROOT / "compatibility/forge_return/profiles/007"
SEALED = MANIFEST["ordered_parents"][0]["commit"]


def run(root, script, *args, timeout=120):
    print(f"{root}: {script} {' '.join(map(str, args))}", flush=True)
    subprocess.run([sys.executable, "-B", str(script), *map(str, args)], cwd=root,
                   env=ENV, timeout=timeout, check=True)


def fetch(root, url, sources):
    root.mkdir()
    git(root, "init", "--quiet", "--bare")
    git(root, "fetch", "--no-tags", "--no-recurse-submodules", url,
        *(f"{sha}:refs/verified/{key}" for key, sha in sources.items()))
    for key, sha in sources.items():
        require(oid(root, f"refs/verified/{key}^{{commit}}") == sha,
                "upstream_identity", f"Wrong pinned upstream object: {key}")
        print(f"Fetched and verified {key}={sha}", flush=True)


def check_custody(repository):
    records = MANIFEST["custody_blobs"]
    require(len(records) == 56 and len({(row["commit"],row["path"]) for row in records}) == 56,
            "custody_count", "Expected 56 distinct historical identities")
    for row in records:
        ref = f"{row['commit']}:{row['path']}"
        raw = git(repository, "cat-file", "blob", ref)
        require(oid(repository, ref) == row["git_blob"] and sha256(raw).hexdigest() == row["sha256"]
                and len(raw) == row["bytes"], "custody_drift", f"Historical source differs: {ref}")
    print("Verified all 56 historical Git blob identities, SHA-256 digests and sizes.", flush=True)


def candidate_phase(args, profile):
    spec = util.spec_from_file_location("sealed_profile_007", PROFILE_DIR / "verify.py")
    guard = util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    guard.verify_checkout(args.historical, profile["checkouts"]["pr64"])
    guard.verify_checkout(args.forge, profile["checkouts"]["forge"])
    guard.verify_pins(ROOT, profile["checkouts"]["candidate"]["files"])
    print(f"Reconciled CI candidate {args.expect_head} phase={args.phase}", flush=True)
    if args.phase == "regressions":
        guard.candidate_regression_tests(ROOT, profile)
    else:
        frozen = ROOT / "compatibility/forge_return/expected-report.json"
        require(sha256(frozen.read_bytes()).hexdigest() == MANIFEST["frozen_report_sha256"],
                "frozen_report_drift", "Frozen report bytes differ")
        guard.review_historical_lock(args.historical, args.forge, ROOT)
        guard.candidate_forge_tests(args.forge, ROOT, profile)


def replay(args, profile):
    with TemporaryDirectory(prefix="forge-integration-replay-") as directory:
        work = Path(directory)
        sealed, historical, forge = work / "sealed", work / "historical", work / "forge"
        lab_repo, forge_repo = work / "lab.git", work / "forge.git"
        historic_sha = profile["checkouts"]["pr64"]["commit"]
        forge_sha = profile["checkouts"]["forge"]["commit"]
        fetch(lab_repo, LAB_URL, {**MANIFEST["custody_heads"], "historical":historic_sha, "sealed":SEALED})
        fetch(forge_repo, FORGE_URL, {"forge":forge_sha})
        check_custody(lab_repo)
        for repo, checkout, sha in ((lab_repo,sealed,SEALED), (lab_repo,historical,historic_sha), (forge_repo,forge,forge_sha)):
            git(repo, "worktree", "add", "--detach", str(checkout), sha)
            require(oid(checkout, "HEAD") == sha, "upstream_identity", "Detached source checkout differs")
        run(sealed, ".github/ci/forge-compatibility/verify.py", "--expect-head", SEALED, timeout=420)
        for phase in ("regressions", "guarded"):
            run(ROOT, Path(__file__).resolve(), "--expect-head", args.expect_head, "--phase", phase,
                "--historical", historical, "--forge", forge)
        print(json.dumps({"candidate":args.expect_head, "historical_identities_verified":56,
                          "result":"pass", "institutional_effect":"none"}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-head", required=True)
    parser.add_argument("--phase", choices=("regressions","guarded"))
    parser.add_argument("--historical", type=Path)
    parser.add_argument("--forge", type=Path)
    args = parser.parse_args()
    verify(ROOT, args.expect_head)
    profile = json.loads((PROFILE_DIR / "profile.json").read_bytes())
    if args.phase:
        if not args.historical or not args.forge:
            parser.error("Candidate phases require both pinned checkout directories")
        candidate_phase(args, profile)
    else:
        replay(args, profile)


if __name__ == "__main__":
    main()
