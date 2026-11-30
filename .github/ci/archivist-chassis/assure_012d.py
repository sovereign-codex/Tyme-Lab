"""Attest the sealed CI-only 012D transition, then run inherited assurance."""
import argparse
import json
import re

from assure_012b import (
    CI,
    PUBLISHED,
    PUBLISHED_TREE,
    WORKFLOW,
    blob,
    canonical,
    commit_identity,
    ensure_object,
    exact_git_delta,
    execute_assurance,
    git,
    original,
    proof,
    require,
    ROOT,
)

HISTORICAL_HEAD = "617d09338f7cdd3a3cc8434188d44f8a919a7099"
HISTORICAL_TREE = "848c0276e71c5baeec70cc5b3f46708680913adc"
HISTORICAL_PREPARATION = "30763f0f218903d1502e398913610e1bc6093601"
SEAL = CI / "transition-012d.json"
PREPARATION_PATHS = {
    str(CI / "assure_012b.py"): "M",
    str(CI / "assure_012d.py"): "A",
    str(CI / "lineage_controls_012d.py"): "A",
    WORKFLOW: "M",
}


def seal_document(prepared):
    _, tree, *parents = commit_identity(prepared)
    require(parents == [HISTORICAL_HEAD], "Wrong prepared transition parent")
    return {
        "version": "archivist-assurance/012d",
        "historical_parent": HISTORICAL_HEAD,
        "prepared_commit": prepared,
        "prepared_tree": tree,
        "reviewed_blobs": exact_git_delta(HISTORICAL_HEAD, prepared, PREPARATION_PATHS),
    }


def attest(head, base_ref, base, event_merge):
    require(git(ROOT, "rev-parse", "HEAD") == head, "Unexpected checkout")
    require(not git(ROOT, "status", "--porcelain=v1", "--untracked-files=all"), "Dirty checkout")
    require(commit_identity(HISTORICAL_HEAD) == [HISTORICAL_HEAD, HISTORICAL_TREE, HISTORICAL_PREPARATION],
            "Historical 012B candidate changed")
    require(commit_identity(HISTORICAL_PREPARATION)[2:] == [PUBLISHED], "Historical preparation parent changed")
    require(commit_identity(PUBLISHED) == [PUBLISHED, PUBLISHED_TREE, original.RECONCILIATION],
            "Published chassis identity changed")
    require(commit_identity(original.RECONCILIATION)[2:] == original.PARENTS, "Wrong reconciliation parents")
    require(base_ref in original.BASES and original.BASES[base_ref] == base, "Unreviewed event base")

    seal_bytes = blob(ROOT, head, SEAL)
    prepared = json.loads(seal_bytes)["prepared_commit"]
    require(isinstance(prepared, str) and re.fullmatch(r"[0-9a-f]{40}", prepared), "Invalid prepared transition identity")
    _, tree, *parents = commit_identity(head)
    require(parents == [prepared], "Wrong sealed transition parent")
    expected = seal_document(prepared)
    seal_blobs = exact_git_delta(prepared, head, {str(SEAL): "A"})
    require(seal_bytes == canonical(expected), "Transition seal does not match the reviewed content")
    require(git(ROOT, "merge-base", base, head) == base, "Event base is outside head ancestry")
    require(git(ROOT, "merge-tree", "--write-tree", base, head) == tree, "Unexpected test-merge tree")
    ensure_object(event_merge)
    require(commit_identity(event_merge) == [event_merge, tree, base, head], "Wrong event test-merge tree or parents")
    proof({
        "head": head,
        "tree": tree,
        "ordered_parents": parents,
        "historical_head": HISTORICAL_HEAD,
        "historical_tree": HISTORICAL_TREE,
        "historical_preparation": HISTORICAL_PREPARATION,
        "published_head": PUBLISHED,
        "reconciliation": original.RECONCILIATION,
        "reconciliation_parents": original.PARENTS,
        "event_base_ref": base_ref,
        "event_base": base,
        "event_test_merge": event_merge,
        "event_test_merge_parents": [base, head],
        "reviewed_blobs": expected["reviewed_blobs"],
        "transition_seal_blob": seal_blobs[str(SEAL)],
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-head", required=True)
    parser.add_argument("--event-base-ref", required=True)
    parser.add_argument("--event-base", required=True)
    parser.add_argument("--event-merge", required=True)
    parser.add_argument("--lineage-only", action="store_true")
    args = parser.parse_args()
    attest(args.expect_head, args.event_base_ref, args.event_base, args.event_merge)
    if not args.lineage_only:
        execute_assurance()


if __name__ == "__main__":
    main()
