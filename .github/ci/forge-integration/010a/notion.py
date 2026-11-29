"""Replay the synthetic test groups named in the two inherited Notion workflows."""
import argparse
import json
import re
import shlex
import subprocess
import sys

import yaml

from lineage import ROOT, require, verify

WORKFLOWS = (
    ("native", "tyme-notion-rest-provider-tests.yml", (109, 64, 30)),
    ("acquisition", "tyme-notion-acquisition-r1-tests.yml", (73, 64, 30)),
)
RUN_GROUP = """
from pathlib import Path
import runpy
import sys

sys.path.insert(0, str(Path.cwd()))
audit = runpy.run_path('.github/ci/laboratory/python_regression.py')
sys.addaudithook(audit['restrict_network'])
import pytest

raise SystemExit(pytest.main(['-q', '-ra', '-p', 'no:cacheprovider', *sys.argv[1:]]))
"""


def replay(head, label, workflow, expected):
    definition = yaml.load((ROOT / ".github/workflows" / workflow).read_text(), Loader=yaml.BaseLoader)
    job, = definition["jobs"].values()
    prefix = ["python", "-m", "pytest", "-q"]
    commands = [shlex.split(step.get("run", "")) for step in job["steps"]]
    suites = [command[len(prefix):] for command in commands if command[:len(prefix)] == prefix]
    require(len(suites) == len(expected) and all(suites), "notion_scope", "Inherited Notion groups differ")
    print(f"candidate={head} workflow={workflow}", flush=True)
    results = []
    for paths, count in zip(suites, expected):
        require(all(re.fullmatch(r"tests/test_[a-z0-9_]+\.py", path) for path in paths),
                "notion_scope", "Expected only inherited fixture tests")
        print(f"Offline cases: {shlex.join(paths)}", flush=True)
        result = subprocess.run([sys.executable, "-B", "-c", RUN_GROUP, *paths], cwd=ROOT,
                                capture_output=True, text=True, timeout=120, check=False)
        print(result.stdout, result.stderr, f"exit={result.returncode}", sep="\n", flush=True)
        observed = re.findall(r"(\d+) passed(?:, \d+ warnings?)? in ", result.stdout)
        require(result.returncode == 0 and observed == [str(count)], "notion_regressions", f"{label} fixture group failed")
        results.append({"modules":paths, "passed":count})
    return {"workflow":workflow, "groups":results, "total":sum(expected)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-head", required=True)
    args = parser.parse_args()
    verify(ROOT, args.expect_head)
    results = {label:replay(args.expect_head,label,workflow,counts) for label,workflow,counts in WORKFLOWS}
    print(json.dumps({"candidate":args.expect_head, "replays":results,
                      "overlapping_synthetic_subsets":True, "institutional_effect":"none"}, indent=2))


if __name__ == "__main__":
    main()
