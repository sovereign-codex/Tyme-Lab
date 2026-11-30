"""Verify the exact reviewed reconciliation and its single CI-only child."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
MANIFEST = json.loads((HERE / "lineage.json").read_bytes())
ENV = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
GIT = ["git", "-c", "credential.helper=", "-c", "core.askPass="]


class Refusal(Exception):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def require(condition, code, detail):
    if not condition:
        raise Refusal(code, detail)


def git(root, *args):
    result = subprocess.run(
        [*GIT, *args], cwd=root, env=ENV, capture_output=True, timeout=120, check=False,
    )
    require(result.returncode == 0, "git_failed", f"Git {args[0]} failed")
    return result.stdout


def oid(root, expression):
    return git(root, "rev-parse", "--verify", expression).decode().strip()


def parse_commit(root, commit):
    require(re.fullmatch(r"[0-9a-f]{40}", commit), "invalid_object_id", "Expected a full Git SHA")
    try:
        body = git(root, "cat-file", "commit", commit)
    except Refusal as error:
        raise Refusal("missing_object", f"Unavailable commit {commit}") from error
    headers = body.split(b"\n\n", 1)[0].decode().splitlines()
    tree = next(line[5:] for line in headers if line.startswith("tree "))
    parents = [line[7:] for line in headers if line.startswith("parent ")]
    return tree, parents


def delta(root, start, end):
    parts = git(root, "diff", "--no-ext-diff", "--raw", "--no-renames", "--no-abbrev", "-z", start, end).split(b"\0")
    return {path.decode(): columns.decode()[1:].split() for columns, path in zip(parts[0:-1:2], parts[1:-1:2])}


def verify_preserved(root, revision):
    for path, key in (("compatibility/forge_return", "forge_tree"),
                      (".github/ci/forge-compatibility", "sealed_verifier_tree")):
        try:
            observed = oid(root, f"{revision}:{path}")
        except Refusal as error:
            raise Refusal("historical_drift", f"Missing retained path {path}") from error
        require(observed == MANIFEST[key], "historical_drift", f"Retained path changed: {path}")


def verify(root, expected, event_base=None, event_merge=None):
    require(re.fullmatch(r"[0-9a-f]{40}", expected), "checkout_mismatch", "Expected the complete event head SHA")
    head = oid(root, "HEAD")
    require(head == expected, "checkout_mismatch", "Checkout does not match the exact event head")
    require(not git(root, "status", "--porcelain=v1", "--untracked-files=all"),
            "dirty_checkout", "Expected a clean checkout")
    require(git(root, "rev-parse", "--is-shallow-repository").strip() == b"false",
            "missing_object", "A shallow checkout cannot prove ancestry")

    reviewed = MANIFEST["reconciliation"]
    for anchor in [reviewed, *MANIFEST["ordered_parents"]]:
        tree, _ = parse_commit(root, anchor["commit"])
        require(tree == anchor["tree"], "pinned_tree", "Pinned object tree differs")
        try:
            git(root, "cat-file", "-e", f"{tree}^{{tree}}")
        except Refusal as error:
            raise Refusal("missing_object", f"Unavailable tree {tree}") from error

    correction_tree, correction_parents = parse_commit(root, head)
    require(len(correction_parents) == 1, "correction_parent", "Expected one direct CI correction parent")
    reconciliation, = correction_parents
    tree, parents = parse_commit(root, reconciliation)
    expected_parents = [entry["commit"] for entry in MANIFEST["ordered_parents"]]
    require(parents == expected_parents, "reconciliation_parents", "Reconciliation parent identities or order differ")
    verify_preserved(root, reconciliation)
    for base, key in zip(parents, ("delta_from_published", "delta_from_main")):
        require(delta(root, base, reconciliation) == MANIFEST[key],
                "reconciliation_delta", f"Reconciliation does not match the reviewed blob scope from {base}")
    require(reconciliation == reviewed["commit"] and tree == reviewed["tree"],
            "reconciliation_identity", "Reconciliation commit or tree differs")
    require(git(root, "merge-tree", "--write-tree", *parents).decode().strip() == tree,
            "reconciliation_delta", "Reconciliation differs from a clean two-parent integration")

    verify_preserved(root, head)
    changes = delta(root, reconciliation, head)
    observed = {path: row[-1] for path, row in changes.items()}
    require(observed == MANIFEST["ci_only_paths"] and all(row[1] == "100644" for row in changes.values()),
            "correction_delta", "The correction must have only the approved regular CI files")
    git(root, "diff", "--check", reconciliation, head)

    fact = {
        "version": MANIFEST["version"], "candidate": head, "candidate_tree": correction_tree,
        "candidate_parents": correction_parents, "reconciliation": reconciliation,
        "reconciliation_tree": tree, "reconciliation_parents": parents,
        "ci_only_delta": changes, "institutional_effect": "none",
    }
    if event_base is not None or event_merge is not None:
        require(event_base in (parents[1], MANIFEST["retained_pr_base"]) and event_merge is not None,
                "event_base", "The workflow requires the pinned retained base or integrated main and a test merge")
        event_tree, event_parents = parse_commit(root, event_merge)
        require(event_parents == [event_base, head] and event_tree == correction_tree,
                "test_merge_identity", "GitHub test-merge parents or tree differ")
        fact.update(event_base=event_base, test_merge=event_merge, test_merge_tree=event_tree)
    return fact


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-head", required=True)
    parser.add_argument("--event-base")
    parser.add_argument("--test-merge")
    args = parser.parse_args()
    try:
        result = verify(ROOT, args.expect_head, args.event_base, args.test_merge)
    except Refusal as error:
        print(json.dumps({"result":"refused", "code":error.code, "detail":str(error),
                          "institutional_effect":"none"}), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
