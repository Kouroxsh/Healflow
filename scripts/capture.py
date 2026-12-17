"""Optional actual-browser evidence: pip install playwright; playwright install chromium."""
import os
import tempfile
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright
from healflow.engine import Engine
from healflow.server import make_server
from healflow.vendor import local_vendor

output = Path(__file__).resolve().parents[1] / "docs"
with tempfile.TemporaryDirectory() as tmp, local_vendor() as source:
    engine = Engine(Path(tmp)/"capture.db", source=source)
    server = make_server(engine, 0)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # Seed history with real executions before capturing a review.
        engine.start("transient")
        engine.start("ambiguous")
        engine.start("crash_after_write")
        with sync_playwright() as pw:
            options = {}
            if os.environ.get("CHROMIUM_PATH"):
                options["executable_path"] = os.environ["CHROMIUM_PATH"]
            browser = pw.chromium.launch(headless=True, **options)
            page = browser.new_page(viewport={"width": 1440, "height": 1050}, device_scale_factor=1)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{server.server_port}")
            page.get_by_role("button", name="Run workflow").click()
            page.get_by_role("button", name="Approve repair").wait_for()
            page.screenshot(path=str(output/"review-desktop.png"), full_page=True, animations="disabled")
            page.set_viewport_size({"width":390,"height":844})
            page.screenshot(path=str(output/"review-mobile.png"), full_page=True, animations="disabled")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
            page.set_viewport_size({"width":1440,"height":1050})
            page.get_by_role("button", name="Approve repair").click()
            page.get_by_role("button", name="Roll back").wait_for()
            page.screenshot(path=str(output/"completed-desktop.png"), full_page=True, animations="disabled")
            assert engine.snapshot()["runs"][0]["state"]=="completed"
            page.get_by_role("button", name="Roll back").click()
            page.locator("#selected-state").get_by_text("rolled back").wait_for()
            assert engine.snapshot()["runs"][0]["state"]=="rolled_back"
            assert not errors, errors
            browser.close()
        print("PASS: browser workflow, approval, rollback, responsive layout")
    finally:
        server.shutdown()
        server.server_close()
        t.join(timeout=3)
