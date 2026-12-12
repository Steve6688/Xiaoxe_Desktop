"""Run with Python Playwright, Chrome and project dependencies in .venv."""
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from urllib.request import urlopen

from playwright.sync_api import sync_playwright


@contextmanager
def local_server():
    root = Path(__file__).resolve().parents[1]
    python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/"
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, DATABASE_URL="", WORKBENCH_DB_PATH=str(Path(tmp) / "test.db"))
        process = subprocess.Popen([str(python), "-m", "uvicorn", "app.main:app", "--port", str(port),
                                    "--log-level", "warning"], cwd=root, env=env)
        try:
            for _ in range(60):
                if process.poll() is not None:
                    raise RuntimeError("Test server exited")
                try:
                    with urlopen(url + "api/health", timeout=1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise TimeoutError("Test server unavailable")
            yield url
        finally:
            process.terminate()
            process.wait(timeout=5)


with local_server() as url, sync_playwright() as pw:
    browser = pw.chromium.launch(channel="chrome")
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    errors = []
    ctx.on("page", lambda page: page.on("pageerror", lambda err: errors.append(str(err))))
    page = ctx.new_page()
    page.goto(url)
    page.wait_for_function("lastSuccess > 0", timeout=5000)
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.wait_for_function("!!navigator.serviceWorker.controller")
    page.evaluate("openTodoModal()")
    page.locator("#f-title").fill("mobile test")
    page.locator("#modal-submit-btn").click()
    page.wait_for_function("DATA.todos.some(t => t.title === 'mobile test')")
    page.close()
    ctx.set_offline(True)
    page = ctx.new_page()
    response = page.goto(url)
    assert response.from_service_worker
    assert page.evaluate("DATA.todos[0].title") == "mobile test"
    assert page.locator("#content").inner_text().strip()
    assert "离线" in page.locator("#sync-status").inner_text()
    print("offline reopen OK")
    page.evaluate("openTodoModal()")
    page.locator("#modal-submit-btn").click()
    assert "离线" in page.locator("#toast").inner_text()
    assert page.locator("#modal-backdrop").is_visible()
    page.evaluate("closeModal()")
    ctx.set_offline(False)
    page.wait_for_function("lastSuccess > 0", timeout=5000)
    page.evaluate("window.first = document.querySelector('#content').firstElementChild")
    with page.expect_response("**/api/dashboard") as event:
        page.evaluate("loadDashboard(true)")
    assert event.value.status == 304, event.value.status
    assert page.evaluate("first.isConnected")
    print("reconnect and 304 OK")
    def fail(route):
        route.fulfill(status=503, body="cold start")
    page.route("**/api/dashboard", fail, times=1)
    page.evaluate("loadDashboard()")
    assert "重试" in page.locator("#sync-status").inner_text()
    page.wait_for_function("failures === 0 && !activeSync", timeout=6500)
    print("503 recovery OK")
    page.route("**/api/reports/**", fail, times=1)
    page.evaluate("switchView('reports')")
    page.locator("#report-loading button").click(timeout=3000)
    page.wait_for_function("!!REPORT_CACHE.deals", timeout=4000)
    page.evaluate("changeReportView('year'); changeReportView('month'); switchReportTab('payments')")
    page.wait_for_function("!!REPORT_CACHE.payments", timeout=4000)
    print("report retry and switching OK")
    page.evaluate("switchView('dashboard')")
    page.clock.install()
    page.route("**/api/dashboard", lambda route: None, times=1)
    with page.expect_request("**/api/dashboard"):
        page.evaluate("void loadDashboard()")
    page.clock.fast_forward(19000)
    page.wait_for_function("failures === 1", timeout=4000)
    page.clock.fast_forward(3500)
    page.wait_for_function("!failures && !activeSync", timeout=4000)
    print("timeout recovery OK")
    assert not errors, errors
    browser.close()
