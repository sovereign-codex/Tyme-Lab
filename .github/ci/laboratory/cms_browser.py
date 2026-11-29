"""Drive the Laboratory, console, and AVOT cards against the exact offline CMS router."""
from argparse import ArgumentParser
from contextlib import chdir, contextmanager
from hashlib import sha256
from importlib import import_module
from io import BytesIO
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.responses import FileResponse
from playwright.sync_api import expect, sync_playwright
from uvicorn import Config, Server

REPO = Path(__file__).resolve().parents[3]
STATIC = ("/scrolls/lab.html", "/scrolls/console.html", "/scrolls/avots.html", "/style.css")
CMS = "/cms/execute"


@contextmanager
def local_server(snapshot):
    sys.path.insert(0, str(snapshot))
    cms_api = import_module("backend.cms_api")
    assert Path(cms_api.__file__).resolve().is_relative_to(snapshot)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(cms_api.router)

    def file_handler(route):
        def serve():
            return FileResponse(snapshot / route.lstrip("/"))
        return serve

    for route in STATIC:
        app.add_api_route(route, file_handler(route), methods=["GET"])
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        server = Server(Config(app, lifespan="off", access_log=False, log_level="error"))
        worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = monotonic() + 10
            while not server.started and worker.is_alive() and monotonic() < deadline:
                sleep(0.05)
            assert server.started, "Local CMS harness did not start"
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            worker.join(timeout=10)
            sys.path.pop(0)


def click_and_read(page, action, selector):
    output = page.locator(selector)
    previous = output.text_content()
    with page.expect_response(lambda response: urlsplit(response.url).path == CMS and response.request.method == "POST") as message:
        action()
    response = message.value
    body = response.json()
    page.wait_for_function(
        "([selector, previous]) => document.querySelector(selector).textContent !== previous",
        arg=[selector, previous],
    )
    rendered = json.loads(output.inner_text())
    assert response.status == 200, (response.status, body)
    assert rendered == body, (rendered, body)
    return {"httpStatus": response.status, "request": response.request.post_data_json, "rendered": rendered}


def assert_blocked(result, command):
    assert result["request"] == {"text": command}, result
    data = result["rendered"]
    assert data["mode"] == "blocked", data
    assert data["result"]["reason"] == "CMS_EXECUTOR_UNAVAILABLE", data
    assert data["notes"]["authority_effect"] == "none", data
    assert data["notes"]["institutional_effect"] == "none", data
    assert data["notes"]["mutation"] == "not_performed", data


