"""Capture and verify the actual ASGI control plane with an independent worker."""
import os
import secrets
import socket
import subprocess
import sys
from tests.support import isolated_database
import time
import urllib.request
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

root=Path(__file__).resolve().parents[1]
with isolated_database() as dsn:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0)); port=sock.getsockname()[1]
    key=secrets.token_urlsafe(36)
    env={**os.environ,"HEALFLOW_ADMIN_KEY":key,"HEALFLOW_OPERATOR_KEY":secrets.token_urlsafe(36),"HEALFLOW_VIEWER_KEY":secrets.token_urlsafe(36),"HEALFLOW_ENABLE_DEMO":"1","HEALFLOW_DATABASE_URL":dsn}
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
        def request(path,payload=None):
            h={"Authorization":"Bearer "+key}
            if payload is not None:h.update({"Content-Type":"application/json","Idempotency-Key":secrets.token_hex(16)})
            req=urllib.request.Request(base+path,data=json.dumps(payload).encode() if payload is not None else None,headers=h)
            with urllib.request.urlopen(req,timeout=5) as res:return json.load(res)
        for scenario in ("healthy","transient","ambiguous","invalid","crash_after_write"):
            result=request("/v1/scenarios",{"scenario":scenario})
            for _ in range(40):
                job=request("/v1/jobs/"+result["id"])
                if job["state"]=="completed":break
                if job["state"]=="dead":raise RuntimeError(job["error"])
                time.sleep(.25)
            else:raise RuntimeError("Seed command not finished")
        with sync_playwright() as pw:
            opts={}
            if os.environ.get("CHROMIUM_PATH"):opts["executable_path"]=os.environ["CHROMIUM_PATH"]
            browser=pw.chromium.launch(**opts)
            page=browser.new_page(viewport={"width":1440,"height":1000},device_scale_factor=1,color_scheme="light")
            faults=[];page.on("pageerror",lambda e:faults.append(str(e)))
            page.goto(base)
            page.get_by_label("Access key").fill(key)
            page.get_by_role("button",name="Connect",exact=True).click()
            page.get_by_role("button",name="New run").click()
            page.get_by_role("button",name="Queue run").click()
            page.get_by_role("button",name="Approve repair").wait_for(timeout=15000)
            page.evaluate("document.fonts.ready")
            assert page.evaluate("document.fonts.check('16px Space')")
            page.screenshot(path=str(root/"docs/control-review.png"),full_page=True,animations="disabled")
            page.get_by_role("button",name="Table",exact=True).click()
            assert page.get_by_text("Proposed stock",exact=True).is_visible()
            page.get_by_role("button",name="JSON",exact=True).click()
            page.get_by_role("button",name="← Runs",exact=True).click()
            page.get_by_role("button",name="Schema drift",exact=True).wait_for()
            page.get_by_label("Filter by state").select_option("review")
            assert page.locator("#runs tr").count()==1
            page.get_by_label("Filter by state").select_option("")
            assert page.locator("#runs tr").count()==6
            page.get_by_label("Search runs").fill("transient")
            assert page.locator("#runs tr").count()==1
            page.get_by_label("Search runs").fill("")
            page.get_by_label("Search runs").blur()
            page.screenshot(path=str(root/"docs/control-runs.png"),full_page=True,animations="disabled")
            page.get_by_role("button",name="Switch to dark theme").click()
            assert page.locator("html").get_attribute("data-theme")=="dark"
            page.screenshot(path=str(root/"docs/control-dark.png"),full_page=True,animations="disabled")
            page.set_viewport_size({"width":390,"height":844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
            page.screenshot(path=str(root/"docs/control-mobile.png"),full_page=True,animations="disabled")
            page.locator("#view-trigger").click()
            page.locator("#view-menu").get_by_role("button",name="Inventory",exact=True).click()
            assert page.locator("#inventory-page").is_visible()
            page.locator("#view-trigger").click()
            page.locator("#view-menu").get_by_role("button",name="Runs",exact=True).click()
            assert page.locator("#runs-page").is_visible()
            page.locator("#view-trigger").click()
            page.keyboard.press("Escape")
            assert not page.locator("#view-menu").is_visible()
            page.get_by_role("button",name="Schema drift",exact=True).click()
            assert page.get_by_role("button",name="Approve repair").is_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
            page.screenshot(path=str(root/"docs/control-mobile-detail.png"),full_page=True,animations="disabled")
            page.set_viewport_size({"width":1440,"height":1000})
            page.get_by_role("button",name="Approve repair").click()
            page.get_by_role("button",name="Roll back").wait_for(timeout=15000)
            page.get_by_role("button",name="Roll back").click()
            page.locator("#selected-state").get_by_text("Rolled back").wait_for(timeout=15000)
            page.screenshot(path=str(root/"docs/control-rollback.png"),full_page=True,animations="disabled")
            page.locator("#view-trigger").click()
            page.locator("#view-menu").get_by_role("button",name="Command queue",exact=True).click()
            assert page.locator("#jobs tr").count()>=8
            page.locator("#view-trigger").click()
            page.locator("#view-menu").get_by_role("button",name="Inventory",exact=True).click()
            assert page.locator("#inventory tr").count()==3
            page.get_by_role("button",name="Disconnect").click()
            assert page.get_by_label("Access key").is_visible()
            assert not faults,faults
            browser.close()
        print("PASS: actual worker, login, routing, filter, search, charts, diff views, both themes, mobile, approval, rollback, queue, inventory, logout")
    finally:
        for proc in (worker,api):
            proc.terminate()
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
