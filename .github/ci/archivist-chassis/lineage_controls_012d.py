"""Run and verify all 15 sealed lineage controls in a disposable Git repository."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import assure_012d as lane

BASE_REF = "review/forge-offline-return-pr63"
BASE = lane.original.BASES[BASE_REF]
MAIN = lane.original.BASES["main"]
SCRIPT = lane.CI / "assure_012d.py"
PROBE = lane.original.FORGE_RETURN / "chassis_probe.py"
ROSTER = {
    "reviewed existing-base transition": None,
    "reviewed main-base transition": None,
    "stale published test-merge": "Wrong event test-merge tree or parents",
    "checkout mismatch": "Unexpected checkout",
    "wrong named base": "Unreviewed event base",
    "malformed test-merge identity": "Missing or invalid Git revision",
    "reversed test-merge parents": "Wrong event test-merge tree or parents",
    "test-merge tree substitution": "Wrong event test-merge tree or parents",
    "additional test-merge parent": "Wrong event test-merge tree or parents",
    "wrong seal commit parent": "Wrong sealed transition parent",
    "non-canonical seal": "Transition seal does not match the reviewed content",
    "unauthorized implementation change in seal commit": "Unauthorized CI transition paths",
    "different checkout with exact external head pin": "Unexpected checkout",
    "re-sealed implementation change in preparation": "Unauthorized CI transition paths",
    "unsealed workflow blob substitution": "Wrong sealed transition parent",
}
ENV = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0",
           GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, PYTHONDONTWRITEBYTECODE="1",
           GIT_AUTHOR_NAME="Archivist lineage fixture", GIT_AUTHOR_EMAIL="archivist-ci@localhost",
           GIT_COMMITTER_NAME="Archivist lineage fixture", GIT_COMMITTER_EMAIL="archivist-ci@localhost",
           GIT_AUTHOR_DATE="2001-02-03T04:05:06+00:00", GIT_COMMITTER_DATE="2001-02-03T04:05:06+00:00")
OID = re.compile(r"[0-9a-f]{40}")
IDENTITY_KEYS = {"commit", "tree", "ordered_parents"}


def git(checkout, *args, data=None):
    return subprocess.check_output(["git", *args], cwd=checkout, env=ENV, input=data, timeout=25).decode().strip()


def identity(checkout, revision):
    sha, tree, *parents = git(checkout, "show", "-s", "--format=%H %T %P", revision).split()
    return {"commit": sha, "tree": tree, "ordered_parents": parents}


def is_oid(value):
    return isinstance(value, str) and OID.fullmatch(value) is not None


def is_identity(value):
    return (isinstance(value, dict) and value.keys() == IDENTITY_KEYS and
            is_oid(value["commit"]) and is_oid(value["tree"]) and
            isinstance(value["ordered_parents"], list) and all(map(is_oid, value["ordered_parents"])))


def make_commit(checkout, label, tree, *parents):
    options = [part for parent in parents for part in ("-p", parent)]
    return git(checkout, "commit-tree", tree, *options, "-m", f"012D synthetic lineage: {label}")


def change_path(checkout, revision, path, raw):
    git(checkout, "read-tree", revision)
    blob = git(checkout, "hash-object", "-w", "--stdin", data=raw)
    git(checkout, "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}")
    return git(checkout, "write-tree")


def control(checkout, candidate, label, event_head, event_merge, *, ref=BASE_REF, base=BASE):
    expected = ROSTER[label]
    command = [sys.executable, "-B", str(SCRIPT), "--lineage-only", "--expect-head", event_head,
               "--event-base-ref", ref, "--event-base", base, "--event-merge", event_merge]
    result = subprocess.run(command, cwd=checkout, env=ENV, capture_output=True, text=True, timeout=30)
    accepted = expected is None
    passed = (result.returncode == 0 and not result.stderr) if accepted else (
        result.returncode == 1 and result.stderr.strip() == expected and not result.stdout)
    public = {
        "kind": "lineage_control",
        "control": label,
        "candidate": candidate,
        "checkout": identity(checkout, "HEAD"),
        "event_head": event_head,
        "event_base_ref": ref,
        "event_base": base,
        "event_test_merge": event_merge,
        "synthetic_merge": identity(checkout, event_merge) if OID.fullmatch(event_merge) else None,
        "fixture_kind": "disposable_local_git_objects",
        "expected_rejection": expected,
        "exit_status": result.returncode,
        "result": "pass" if passed else "fail",
        "stderr": result.stderr.strip(),
        "institutional_effect": "none",
    }
    if accepted and passed:
        public["attestation"] = json.loads(result.stdout)
    print(json.dumps(public, sort_keys=True), flush=True)
    lane.require(passed, f"Unexpected outcome for lineage control: {label}")


def run_controls(head):
    lane.require(git(lane.ROOT, "rev-parse", "HEAD") == head, "Harness checkout differs from candidate")
    _, tree, prepared = lane.commit_identity(head)
    with TemporaryDirectory(prefix="archivist-lineage-012d-") as folder:
        repo = Path(folder)
        git(repo, "init", "--quiet", "--template=")
        git(repo, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", str(lane.ROOT), head)
        git(repo, "switch", "--detach", "--quiet", head)

        def run(label, event_head, merge, **base):
            control(repo, head, label, event_head, merge, **base)

        existing = make_commit(repo, "existing base", tree, BASE, head)
        retarget = make_commit(repo, "main base", tree, MAIN, head)
        # Replay the published merge shape with its exact historical tree and parents.
        # This keeps the stale control available after GitHub updates the merge ref.
        stale = make_commit(repo, "published merge shape", lane.PUBLISHED_TREE, BASE, lane.PUBLISHED)
        run("reviewed existing-base transition", head, existing)
        run("reviewed main-base transition", head, retarget, ref="main", base=MAIN)
        run("stale published test-merge", head, stale)
        run("checkout mismatch", lane.PUBLISHED, existing)
        run("wrong named base", head, existing, ref="main")
        run("malformed test-merge identity", head, "invalid")

        reversed_order = make_commit(repo, "reversed merge parents", tree, head, BASE)
        wrong_tree = make_commit(repo, "wrong merge tree", lane.PUBLISHED_TREE, BASE, head)
        indirect_parent = make_commit(repo, "extra merge parent", tree, BASE, head, lane.HISTORICAL_HEAD)
        run("reversed test-merge parents", head, reversed_order)
        run("test-merge tree substitution", head, wrong_tree)
        run("additional test-merge parent", head, indirect_parent)

        wrong_parent = make_commit(repo, "wrong seal parent", tree, lane.HISTORICAL_HEAD)
        git(repo, "switch", "--detach", "--quiet", wrong_parent)
        run("wrong seal commit parent", wrong_parent, wrong_tree)

        current_seal = (lane.ROOT / lane.SEAL).read_bytes()
        noncanonical = change_path(repo, head, lane.SEAL, current_seal + b"\n")
        bad_seal = make_commit(repo, "non-canonical seal", noncanonical, prepared)
        git(repo, "reset", "--hard", bad_seal)
        run("non-canonical seal", bad_seal, wrong_tree)

        modified_probe = (lane.ROOT / PROBE).read_bytes() + b"\n# disposable lineage fixture\n"
        changed_tree = change_path(repo, head, PROBE, modified_probe)
        changed_head = make_commit(repo, "changed implementation in seal", changed_tree, prepared)
        git(repo, "reset", "--hard", changed_head)
        run("unauthorized implementation change in seal commit", changed_head, wrong_tree)
        run("different checkout with exact external head pin", head, wrong_tree)

        changed_tree = change_path(repo, prepared, PROBE, modified_probe)
        changed_prepared = make_commit(repo, "changed preparation implementation", changed_tree, lane.HISTORICAL_HEAD)
        seal = json.loads(current_seal)
        seal["prepared_commit"] = changed_prepared
        seal["prepared_tree"] = changed_tree
        resealed_tree = change_path(repo, changed_prepared, lane.SEAL, lane.canonical(seal))
        changed_head = make_commit(repo, "re-sealed changed implementation", resealed_tree, changed_prepared)
        git(repo, "reset", "--hard", changed_head)
        run("re-sealed implementation change in preparation", changed_head, wrong_tree)

        changed_workflow = (lane.ROOT / lane.WORKFLOW).read_bytes() + b"\n# disposable lineage fixture\n"
        changed_tree = change_path(repo, prepared, lane.WORKFLOW, changed_workflow)
        changed_prepared = make_commit(repo, "changed preparation workflow", changed_tree, lane.HISTORICAL_HEAD)
        changed_head = make_commit(repo, "unsealed workflow change", tree, changed_prepared)
        git(repo, "reset", "--hard", changed_head)
        run("unsealed workflow blob substitution", changed_head, wrong_tree)


def check_records(head, path):
    lane.require(git(lane.ROOT, "rev-parse", "HEAD") == head, "Receipt checkout differs from candidate")
    candidate = identity(lane.ROOT, head)
    rows = [json.loads(line) for line in Path(path).read_text().splitlines()]
    lane.require([row.get("control") for row in rows] == list(ROSTER), "Missing, duplicate, or out-of-order lineage control")
    for row in rows:
        label = row["control"]
        expected = ROSTER[label]
        lane.require(row["kind"] == "lineage_control" and row["candidate"] == head and row["result"] == "pass" and
                     row["expected_rejection"] == expected and row["institutional_effect"] == "none" and
                     row.get("fixture_kind") == "disposable_local_git_objects",
                     f"Incomplete execution evidence for {label}")
        base = MAIN if label == "reviewed main-base transition" else BASE
        ref = "main" if label in {"reviewed main-base transition", "wrong named base"} else BASE_REF
        lane.require(is_oid(row.get("event_head")) and row.get("event_base") == base and
                     row.get("event_base_ref") == ref and is_identity(row.get("checkout")),
                     f"Invalid tested identities for {label}")
        lane.require(row["exit_status"] == (0 if expected is None else 1) and row["stderr"] == (expected or ""),
                     f"Unexpected exit or diagnostic for {label}")
        merge = row.get("synthetic_merge")
        event_merge = row.get("event_test_merge")
        if label == "malformed test-merge identity":
            lane.require(event_merge == "invalid" and "synthetic_merge" in row and merge is None,
                         f"Missing malformed test-merge evidence for {label}")
        else:
            parents = 3 if label == "additional test-merge parent" else 2
            lane.require(is_identity(merge) and merge["commit"] == event_merge and
                         len(merge["ordered_parents"]) == parents,
                         f"Missing synthetic merge identity for {label}")
        if expected is None:
            attestation = row["attestation"]
            lane.require(row["checkout"] == candidate and row["event_head"] == head and
                         merge["tree"] == candidate["tree"] and merge["ordered_parents"] == [base, head] and
                         attestation["head"] == head and attestation["tree"] == candidate["tree"] and
                         attestation["event_test_merge"] == merge["commit"] and
                         attestation["event_test_merge_parents"] == [base, head],
                         f"Positive lineage evidence differs for {label}")
    lane.proof({"kind": "lineage_control_completion", "candidate": head, "tree": candidate["tree"],
                "positive_passed": 2, "rejection_passed": 13, "total": len(rows),
                "controls": list(ROSTER)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-head", required=True)
    parser.add_argument("--check", type=Path, help="Require a complete ordered set of successful JSONL execution records")
    args = parser.parse_args()
    if args.check is None:
        run_controls(args.expect_head)
    else:
        check_records(args.expect_head, args.check)


if __name__ == "__main__":
    main()
