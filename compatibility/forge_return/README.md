# Synthetic Forge return compatibility

Run from the Tyme-Lab root with Python 3.12, PyYAML and jsonschema available locally.

```sh
python -B compatibility/forge_return/verify.py --forge-root ../AVOT-forge
```

Append `--report` to emit the local classification. Both modes check the input file bytes against sources.json before importing repository modules. Supply trusted local source roots. Each lock entry identifies the reviewed commit and relevant Git blobs. The check also works with an extracted snapshot and does not verify Git history or authenticate anyone.

The fixture resolves the registered Archivist identity, formats a Forge invocation and joins an explicitly simulated result to the retained Lab inputs. The proposed adapter is test-only. The normal monitor workflow does not discover these cases automatically. The review clock and tool snapshots come from the pinned PR #63 synthetic fixture. Readiness and activation fields describe that scenario. Provider authentication, real authorization and runtime completion remain unestablished.

The regression test compares the entire generated report, including retained file hashes, to expected-report.json from the original review. Inspect any differences before changing the fixture, report or pins together. The offline run uses temporary directories and a Python audit guard for socket, subprocess and AVOT entrypoint imports. Use a trusted Python environment.

## Bounded deterministic execution

[CHASSIS_PROBE.md](CHASSIS_PROBE.md) describes a separate opt-in local test adapter
for the existing Archivist deterministic callable. It runs pinned code in a
restricted child, retains output, and verifies a separate readback against a
caller-held anchor. The production Forge registration and this synthetic
fixture remain unchanged. Its full institutional monitor gate remains blocked;
local execution does not establish authenticated custody or Office adoption.

## Repository retention and receipt readback

[CHASSIS_CUSTODY.md](CHASSIS_CUSTODY.md) connects that exact retained run to a
content-addressed review path and a separate immutable location record. The
read-only adapter checks caller-held identities and digests, retrieves the
fixed file set through an injected reader, and reuses the original semantic
readback. Saved-response replay is explicitly labelled as replay. Repository
retrieval evidence remains separate from institutional acceptance.

The custody instructions record the historical verifier. From the integrated
checkout, use the versioned replay command to read the original evidence with
that verifier and the caller-held identities. This path reconstructs the
saved responses from pinned Git objects and checks the saved snapshot digest.

```sh
python -B .github/ci/archivist-custody/014/verify.py --expect-head "$(git rev-parse HEAD)" --custody-only
```

The replay checks an existing run in a separate process. The integrated
`forge-chassis/012` profile remains the path for new synthetic chassis tests.