def examine_browser(origin):
    report = {"responses": [], "outboundOrUnexpectedRequests": [], "pageErrors": [], "checks": {}}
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

        def allow_cms_and_static(route):
            request = route.request
            path = urlsplit(request.url).path
            permitted = request.url.startswith(origin + "/") and (
                (request.method == "GET" and path in STATIC) or (request.method == "POST" and path == CMS)
            )
            if permitted:
                route.continue_()
            else:
                report["outboundOrUnexpectedRequests"].append([request.method, request.url])
                route.abort()

        context.route("**/*", allow_cms_and_static)
        page = context.new_page()
        page.on("pageerror", lambda error: report["pageErrors"].append(str(error)))
        page.on("response", lambda response: report["responses"].append({
            "method": response.request.method, "path": urlsplit(response.url).path, "status": response.status,
        }))

        checks = report["checks"]
        page.goto(origin + "/scrolls/lab.html", wait_until="load")
        checks["fullOrchestration"] = click_and_read(page, page.get_by_role("button", name="Run Full 24-Cycle Orchestration").click, "#orcOutput")
        assert_blocked(checks["fullOrchestration"], "tyme.orchestrate(24)")

        page.locator("#cycleSelect").select_option("C07")
        single = page.locator(".chamber-card").filter(has_text="Orchestration Engine").get_by_role("button", name="Run", exact=True)
        checks["singleCycle"] = click_and_read(page, single.click, "#orcOutput")
        assert_blocked(checks["singleCycle"], "tyme.orchestrate.single('C07')")

        guardian = page.get_by_role("button", name="Guardian", exact=True)
        checks["guardianBench"] = click_and_read(page, guardian.click, "#orcOutput")
        assert_blocked(checks["guardianBench"], "avot.guardian.check()")

        page.locator("#cmsInput").fill("refresh index")
        scratch = page.locator(".chamber-card").filter(has_text="CMS Scratchpad").get_by_role("button", name="Run", exact=True)
        checks["scratchpadCommand"] = click_and_read(page, scratch.click, "#cmsOutput")
        assert_blocked(checks["scratchpadCommand"], "refresh index")

        page.goto(origin + "/scrolls/console.html", wait_until="load")
        command_box = page.locator("#inputBox")
        command_box.fill("epoch.set('CONVERGENCE')")
        checks["consoleCommand"] = click_and_read(page, lambda: command_box.press("Enter"), "#output")
        assert_blocked(checks["consoleCommand"], "epoch.set('CONVERGENCE')")
        expect(page.locator("#presence-indicator")).to_contain_text("BLOCKED")
        command_box.fill("hello TYME")
        checks["consoleConversation"] = click_and_read(page, lambda: command_box.press("Enter"), "#output")
        assert checks["consoleConversation"]["rendered"]["mode"] == "unknown"
        expect(page.locator("#presence-indicator")).to_contain_text("UNKNOWN")

        page.goto(origin + "/scrolls/avots.html", wait_until="load")
        card = page.locator('.avot-card[data-avot="guardian"]')
        card.evaluate("""element => {
            window.reviewPulseObserved = false;
            new MutationObserver(changes => {
                if (changes.some(change => /(?:^| )pulse(?: |$)/.test(change.oldValue || '')) ||
                    element.classList.contains('pulse')) {
                    window.reviewPulseObserved = true;
                }
            }).observe(element, {attributes: true, attributeFilter: ['class'], attributeOldValue: true});
        }""")
        with page.expect_response(lambda response: urlsplit(response.url).path == CMS and response.request.method == "POST") as avot_response:
            card.get_by_role("button").click()
        avot = avot_response.value
        body = avot.json()
        assert avot.status == 200, (avot.status, body)
        assert_blocked({"request": avot.request.post_data_json, "rendered": body}, "avot.guardian.check()")
        status = page.locator("#avot-status")
        expect(status).to_have_text(f"Blocked. {body['error']}")
        assert page.evaluate("window.reviewPulseObserved") is False
        checks["avotCard"] = {"httpStatus": avot.status, "body": body, "statusText": status.inner_text(), "pulseObserved": False}

        page.route(origin + CMS, lambda route: route.abort())
        card.get_by_role("button").click()
        expect(status).to_have_text("CMS status unavailable. No execution confirmed.")
        assert page.evaluate("window.reviewPulseObserved") is False
        checks["avotCardUnavailable"] = {"statusText": status.inner_text(), "pulseObserved": False}
        assert not report["outboundOrUnexpectedRequests"], report
        assert not report["pageErrors"], report
        assert all(response["status"] == 200 for response in report["responses"]), report
        browser.close()
    return report


def file_fingerprints(root):
    return {str(path.relative_to(root)): sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file()}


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
    with TemporaryDirectory(prefix="tyme-laboratory-cms-") as folder:
        snapshot = Path(folder)
        with tarfile.open(fileobj=BytesIO(data)) as archive:
            archive.extractall(snapshot, filter="data")
        before = file_fingerprints(snapshot)
        with chdir(snapshot), local_server(snapshot) as origin:
            report = examine_browser(origin)
        assert file_fingerprints(snapshot) == before, "CMS replay changed isolated source files"
        report["snapshotFilesPreserved"] = len(before)
    print(json.dumps({"commit": commit, "tree": tree, **report}, indent=2))


if __name__ == "__main__":
    main()
