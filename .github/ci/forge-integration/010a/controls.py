"""Exercise lineage refusals with mutations confined to disposable Git checkouts."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from lineage import ENV, GIT, MANIFEST, ROOT, Refusal, git, oid, parse_commit, verify


def refuse(label, code, root, head):
    try:
        verify(root, head)
    except Refusal as error:
        if error.code != code:
            raise RuntimeError(f"{label}: expected {code}, got {error.code}: {error}") from error
        print(json.dumps({"control":label, "refusal":code, "passed":True}), flush=True)
        return
    raise RuntimeError(f"{label}: the gate accepted an invalid checkout")


def commit(root, tree, *parents):
    argv = [item for parent in parents for item in ("-p", parent)]
    return git(root, "-c", "user.name=Lineage fixture", "-c", "user.email=lineage@example.invalid",
               "commit-tree", tree, *argv, "-m", "Disposable lineage control").decode().strip()


def switch(root, sha):
    git(root, "switch", "--detach", sha)


def changed_tree(root, work, revision, path):
    payload = work / "payload"
    payload.write_bytes(git(root, "cat-file", "blob", f"{revision}:{path}") + b"\nforged-content\n")
    blob = git(root, "hash-object", "-w", str(payload)).decode().strip()
    alternate_index = work / "control-index"
    env = dict(ENV, GIT_INDEX_FILE=str(alternate_index))
    for args in (("read-tree", revision), ("update-index", "--cacheinfo", f"100644,{blob},{path}")):
        subprocess.run([*GIT, *args], cwd=root, env=env, check=True, timeout=30)
    return subprocess.check_output([*GIT, "write-tree"], cwd=root, env=env, timeout=30, text=True).strip()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--expect-head", required=True)
    args = p.parse_args()
    verify(ROOT, args.expect_head)
    head = args.expect_head
    reconciliation = MANIFEST["reconciliation"]
    published, main = [entry["commit"] for entry in MANIFEST["ordered_parents"]]
    with TemporaryDirectory(prefix="forge-lineage-controls-") as directory:
        work = Path(directory)
        scratch, shallow = work / "full", work / "limited"
        git(work, "clone", "--quiet", "--no-hardlinks", str(ROOT), str(scratch))
        switch(scratch, head)
        ci_tree, _ = parse_commit(scratch, head)
        verify(scratch, head)
        refuse("checkout mismatch", "checkout_mismatch", scratch, published)

        parent_controls = (
            ("substituted parents", (published, f"{main}^1")),
            ("reversed parents", (main, published)),
            ("additional parents", (published, main, f"{main}^1")),
        )
        for label, lineage in parent_controls:
            forged = commit(scratch, reconciliation["tree"], *(oid(scratch, ref) for ref in lineage))
            candidate = commit(scratch, ci_tree, forged)
            switch(scratch, candidate)
            refuse(label, "reconciliation_parents", scratch, candidate)

        drift = changed_tree(scratch, work, reconciliation["commit"], "compatibility/forge_return/expected-report.json")
        forged = commit(scratch, drift, published, main)
        candidate = commit(scratch, ci_tree, forged)
        switch(scratch, candidate)
        refuse("historical drift", "historical_drift", scratch, candidate)

        implementation = changed_tree(scratch, work, head, "main.js")
        candidate = commit(scratch, implementation, reconciliation["commit"])
        switch(scratch, candidate)
        refuse("unauthorized implementation changes", "correction_delta", scratch, candidate)

        git(work, "clone", "--quiet", "--depth", "1", ROOT.as_uri(), str(shallow))
        require_shallow = shallow / ".git" / "shallow"
        require_shallow.unlink()  # Prove actual missing objects, not just the shallow marker.
        refuse("missing objects", "missing_object", shallow, head)
    print("All seven integration lineage rejection controls passed.")


if __name__ == "__main__":
    main()
