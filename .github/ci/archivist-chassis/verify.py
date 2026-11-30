"""Bounded PR #65 checks on the exact reviewed local chassis transition."""
import argparse
from hashlib import sha256
from importlib import util
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[3]
FORGE_RETURN = Path("compatibility/forge_return")
PROFILE = "forge-chassis/012"
RECONCILIATION = "8aa625f53ce23a087eede1863504d4232e23d69f"
PARENTS = ["140f92290759961292b156e3e83aebf28699bbee", "acae83500c5f51b31ec8c6cb888b56ca4c84ed13"]
BASES = {"main": PARENTS[1], "review/forge-offline-return-pr63": "4c8a5efd61b262783f73b7dbe053ab6e44ae5a30"}
ARCHIVIST = "4a6ab60069e4d5adea8e29a98670bd90f1536353"
FORGE = "5c58918435d469193121fbd6ef02ccb8a876a9ee"
HISTORICAL = "996fa78ac471547ddeea8074819628bff2ce8ddf"
SEALED = "adca86743646dac0cfb3c10a5c147bea92825dfe"
FROZEN = "e4bc3094074dd0cd13578e4a3257bdc04753155c7d9a154c705e45db057fe5b9"
GIT = ["git", "-c", "credential.helper=", "-c", "core.askPass="]
ENV = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
LANE = {
    f"M\t{FORGE_RETURN / 'CHASSIS_PROBE.md'}", f"M\t{FORGE_RETURN / 'chassis_probe.py'}",
    f"M\t{FORGE_RETURN / 'chassis_cases.py'}", f"M\t{FORGE_RETURN / 'README.md'}",
    f"A\t{FORGE_RETURN / 'chassis_profiles/012/monitor.json'}",
    "A\t.github/ci/archivist-chassis/verify.py",
    "A\t.github/workflows/archivist-chassis-probe-tests.yml",
}


def require(value, detail):
    if not value:
        raise SystemExit(detail)


def git(root, *args):
    return subprocess.check_output([*GIT, *args], cwd=root, env=ENV, timeout=90, text=True).strip()


def command(root, script, *args, timeout=120, capture=False):
    argv = [sys.executable, "-B", str(script), *map(str, args)]
    print(f"{root}: {argv}", flush=True)
    return subprocess.run(argv, cwd=root, env=ENV, check=True, capture_output=capture, timeout=timeout).stdout


def attest(head):
    require(git(ROOT, "rev-parse", "HEAD") == head, "Unexpected checkout")
    require(not git(ROOT, "status", "--porcelain=v1", "--untracked-files=all"), "Dirty checkout")
    require(git(ROOT, "show", "-s", "--format=%P", head) == RECONCILIATION, "Wrong CI transition parent")
    require(git(ROOT, "show", "-s", "--format=%P", RECONCILIATION).split() == PARENTS, "Wrong reconciliation parents")
    require(git(ROOT, "rev-parse", f"{RECONCILIATION}^{{tree}}") == git(ROOT, "merge-tree", "--write-tree", *PARENTS),
            "Wrong reconciliation tree")
    require(set(git(ROOT, "diff", "--name-status", RECONCILIATION, head).splitlines()) == LANE, "Unexpected transition delta")
    require(git(ROOT, "rev-parse", f"{head}:{FORGE_RETURN / 'chassis_boundary.py'}") ==
            git(ROOT, "rev-parse", f"{PARENTS[0]}:{FORGE_RETURN / 'chassis_boundary.py'}"),
            "Historical worker changed")
    print(json.dumps({"head":head,"tree":git(ROOT,"rev-parse","HEAD^{tree}"),
                      "reconciliation":RECONCILIATION,"reconciliation_parents":PARENTS,
                      "institutional_effect":"none"}),flush=True)


def fetch(work, name, repo, commit):
    checkout = work / name
    checkout.mkdir()
    git(checkout, "init", "--quiet")
    git(checkout, "fetch", "--no-tags", "--no-recurse-submodules", f"https://github.com/sovereign-codex/{repo}.git", commit)
    git(checkout, "switch", "--detach", "FETCH_HEAD")
    require(git(checkout, "rev-parse", "HEAD") == commit, f"Wrong {name} pin")
    return checkout


