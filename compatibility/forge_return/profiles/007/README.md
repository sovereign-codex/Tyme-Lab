# Forge compatibility profile 007

This opt-in profile reconciles the reviewed 006 adoption with Tyme-Lab `main` at `8956c7e575ce4142b6fcd61dbb101569aeb876b0`. It binds the integrated lineage and source bytes while preserving the earlier adoption and original PR #64 assets. The original `profiles/006` runner remains available at the exact 006 adoption commit `c43d5527950afa2841aef7125ac6729376f6c6de`.

## Offline review

Use clean Git checkouts of historical Lab `996fa78ac471547ddeea8074819628bff2ce8ddf`, Forge `5c58918435d469193121fbd6ef02ccb8a876a9ee` and the reviewed 007 adoption. The runner uses Python 3.12, PyYAML and jsonschema. From the 007 adoption root, pass the full adoption commit held by the reviewer.

```sh
python -B compatibility/forge_return/profiles/007/verify.py \
  --profile compatibility/forge_return/profiles/007/profile.json \
  --expect-head "$reviewed_adoption_commit" \
  --historical-lab-root /path/to/historical-pr64 \
  --forge-root /path/to/pinned-forge
```

The historical lock rejects the checker inherited from merged `main`. The original checkout passes 40 tests and reproduces the frozen report. The 14 consistency regressions run in a separate local CLI process. The original 28, hardening 13 and Forge 12 run under the historical offline audit guard in the integrated checkout. The candidate reproduces the frozen synthetic report byte for byte.

The report is `synthetic_readback_only` with `avot_executed: false` and `authority_effect: none`. The fixture uses an operator-authored synthetic result. PRs #65 and #66 retain their respective historical probe, readback and custody artifacts at their exact source commits.
