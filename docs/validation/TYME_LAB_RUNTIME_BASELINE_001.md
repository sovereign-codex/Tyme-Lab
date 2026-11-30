# TYME-LAB-RUNTIME-BASELINE-001 — bounded repair

**Posture:** experimental review branch only; not production; no autonomous dispatch; no authority promotion.

## Observed baseline

An October 28 Codex onboarding run reported 221 Python tests passing, while a real CLI invocation raised an error because backend.cms_bindings.execute was absent and the static browser entry imported two missing paths. The baseline reported success on existing tests, not on application entry points. The account's later Codex Tasks environment registry did not expose a registered host, and a subsequent task reported an out-of-credits error. No inference or production runtime is certified by this document.

## Change scope

- main.js: repair two ES module import paths to existing files:
  - tyme/arbitration/spawnArbitersFromPolicy.js
  - tyme/phase6Resolver.js
  - The synthetic session uses a dedicated browser storage key. Clear Session
    clears that session, and reload restores its selection. The historical
    ledger stays at its original key.
- backend/cms_bindings.py: supply the six-field compatibility result expected by the existing agent and FastAPI endpoint.
  - Recognizable CMS commands return blocked, with CMS_EXECUTOR_UNAVAILABLE and mutation: not_performed.
  - Invalid inputs return blocked, with INVALID_CMS_INPUT.
  - Ordinary conversation returns unknown, maintaining the AVOT narrative fallback.
  - The adapter does not call existing directive_plan, run_plan, sh, subprocess, OpenAI or repository mutation functions.
- backend/cms_api.py: expose the existing `POST /cms/execute` shape as a
  standalone FastAPI application containing only the compatibility route.
  The legacy backend registers the same router after creating its app.
  The AVOT directory reports the returned block instead of signaling success.
- tests/test_tyme_runtime_baseline_fail_closed.py: check result schema, denied commands, unrecognized input, no invocation of mutation helpers, resolved browser paths and module exports.

## Operator validation

At the exact review commit, use Python with `fastapi`, `httpx`, `pytest`,
and `jsonschema` installed:

~~~sh
python3 -m unittest discover -s tests -p 'test_tyme_runtime_baseline_fail_closed.py' -v
python3 -m pytest -q
~~~

For browser integration, serve the static Laboratory and the isolated CMS
compatibility route on localhost. Exercise the mock session and the CMS UI,
and inspect the browser console and network. The test server must use the
`backend.cms_api` app or router.

## Holds and acceptance

- This patch does NOT restore actual CMS execution, nor authorize legacy writer helpers.
- The full `backend.main` application still fails to import the legacy
  `BaseAVOT` dependency. Runtime routes and the manual legacy CMS writer
  remain outside this rehabilitation.
- Commands must remain denied until a separate, reviewed parser, operation and permission contract exists.
- Preserve error cases and actual test logs as evidence; earlier onboarding results are historical and not exact-head tests of this patch.
- Independent code review and on-environment reproduction are required before merge.
- No merge, release, Cloudflare mutation, Notion write, or privileged runtime use is authorized by this review branch.
