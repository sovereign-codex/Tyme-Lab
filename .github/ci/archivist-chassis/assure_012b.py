"""CI-only extension of the reviewed Archivist chassis assurance."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import verify as original

ROOT = original.ROOT
COMPAT = original.FORGE_RETURN
CI = Path(".github/ci/archivist-chassis")
SEAL = CI / "transition-012b.json"
ARCHIVE = CI / "archive-012b.json"
WORKFLOW = ".github/workflows/archivist-chassis-probe-tests.yml"
REPO = "https://github.com/sovereign-codex/Tyme-Lab.git"
PUBLISHED = "218bf3c136366f8add6c5e9e5ed74ab065b2fea9"
PUBLISHED_TREE = "fb1e86ad5c30dbe689494bc606a9821c65d26161"
PUBLISHED_MERGE = "7be124f97275265c2eb2432fd41979d7517dadc7"
PR66 = "4fc1df5d837d356206118cb64771734794401647"
BUNDLE = "f918b2a244fb623e14218b4449d50930a1a3a621"
MANIFEST = "9a4ed8d04dd6ed6dbb121644dacb2cadda7f16dfada1483369edb20ea37824d3"
LOCATOR = "f2a1f58f9bc0968570f781a264b2db4730e52aca81e2a9c9bb6949d965615d61"
SNAPSHOT = "6548da610fc262419fdc74417f619ced221c3790b6a24e0d6f4a317ab846a965"
ASSIGNMENT = "local-chassis-b8149d5d4e074437a3de4c8908802f9b"
REQUEST = ASSIGNMENT + ":request"
ARCHIVE_SHA256 = "3cd3f48880c513e0e78fbd5d71f20688080fc20fadb2070dfe41eed7d86b89ec"
PREPARATION_PATHS = {
    str(CI / "assure_012b.py"): "A",
    str(CI / "cleanup_cases.py"): "A",
    str(ARCHIVE): "A",
    WORKFLOW: "M",
}

git = original.git
require = original.require


def proof(data):
    print(json.dumps({**data, "institutional_effect": "none"}, sort_keys=True), flush=True)


def canonical(document):
    return (json.dumps(document, indent=2, sort_keys=True) + "\n").encode()


def blob(repo, revision, path):
    return subprocess.check_output([*original.GIT, "cat-file", "blob", f"{revision}:{path}"],
                                   cwd=repo, env=original.ENV, timeout=30)


def ensure_object(revision):
    require(re.fullmatch(r"[0-9a-f]{40}", revision or "") is not None, "Missing or invalid Git revision")
    try:
        kind = git(ROOT, "cat-file", "-t", revision)
    except subprocess.CalledProcessError:
        git(ROOT, "fetch", "--no-tags", "--no-recurse-submodules", REPO, revision)
        kind = git(ROOT, "cat-file", "-t", revision)
    require(kind == "commit", "Expected a Git commit object")


def exact_git_delta(old, new, expected):
    raw = git(ROOT, "diff", "--raw", "--no-abbrev", "--no-renames", old, new)
    rows = {}
    for line in raw.splitlines():
        metadata, path = line.split("\t")
        old_mode, mode, _, identity, status = metadata.removeprefix(":").split()
        require(path not in rows and mode == "100644" and
                old_mode == {"A": "000000", "M": "100644"}.get(status),
                f"Unexpected mode or operation on {path}")
        rows[path] = (status, identity)
    require({path: status for path, (status, _) in rows.items()} == expected,
            "Unauthorized CI transition paths")
    return {path: identity for path, (_, identity) in rows.items()}


def commit_identity(revision):
    return git(ROOT, "show", "-s", "--format=%H %T %P", revision).split()


def attest(head, base_ref, base, event_merge):
    require(git(ROOT, "rev-parse", "HEAD") == head, "Unexpected checkout")
    require(not git(ROOT, "status", "--porcelain=v1", "--untracked-files=all"), "Dirty checkout")
    require(commit_identity(PUBLISHED) == [PUBLISHED, PUBLISHED_TREE, original.RECONCILIATION],
            "Published chassis identity changed")
    require(commit_identity(original.RECONCILIATION)[2:] == original.PARENTS, "Wrong reconciliation parents")
    prepared_tree = git(ROOT, "merge-tree", "--write-tree", *original.PARENTS)
    require(commit_identity(original.RECONCILIATION)[1] == prepared_tree, "Wrong reconciliation tree")
    require(set(git(ROOT, "diff", "--name-status", original.RECONCILIATION, PUBLISHED).splitlines())
            == original.LANE, "Published chassis transition changed")
    require(base_ref in original.BASES and original.BASES[base_ref] == base, "Unreviewed event base")

    seal_bytes = blob(ROOT, head, SEAL)
    seal = json.loads(seal_bytes)
    prepared = seal["prepared_commit"]
    require(re.fullmatch(r"[0-9a-f]{40}", prepared) is not None, "Invalid prepared transition identity")
    prepared_identity = commit_identity(prepared)
    require(prepared_identity[2:] == [PUBLISHED], "Wrong prepared transition parent")
    head_identity = commit_identity(head)
    require(head_identity[2:] == [prepared], "Wrong sealed transition parent")
    reviewed_blobs = exact_git_delta(PUBLISHED, prepared, PREPARATION_PATHS)
    exact_git_delta(prepared, head, {str(SEAL): "A"})
    require(seal_bytes == canonical({"version": "archivist-assurance/012b",
                                    "prepared_commit": prepared, "prepared_tree": prepared_identity[1],
                                    "reviewed_blobs": reviewed_blobs, "published_parent": PUBLISHED}),
            "Transition seal does not match the reviewed content")
    tree = head_identity[1]
    require(git(ROOT, "merge-base", base, head) == base, "Event base is outside head ancestry")
    require(git(ROOT, "merge-tree", "--write-tree", base, head) == tree, "Unexpected test-merge tree")
    ensure_object(event_merge)
    require(commit_identity(event_merge) == [event_merge, tree, base, head], "Wrong event test-merge tree or parents")
    proof({"head": head, "tree": tree, "prepared_commit": prepared, "prepared_tree": prepared_identity[1],
           "published_head": PUBLISHED, "previous_test_merge": PUBLISHED_MERGE,
           "reconciliation": original.RECONCILIATION, "reconciliation_parents": original.PARENTS,
           "event_base_ref": base_ref, "event_base": base, "event_test_merge": event_merge,
           "event_test_merge_parents": [base, head], "reviewed_blobs": reviewed_blobs,
           "transition_seal_blob": git(ROOT, "rev-parse", f"{head}:{SEAL}")})


def refusal(script, expected_code, *args):
    result = subprocess.run([sys.executable, "-B", str(script), *map(str, args)],
                            cwd=ROOT, env=original.ENV, capture_output=True, timeout=45)
    response = json.loads(result.stdout)
    require(result.returncode == 1 and not result.stderr and
            response["classification"] == "local_probe_failed" and response["error_code"] == expected_code and
            response["institutional_effect"] == "none", f"Expected bounded refusal {expected_code}")
    proof({"refusal": expected_code, "exit_status": result.returncode, "response": response})


def additional_refusals(work, forge, archivist):
    script = COMPAT / "chassis_probe.py"
    refused = work / "no-profile"
    refusal(script, "source_drift", "run", "--forge-root", forge, "--archivist-root", archivist,
            "--output", refused)
    require(not refused.exists(), "Legacy source drift created output")
    bundle = work / "bundle"
    before = original.fingerprint(bundle)
    assignment = json.loads((bundle / "assignment.json").read_bytes())["assignment_id"]
    request = json.loads((bundle / "observer.json").read_bytes())["request_id"]
    wrong_digest = "0" * 64
    require(wrong_digest != before["file-manifest.json"], "Refusal requires a different caller-held digest")
    common = ("readback", "--monitor-profile", original.PROFILE, "--assignment-id", assignment,
              "--request-id", request)
    refusal(script, "manifest_anchor_mismatch", *common, "--bundle", bundle, "--manifest-sha256", wrong_digest)

    variant = work / "profile-binding-variant"
    shutil.copytree(bundle, variant)
    observer = variant / "observer.json"
    observation = json.loads(observer.read_bytes())
    require(observation["monitor_profile_sha256"] != wrong_digest, "Refusal requires a different profile digest")
    observation["monitor_profile_sha256"] = wrong_digest
    raw = canonical(observation)
    observer.write_bytes(raw)
    manifest_path = variant / "file-manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    old_observer, = [entry for entry in manifest if entry["path"] == "observer.json"]
    old_observer.update(sha256=sha256(raw).hexdigest(), size_bytes=len(raw))
    raw_manifest = canonical(manifest)
    manifest_path.write_bytes(raw_manifest)
    variant_before = original.fingerprint(variant)
    refusal(script, "monitor_profile_binding_changed", *common, "--bundle", variant,
            "--manifest-sha256", sha256(raw_manifest).hexdigest())
    require(original.fingerprint(bundle) == before and original.fingerprint(variant) == variant_before,
            "Refusal checks modified input evidence")
    proof({"refusal_controls": 3, "retained_bytes_unchanged": True})


def archived_blobs(historical_checkout):
    raw = (ROOT / ARCHIVE).read_bytes()
    require(sha256(raw).hexdigest() == ARCHIVE_SHA256, "Archive inventory changed")
    archive = json.loads(raw)
    records = archive["historical_blobs"]
    counts = Counter(row["commit"] for row in records)
    require(counts == {original.HISTORICAL: 9, original.PARENTS[0]: 9, PR66: 24, BUNDLE: 14},
            "Unexpected archive commit population")
    require(len({(row["commit"], row["path"]) for row in records}) == 56, "Duplicate historical paths")
    for revision in counts:
        require(git(historical_checkout, "cat-file", "-t", revision) == "commit", "Missing archival commit")
    for row in records:
        revision, path = row["commit"], row["path"]
        data = blob(historical_checkout, revision, path)
        require(git(historical_checkout, "rev-parse", f"{revision}:{path}") == row["git_blob"] and
                len(data) == row["bytes"] and sha256(data).hexdigest() == row["sha256"],
                f"Archived blob identity mismatch at {revision}:{path}")
    for path, expected in archive["preserved_pr64_anchor_blobs"].items():
        require(git(ROOT, "rev-parse", f"HEAD:{path}") == expected, f"Historical anchor drift at {path}")
    proof({"archived_blob_count": len(records), "archived_commit_counts": dict(counts),
           "inventory_sha256": ARCHIVE_SHA256, "archived_blobs": records,
           "preserved_forge_anchors": archive["preserved_pr64_anchor_blobs"]})
    return records


def replay_custody(work, checkout, records):
    require(git(checkout, "rev-parse", "HEAD") == PR66 and git(checkout, "rev-parse", "HEAD^") == BUNDLE,
            "Wrong historical custody lineage")
    bundle_path = COMPAT / "retained" / MANIFEST
    locator_path = COMPAT / "custody" / f"{ASSIGNMENT}.json"
    bundle_records = sorted((row for row in records if row["commit"] == BUNDLE), key=lambda row: row["path"])
    locator, = [row for row in records if row["commit"] == PR66 and row["path"] == str(locator_path)]
    require(locator["sha256"] == LOCATOR, "Historical locator digest changed")
    responses = []
    for item in [locator, *bundle_records]:
        data = blob(checkout, item["commit"], item["path"])
        path = Path(item["path"])
        require((checkout / path).read_bytes() == data, "Historical checkout differs from pinned response")
        responses.append({"repository": "sovereign-codex/Tyme-Lab", "path": str(path), "ref": item["commit"],
                          "git_blob_sha": item["git_blob"], "content": data.decode("utf-8")})
    require(len(responses) == 15 and all(Path(row["path"]).parent == bundle_path for row in responses[1:]),
            "Expected one locator and 14 retained response files")
    snapshot = work / "historical-responses.json"
    raw = canonical({"responses": responses})
    require(sha256(raw).hexdigest() == SNAPSHOT, "Pinned objects differ from the prior saved snapshot")
    snapshot.write_bytes(raw)
    anchor = work / "historical-anchor.json"
    anchor.write_bytes(canonical({"expected_assignment_id": ASSIGNMENT, "expected_request_id": REQUEST,
                                  "expected_manifest_sha256": MANIFEST}))

    before = original.fingerprint(checkout / bundle_path)
    original.command(checkout, COMPAT / "chassis_custody_cases.py", "--bundle-root", checkout / bundle_path,
                     "--run-anchor", anchor)
    report = json.loads(original.command(checkout, COMPAT / "chassis_custody.py", "replay",
        "--snapshot", snapshot, "--locator-commit", PR66, "--locator-sha256", LOCATOR,
        "--bundle-commit", BUNDLE, "--manifest-sha256", MANIFEST,
        "--assignment-id", ASSIGNMENT, "--request-id", REQUEST, capture=True))
    original.assert_gate(report["readback"]["monitor_gate"])
    acquisition = report["acquisition"]
    require(report["institutional_effect"] == "none" and report["readback"]["semantic_output"] == "pass" and
            report["verifier_source_reference"] == original.PARENTS[0] and
            not report["live_retrieval_claim"] and report["institutional_independence"] == "not_established" and
            report["source_authentication"] == "not_established_by_local_adapter" and
            acquisition["source"] == "supplied_response_replay" and acquisition["fetched_file_count"] == 15 and
            not acquisition["reader_identity_authenticated"] and not acquisition["commit_membership_authenticated"] and
            not report["readback"]["forge_production_runtime_executed"] and not report["readback"]["model_inference_executed"] and
            report["readback"]["authenticated_custody"] == "not_established",
            "Unsupported historical custody or execution claim")
    require(original.fingerprint(checkout / bundle_path) == before and
            sha256(snapshot.read_bytes()).hexdigest() == SNAPSHOT and sha256((checkout / locator_path).read_bytes()).hexdigest() == LOCATOR,
            "Historical replay modified the retained evidence")
    proof({"historical_replay": report, "prior_saved_snapshot_sha256": SNAPSHOT,
           "retained_historical_manifest_sha256": MANIFEST, "retained_historical_locator_sha256": LOCATOR,
           "retained_bytes_unchanged": True})


def execute_assurance():
    with TemporaryDirectory(prefix="archivist-assurance-012b-") as directory:
        work = Path(directory)
        original.command(ROOT, CI / "cleanup_cases.py", timeout=25)
        forge = original.fetch(work, "forge", "AVOT-forge", original.FORGE)
        archivist = original.fetch(work, "archivist", "AVOT-ARCHIVIST", original.ARCHIVIST)
        historic = original.fetch(work, "historic65", "Tyme-Lab", original.PARENTS[0])
        original.command(historic, COMPAT / "chassis_cases.py", "--forge-root", forge, "--archivist-root", archivist)
        original.chassis(work, forge, archivist)
        additional_refusals(work, forge, archivist)

        custody = original.fetch(work, "historic66", "Tyme-Lab", PR66)
        replay_custody(work, custody, archived_blobs(custody))
        historical = original.fetch(work, "historic64", "Tyme-Lab", original.HISTORICAL)
        sealed = original.fetch(work, "sealed64", "Tyme-Lab", original.SEALED)
        original.command(sealed, ".github/ci/forge-compatibility/verify.py", "--expect-head", original.SEALED, timeout=420)
        original.candidate_forge(historical, forge)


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
