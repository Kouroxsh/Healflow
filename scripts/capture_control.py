"""Capture the actual ASGI API + independent worker using Chromium."""
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

root=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as tmp:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0)); port=sock.getsockname()[1]
    key=secrets.token_urlsafe(36)
    env={**os.environ,"HEALFLOW_ADMIN_KEY":key,"HEALFLOW_OPERATOR_KEY":secrets.token_urlsafe(36),"HEALFLOW_VIEWER_KEY":secrets.token_urlsafe(36),"HEALFLOW_ENABLE_DEMO":"1","HEALFLOW_DB":str(Path(tmp)/"control.db")}
    api=subprocess.Popen([sys.executable,"-m","uvicorn","healflow.api:create_app","--factory","--host","127.0.0.1","--port",str(port)],cwd=root,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    worker=subprocess.Popen([sys.executable,"-m","healflow.worker"],cwd=root,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        base=f"http://127.0.0.1:{port}"
        for _ in range(100):
            try:
                urllib.request.urlopen(base+"/readyz",timeout=.3).close()
                break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError("Service didn't start")
        with sync_playwright() as pw:
            opts={}
            if os.environ.get("CHROMIUM_PATH"):opts["executable_path"]=os.environ["CHROMIUM_PATH"]
            browser=pw.chromium.launch(**opts)
            page=browser.new_page(viewport={"width":1440,"height":1080},device_scale_factor=1)
            errors=[];page.on("pageerror",lambda e: errors.append(str(e)))
            page.goto(base)
            page.get_by_label("Role key").fill(key)
            page.get_by_role("button",name="Connect").click()
            page.get_by_role("button",name="Queue run").click()
            page.get_by_role("button",name="Approve repair").wait_for(timeout=15000)
            page.screenshot(path=str(root/"docs/control-review.png"),full_page=True,animations="disabled")
            page.set_viewport_size({"width":390,"height":844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
            page.screenshot(path=str(root/"docs/control-mobile.png"),full_page=True,animations="disabled")
            page.set_viewport_size({"width":1440,"height":1080})
            page.get_by_role("button",name="Approve repair").click()
            page.get_by_role("button",name="Roll back").wait_for(timeout=15000)
            page.get_by_role("button",name="Roll back").click()
            page.locator("#selected-state").get_by_text("rolled back").wait_for(timeout=15000)
            page.screenshot(path=str(root/"docs/control-rollback.png"),full_page=True,animations="disabled")
            assert not errors,errors
            browser.close()
        print("PASS: ASGI server, separate worker, role login, queue, review, rollback, mobile")
    finally:
        for proc in (worker,api):
            proc.terminate()
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
