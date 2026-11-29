# Forge compatibility profile 006

This opt-in profile reviews PR #64's frozen synthetic Forge fixture against the merged monitor checker. It uses the exact historical PR #64 and Forge checkouts to reproduce the original source lock and report. It then runs the candidate monitor suites and the original Forge fixture from the integrated checkout.

## Offline review

Use clean, separately located Git checkouts of historical Lab `996fa78ac471547ddeea8074819628bff2ce8ddf`, Forge `5c58918435d469193121fbd6ef02ccb8a876a9ee`, and the locally reviewed adoption commit. Python 3.12, PyYAML and jsonschema are required. From the adoption checkout root, supply the exact adoption commit held by the reviewer.

```sh
python -B compatibility/forge_return/profiles/006/verify.py \
  --profile compatibility/forge_return/profiles/006/profile.json \
  --expect-head "$reviewed_adoption_commit" \
  --historical-lab-root /path/to/historical-pr64 \
  --forge-root /path/to/pinned-forge
```

`profile.json` pins the integrated baseline, its historical sources, the merged monitor checker and the source files the candidate loads. The final adoption commit also contains this profile. Holding the adoption commit separately binds the profile and runner without a self-reference inside the commit.

The historical source lock rejects the new checker. Its original checkout still passes 40 tests and reproduces the frozen report. The 14 candidate consistency checks run separately for local CLI coverage. The 28 original, 13 hardening and 12 Forge checks use the historical offline audit guard. The candidate must also reproduce the synthetic report byte for byte.

The report classifies `synthetic_readback_only` with `avot_executed: false` and `authority_effect: none`. The fixture uses an operator-authored synthetic result. The tracked scope is PR #64 and its versioned profile. PRs #65 and #66 retain their historical probes, readback and custody evidence at their exact source commits.
