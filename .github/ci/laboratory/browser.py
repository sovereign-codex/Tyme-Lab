"""Replay the Laboratory browser controls on an immutable local Git snapshot."""
from argparse import ArgumentParser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[3]
LEGACY_STORAGE = "TYME_LEDGER_V1"
MOCK_STORAGE = "TYME_LAB_MOCK_LEDGER_V1"
REQUIRED_MODULES = {
    "/main.js",
    "/tyme/arbitration/spawnArbitersFromPolicy.js",
    "/tyme/contracts.js",
    "/tyme/debugEngine.js",
    "/tyme/ledger.js",
    "/tyme/metaDebug.js",
    "/tyme/phase6Resolver.js",
    "/tyme/scoring.js",
    "/ui/renderConsole.js",
    "/ui/renderProbeDetail.js",
    "/ui/renderProbeList.js",
}
LEGACY_SENTINEL = json.dumps({
    "ledger_version": "TYME-LEDGER-1.2",
    "saved_at": "2000-01-01T00:00:00Z",
    "state": {"probes": [{
        "probe_id": "synthetic-legacy",
        "avot_id": "LEGACY-SENTINEL",
        "status": "RENDERED",
    }]},
})


def snapshot(page, storage_key):
    return page.evaluate("""storageKey => {
        const ledger = JSON.parse(localStorage.getItem(storageKey) || 'null');
        return {
            title: document.title,
            count: document.querySelector('#probe-count').textContent.trim(),
            selected: document.querySelector('#selected-probe-badge').textContent.trim(),
            probeTitles: [...document.querySelectorAll('.probe-title')].map(row => row.textContent.trim()),
            detail: document.querySelector('#probe-detail').innerText.trim(),
            console: document.querySelector('#tyme-console').innerText.trim(),
            ledgerVersion: ledger?.ledger_version ?? null,
            storedProbeCount: ledger?.state.probes.length ?? null,
            storedSelection: ledger?.state.selected_probe_id ?? null,
            storedResolutionCount: ledger?.state.resolutions.length ?? null,
            storedAuditCount: ledger?.state.audit_log.length ?? null,
            legacyStorage: localStorage.getItem('TYME_LEDGER_V1'),
        };
    }""", storage_key)


class QuietStaticHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass


def run_browser(directory, commit, tree):
    report = {
        "commit": commit, "tree": tree, "playwright": version("playwright"),
        "network": [], "browserErrors": [], "consoleErrors": [], "blockedRequests": [],
    }
    handler = partial(QuietStaticHandler, directory=directory)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        origin = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    executable_path=os.environ.get("TYME_CHROMIUM_EXECUTABLE"),
                    headless=True,
                    args=[
                        "--proxy-server=http://127.0.0.1:1",
                        "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                        "--disable-background-networking",
                    ],
                )
                report["chromium"] = browser.version
                context = browser.new_context(service_workers="block")
                page = context.new_page()

                def allow_static_loopback(route):
                    request = route.request
                    if request.method == "GET" and request.url.startswith(origin + "/"):
                        route.continue_()
                    else:
                        report["blockedRequests"].append({"method": request.method, "url": request.url})
                        route.abort()

                context.route("**/*", allow_static_loopback)
                page.on("response", lambda response: report["network"].append({
                    "path": urlsplit(response.url).path, "status": response.status,
                    "resourceType": response.request.resource_type,
                }))
                page.on("pageerror", lambda error: report["browserErrors"].append(str(error)))
                page.on("console", lambda message: report["consoleErrors"].append(message.text)
                        if message.type == "error" else None)

                page.goto(origin + "/", wait_until="load")
                page.evaluate("([key, value]) => localStorage.setItem(key, value)",
                              [LEGACY_STORAGE, LEGACY_SENTINEL])
                page.reload(wait_until="load")
                report["initial"] = snapshot(page, MOCK_STORAGE)
                page.get_by_role("button", name="Run Mock Probes").click()
                report["mock"] = snapshot(page, MOCK_STORAGE)

                first_probe = page.locator("[data-probe-id]").filter(has_text="AVOT-MOCK-A")
                first_probe.click()
                report["selected"] = snapshot(page, MOCK_STORAGE)
                page.reload(wait_until="load")
                report["reloaded"] = snapshot(page, MOCK_STORAGE)
                page.get_by_role("button", name="Clear Session").click()
                report["cleared"] = snapshot(page, MOCK_STORAGE)
                page.reload(wait_until="load")
                report["reloadedAfterClear"] = snapshot(page, MOCK_STORAGE)
                browser.close()
        finally:
            server.shutdown()
    return report


def verify_browser(report):
    assert not report["browserErrors"] and not report["consoleErrors"] and not report["blockedRequests"], report
    assert all(entry["status"] == 200 for entry in report["network"]), report["network"]
    loaded_modules = {entry["path"] for entry in report["network"]
                      if entry["resourceType"] == "script"}
    assert REQUIRED_MODULES <= loaded_modules, sorted(REQUIRED_MODULES - loaded_modules)
    report["loadedModules"] = sorted(loaded_modules)
    assert report["initial"]["count"] == "0"
    assert "orchestrator ready" in report["initial"]["console"]
    assert report["mock"]["count"] == "3" and report["mock"]["storedProbeCount"] == 3
    assert report["mock"]["probeTitles"] == ["AVOT-MOCK-C", "AVOT-MOCK-B", "AVOT-MOCK-A"]
    assert report["selected"]["selected"] == "AVOT-MOCK-A"
    assert report["reloaded"]["selected"] == "AVOT-MOCK-A"
    assert report["reloaded"]["detail"].startswith("AVOT-MOCK-A")
    assert report["reloaded"]["count"] == "3" and report["reloaded"]["storedProbeCount"] == 3
    assert report["reloaded"]["storedSelection"] == report["selected"]["storedSelection"]
    assert "Session cleared" in report["cleared"]["console"]
    for phase in ("cleared", "reloadedAfterClear"):
        assert report[phase]["count"] == "0" and report[phase]["storedProbeCount"] == 0
        assert report[phase]["selected"] == "None selected" and report[phase]["storedSelection"] is None
    for phase in ("initial", "mock", "selected", "reloaded", "cleared", "reloadedAfterClear"):
        assert report[phase]["legacyStorage"] == LEGACY_SENTINEL
        assert report[phase]["storedResolutionCount"] in (None, 0)
        assert report[phase]["storedAuditCount"] in (None, 0)
    report["verified"] = "browser controls and storage isolation passed"


def main():
    if not __debug__:
        raise SystemExit("Browser assurance requires Python assertions")
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("commit", help="Full commit SHA of this checkout")
    commit = parser.parse_args().commit
    head = subprocess.check_output(["git", "-C", REPO, "rev-parse", "HEAD"], text=True).strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or commit != head:
        parser.error(f"expected this checkout's full HEAD SHA ({head})")
    tree = subprocess.check_output(["git", "-C", REPO, "rev-parse", f"{commit}^{{tree}}"], text=True).strip()
    data = subprocess.check_output(["git", "-C", REPO, "archive", commit])
    with TemporaryDirectory(prefix="tyme-laboratory-browser-") as directory:
        with tarfile.open(fileobj=BytesIO(data)) as archive:
            archive.extractall(directory, filter="data")
        report = run_browser(directory, commit, tree)
    verify_browser(report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