def fingerprint(folder):
    return {file.name:sha256(file.read_bytes()).hexdigest() for file in folder.iterdir() if file.is_file()}


def assert_gate(gate):
    require((gate["disposition"], gate["packet_consistency"]) == ("blocked_authorization","not_checked"),
            "Institutional gate changed")


def chassis(work,forge,archivist):
    command(ROOT, FORGE_RETURN / "chassis_cases.py", "--monitor-profile", PROFILE, "--forge-root", forge, "--archivist-root", archivist)
    bundle = work / "bundle"
    script = FORGE_RETURN / "chassis_probe.py"
    anchor = json.loads(command(ROOT, script, "run", "--monitor-profile", PROFILE, "--forge-root", forge,
                                "--archivist-root", archivist, "--output", bundle, capture=True))
    before = fingerprint(bundle)
    report = json.loads(command(ROOT, script, "readback", "--monitor-profile", PROFILE, "--bundle", bundle,
        "--manifest-sha256", anchor["expected_manifest_sha256"], "--assignment-id", anchor["expected_assignment_id"],
        "--request-id", anchor["expected_request_id"], capture=True))
    require(fingerprint(bundle) == before, "Readback modified the evidence")
    assert_gate(report["monitor_gate"])
    require(report["institutional_effect"] == "none" and report["authenticated_custody"] == "not_established" and
            not report["model_inference_executed"] and not report["forge_production_runtime_executed"],
            "Unsupported execution or custody claim")
    print(json.dumps({"caller_anchor":anchor,"readback":report,"retained_file_sha256":before}),flush=True)


def candidate_forge(historical, forge):
    path=ROOT / FORGE_RETURN / "profiles/007"
    profile=json.loads((path / "profile.json").read_bytes())
    spec=util.spec_from_file_location("sealed_007", path / "verify.py")
    module=util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.verify_checkout(historical,profile["checkouts"]["pr64"])
    module.verify_checkout(forge,profile["checkouts"]["forge"])
    module.verify_pins(ROOT,profile["checkouts"]["candidate"]["files"])
    require(sha256((ROOT / FORGE_RETURN / "expected-report.json").read_bytes()).hexdigest()==FROZEN,
            "Frozen report changed")
    module.review_historical_lock(historical,forge,ROOT)
    module.candidate_forge_tests(forge,ROOT,profile)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-head",required=True)
    parser.add_argument("--event-base-ref")
    parser.add_argument("--event-base")
    parser.add_argument("--event-merge")
    args=parser.parse_args()
    attest(args.expect_head)
    if args.event_base_ref is not None:
        require(BASES.get(args.event_base_ref) == args.event_base, "Unreviewed event base")
        require(git(ROOT,"merge-base",args.event_base,args.expect_head) == args.event_base, "Event base is outside head ancestry")
        expect_tree=git(ROOT,"rev-parse","HEAD^{tree}")
        require(git(ROOT,"merge-tree","--write-tree",args.event_base,args.expect_head)==expect_tree,
                "Unexpected simulated test-merge tree")
        print(json.dumps({"event_base":args.event_base,"event_test_merge_observed":args.event_merge,
                          "locally_computed_test_merge_tree":expect_tree}),flush=True)
    with TemporaryDirectory(prefix="archivist-chassis-ci-") as temp:
        work=Path(temp)
        forge=fetch(work,"forge","AVOT-forge",FORGE)
        archivist=fetch(work,"archivist","AVOT-ARCHIVIST",ARCHIVIST)
        historic=fetch(work,"historic65","Tyme-Lab",PARENTS[0])
        command(historic,FORGE_RETURN / "chassis_cases.py","--forge-root",forge,"--archivist-root",archivist)
        chassis(work,forge,archivist)
        historical=fetch(work,"historic64","Tyme-Lab",HISTORICAL)
        sealed=fetch(work,"sealed64","Tyme-Lab",SEALED)
        command(sealed,".github/ci/forge-compatibility/verify.py","--expect-head",SEALED,timeout=420)
        candidate_forge(historical,forge)


if __name__ == "__main__":
    main()
