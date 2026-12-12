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
def local_server(workdir=None, port=0):
    root = Path(__file__).resolve().parents[1]
    python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not port:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/"
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, DATABASE_URL="", WORKBENCH_DB_PATH=str(Path(tmp) / "test.db"))
        process = subprocess.Popen([str(python), "-m", "uvicorn", "app.main:app", "--port", str(port),
                                    "--log-level", "warning"], cwd=workdir or root, env=env)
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


def test_upgrade(browser):
    """Swap server builds on the same origin without recreating the browser profile."""
    import shutil
    from urllib.parse import urlparse

    with tempfile.TemporaryDirectory() as tmp:
        app = Path(tmp) / "app"
        shutil.copytree(Path(__file__).resolve().parents[1] / "app", app,
                        ignore=shutil.ignore_patterns("__pycache__"))
        html = app / "static" / "index.html"
        html.write_bytes(html.read_bytes() + b"<!-- previous shell -->")
        page = browser.new_page()
        page.set_default_timeout(12000)
        with local_server(tmp) as url:
            page.goto(url)
            page.wait_for_function("navigator.serviceWorker.controller && lastSuccess")
            old = page.evaluate("PAGE_SHELL")
            page.evaluate("switchView('customers'); openCustomerModal('B')")
            page.locator("#f-name").fill("unsaved")
            # Second profile simulates a suspended app with a stuck dashboard read.
            background = browser.new_page(viewport={"width":390,"height":844}, is_mobile=True, has_touch=True)
            background.set_default_timeout(12000)
            background.goto(url)
            background.wait_for_function("navigator.serviceWorker.controller && lastSuccess")
            background.evaluate("switchView('todos')")
            background.route("**/api/dashboard", lambda route: None, times=1)
            with background.expect_request("**/api/dashboard"):
                background.evaluate("void loadDashboard()")
            background.evaluate("window.dispatchEvent(new Event('pagehide'))")
        with local_server(port=urlparse(url).port):
            background.evaluate("window.dispatchEvent(new Event('focus'))")
            background.wait_for_function("old => PAGE_SHELL !== old && lastSuccess > 0", arg=old)
            assert background.evaluate("CURRENT_VIEW") == "todos"
            assert background.url == url
            with background.expect_response("**/api/health"):
                background.evaluate("window.dispatchEvent(new Event('blur')); window.dispatchEvent(new Event('focus'))")
            assert background.evaluate("!navigating")
            background.close()
            print("foreground upgrade with stalled dashboard and immediate recheck OK")
            # No manual refresh. The dashboard is paused while the form is open.
            page.evaluate("window.dispatchEvent(new Event('pagehide')); window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
            page.wait_for_function("!upgradeBar.hidden")
            assert page.locator("#f-name").input_value() == "unsaved"
            assert page.evaluate("PAGE_SHELL") == old
            page.once("dialog", lambda dialog: dialog.accept())
            page.keyboard.press("Escape")
            page.wait_for_function("old => PAGE_SHELL !== old && lastSuccess > 0", arg=old)
            assert page.evaluate("CURRENT_VIEW") == "customers"
            page.evaluate("switchView('settings')")
            page.locator("#check-update").click()
            page.wait_for_function("document.querySelector('#toast').textContent.includes('已是最新')")
            page.context.set_offline(True)
            page.reload()
            assert page.evaluate("PAGE_SHELL") != old
            assert page.evaluate("!!DATA")
            page.close()
    print("in-place upgrade, draft protection, restored view and offline restart OK")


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
    assert page.locator(".mobile-tab").all_text_contents() == ["总览","待办","客户","审批"]
    assert abs(page.locator(".mobile-tab").first.bounding_box()["width"] -
               page.locator("#mobile-nav-pill").bounding_box()["width"]) < 1
    page.locator("#mobile-settings").tap()
    assert page.locator("#check-update").is_visible()
    page.locator(".mobile-tab[data-view=dashboard]").tap()
    page.locator(".panel-link").tap()
    assert page.evaluate("CURRENT_VIEW === 'after_sales'")
    page.locator(".mobile-tab[data-view=dashboard]").tap()
    assert page.locator("#quick-todo").inner_text() == "＋ 待办"
    button = page.locator("#quick-todo").bounding_box()
    assert button["height"] >= 48
    assert button["x"] > 195 and button["y"] + button["height"] < page.locator("#mobile-nav").bounding_box()["y"]
    assert not page.locator("[data-view=notes]").count()
    page.locator("#quick-todo").tap()
    assert page.evaluate("document.activeElement.id === 'f-title'")
    page.locator("#f-title").fill("mobile test")
    page.locator(".quick-dates button").last.tap()
    tomorrow = page.locator("#f-due").input_value()
    page.locator("#f-title").press("Enter")
    page.wait_for_function("DATA.todos.some(t => t.title === 'mobile test')")
    assert page.evaluate("DATA.todos.length === 1 && DATA.summary.urgent_pending === 1")
    assert page.evaluate("DATA.todos[0].due_date") == tomorrow
    assert ctx.request.get(url+"api/widget").json()["counts"]["urgent"] == 1
    page.close()
    ctx.set_offline(True)
    page = ctx.new_page()
    response = page.goto(url)
    assert response.from_service_worker
    assert page.evaluate("DATA.todos[0].title") == "mobile test"
    assert page.locator("#content").inner_text().strip()
    assert "离线" in page.locator("#sync-status").inner_text()
    print("offline reopen OK")
    page.locator("#quick-todo").tap()
    page.locator("#f-title").fill("offline draft")
    page.locator("#modal-submit-btn").click()
    assert page.locator("#f-title").input_value() == "offline draft"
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
    page.locator(".mobile-tab[data-view=todos]").click()
    page.locator(".todo-tools button").first.click()
    page.locator("#f-title").fill("edited mobile task")
    page.locator("#f-due").fill("2025-01-02")
    page.locator("#f-note").fill("test note")
    page.locator("#modal-submit-btn").click()
    page.wait_for_function("DATA.todos[0].title === 'edited mobile task'")
    assert page.locator(".overdue").is_visible()
    changes = []
    page.on("request", lambda req: changes.append(req.url) if req.method == "PATCH" else None)
    for view in ("dashboard", "todos"):
        page.locator(f".mobile-tab[data-view={view}]").tap()
        box = page.locator(".todo-check")
        assert box.bounding_box()["width"] >= 26
        for part in (".card-title", ".card-meta", ".card-desc"):
            page.locator(".todo-body " + part).first.tap()
            assert not box.is_checked()
        page.locator(".todo-body").first.tap(position={"x":30, "y":12})
        assert not box.is_checked() and not changes
    box.tap()
    page.wait_for_function("DATA.todos[0].is_done === 1 && !activeSync")
    page.locator(".todo-group-head").filter(has_text="已完成").tap()
    assert box.is_checked() and len(changes) == 1
    page.locator(".todo-body .card-title").first.tap()
    assert box.is_checked() and len(changes) == 1
    box.tap()
    page.wait_for_function("DATA.todos[0].is_done === 0 && !activeSync")
    assert not box.is_checked() and len(changes) == 2
    print("checkbox-only completion and undo OK")
    page.locator(".mobile-tab[data-view=approvals]").click()
    page.locator('[aria-label="搜索工作台"]').click()
    page.locator("#lookup").fill("edited mobile")
    page.locator("#matches button").click()
    assert page.locator(".found").is_visible()
    page.locator(".mobile-tab[data-view=dashboard]").click()
    page.locator(".amounts button").last.click()
    page.wait_for_function("CURRENT_VIEW === 'reports' && REPORT_TAB === 'payments'")
    page.locator("#primary-add-btn").click()
    page.locator("[data-key=customers]").click()
    assert page.locator("#f-name").is_visible()
    assert page.locator("#modal-body .form-group").count() == 9
    assert page.locator(".modal").bounding_box()["height"] < 600
    apartment = "望江国际公寓" * 8
    description = "完整项目资料，分期交付。\n" * 9 + "最后一行"
    page.locator("#f-name").fill("周经理")
    page.locator("#f-apt").fill(apartment)
    page.locator("#f-intro").fill(description)
    page.locator("#f-amount").fill("965432.18")
    for width in (320, 390, 1280):
        page.set_viewport_size({"width":width, "height":680})
        page.wait_for_timeout(100)
        assert page.evaluate("modalBody.scrollWidth <= modalBody.clientWidth")
        assert page.evaluate("Array.from(modalBody.querySelectorAll('textarea')).every(el=>el.scrollHeight<=el.clientHeight+1)")
        assert page.locator("#modal-submit-btn").bounding_box()["y"] < 640
    page.locator("#modal-submit-btn").click()
    page.wait_for_function("DATA.customers_a.length === 1 && !activeSync")
    page.evaluate("switchView('customers')")
    assert apartment in page.locator("#content").inner_text()
    assert page.locator(".card-desc").first.text_content() == description
    assert "965,432.18" in page.locator(".amount-pill").first.inner_text()
    page.evaluate("editCustomer(DATA.customers_a[0].id)")
    assert page.locator("#f-intro").input_value() == description
    page.keyboard.press("Escape")
    print("compact forms, long text wrapping and round trip OK")
    page.emulate_media(reduced_motion="reduce", color_scheme="dark")
    page.evaluate("toggleTheme()")
    for width in (360, 1280):
        page.set_viewport_size({"width":width, "height":800})
        for view in ("todos", "customers", "approvals", "payments", "after_sales",
                     "reports", "settings", "dashboard"):
            page.evaluate("key => switchView(key)", view)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (width, view)
    assert page.evaluate("getComputedStyle(document.querySelector('#content')).animationName === 'none'")
    print("editing, navigation, quick add, search and responsive layouts OK")
    page.keyboard.press("n")
    assert page.locator("#f-title").is_visible()
    page.keyboard.press("Escape")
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
    test_upgrade(browser)
    browser.close()
