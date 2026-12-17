"""Authenticated ASGI control plane: run, ingest, inspect and approve queued workflows."""

import hashlib
import hmac
import os
import re
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .engine import Engine, SCENARIOS
from .queue import JobQueue, QueueConflict

STATIC = Path(__file__).with_name("static")
LIMIT = 140_000
KEY_PATTERN = re.compile(r"[A-Za-z0-9._:-]{8,100}")
ROLES = {"viewer": {"read"}, "operator": {"read","submit","resume"}, "admin": {"read","submit","resume","approve","reject","rollback"}}


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: str


class Feed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    records: list[dict[str,Any]] = Field(min_length=1,max_length=100)


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve","reject","resume","rollback"]


class BodyLimit:
    def __init__(self, app):
        self.app=app
    async def __call__(self, scope, receive, send):
        if scope["type"]!="http" or scope["method"] not in ("POST","PUT","PATCH"):
            return await self.app(scope,receive,send)
        chunks=[]
        size=0
        while True:
            msg=await receive()
            if msg["type"]=="http.disconnect":
                return
            body=msg.get("body",b"")
            size+=len(body)
            if size>LIMIT:
                return await JSONResponse({"detail":"Request exceeds 140 KB"},status_code=413)(scope,receive,send)
            chunks.append(body)
            if not msg.get("more_body",False):
                break
        data=b"".join(chunks)
        sent=False
        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent=True
            return {"type":"http.request","body":data,"more_body":False}
        return await self.app(scope,replay,send)


def create_app(db=None, keys=None, hosts=None, *, demo_enabled=None):
    if keys is None:
        keys={role:os.environ.get("HEALFLOW_"+role.upper()+"_KEY","") for role in ROLES}
    if set(keys)!=set(ROLES) or any(not isinstance(k,str) or len(k)<32 for k in keys.values()) or len(set(keys.values()))!=3:
        raise RuntimeError("Configure three distinct role keys of at least 32 characters")
    digests={role:hashlib.sha256(k.encode()).digest() for role,k in keys.items()}
    enabled=demo_enabled if demo_enabled is not None else os.environ.get("HEALFLOW_ENABLE_DEMO")=="1"
    engine=Engine(db or os.environ.get("HEALFLOW_DB","healflow.db"))
    queue=JobQueue(engine)
    app=FastAPI(title="Healflow control plane",version="2.0.0",docs_url=None,redoc_url=None)
    app.add_middleware(BodyLimit)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=hosts or os.environ.get("HEALFLOW_HOSTS","localhost,127.0.0.1").split(","))
    auth=HTTPBearer(auto_error=False)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response=await call_next(request)
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["X-Frame-Options"]="DENY"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["Content-Security-Policy"]="default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        return response

    def principal(credentials: Annotated[HTTPAuthorizationCredentials|None,Depends(auth)]):
        if credentials is None or len(credentials.credentials)>512:
            raise HTTPException(401,"Bearer key required",headers={"WWW-Authenticate":"Bearer"})
        digest=hashlib.sha256(credentials.credentials.encode()).digest()
        match=None
        for role, expected in digests.items():
            if hmac.compare_digest(digest,expected):
                match=role
        if not match:
            raise HTTPException(401,"Invalid bearer key",headers={"WWW-Authenticate":"Bearer"})
        if not queue.allow(match):
            raise HTTPException(429,"Rate limit exceeded",headers={"Retry-After":"60"})
        return match

    def require(role,scope):
        if scope not in ROLES[role]:
            raise HTTPException(403,"Insufficient permission")

    def idem_key(key: Annotated[str|None,Header(alias="Idempotency-Key")]=None):
        if key is None or not KEY_PATTERN.fullmatch(key):
            raise HTTPException(400,"Idempotency-Key must contain 8–100 safe characters")
        return key

    def enqueue(role,key,action,payload,run_id=None):
        try:
            job, created=queue.enqueue(role,key,action,payload,run_id)
        except QueueConflict as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError,RecursionError) as exc:
            raise HTTPException(400,"Payload must be finite JSON") from exc
        return JSONResponse(job,status_code=202 if created else 200)

    @app.get("/healthz")
    def health():
        return {"ok":True}

    @app.get("/readyz")
    def ready():
        try:
            with engine.tx() as c:
                c.execute("SELECT 1").fetchone()
        except Exception:
            raise HTTPException(503,"Database unavailable")
        return {"ready":True,"scope":"database"}

    @app.get("/metrics",response_class=PlainTextResponse)
    def metrics(role: Annotated[str,Depends(principal)]):
        require(role,"read")
        return "# TYPE healflow_jobs gauge\n"+"".join(f'healflow_jobs{{state="{s}"}} {n}\n' for s,n in queue.metrics().items())

    @app.get("/v1/state")
    def state(role: Annotated[str,Depends(principal)]):
        require(role,"read")
        return {**engine.snapshot(),"jobs":queue.recent(),"queue":queue.metrics(),"role":role,"demo_enabled":enabled}

    @app.get("/v1/jobs/{job_id}")
    def job(job_id:str,role:Annotated[str,Depends(principal)]):
        row=queue.get(job_id)
        if not row:
            raise HTTPException(404,"Unknown job")
        return row

    @app.post("/v1/feeds",status_code=202)
    def ingest(data:Feed,role:Annotated[str,Depends(principal)],key:Annotated[str,Depends(idem_key)]):
        require(role,"submit")
        return enqueue(role,key,"start",{"scenario":"ingested","records":data.records})

    @app.post("/v1/scenarios",status_code=202)
    def scenario(data:Scenario,role:Annotated[str,Depends(principal)],key:Annotated[str,Depends(idem_key)]):
        require(role,"submit")
        if not enabled:
            raise HTTPException(403,"Fault scenarios disabled")
        if data.scenario not in SCENARIOS:
            raise HTTPException(400,"Unknown scenario")
        return enqueue(role,key,"start",{"scenario":data.scenario})

    @app.post("/v1/runs/{run_id}/commands",status_code=202)
    def command(run_id:str,data:Command,role:Annotated[str,Depends(principal)],key:Annotated[str,Depends(idem_key)]):
        require(role,data.action)
        return enqueue(role,key,data.action,{},run_id)

    @app.get("/",include_in_schema=False)
    def dashboard():
        return FileResponse(STATIC/"control.html")

    @app.get("/control.js",include_in_schema=False)
    def js():
        return FileResponse(STATIC/"control.js",media_type="text/javascript")

    @app.get("/style.css",include_in_schema=False)
    def css():
        return FileResponse(STATIC/"style.css",media_type="text/css")

    @app.get("/control.css",include_in_schema=False)
    def control_css():
        return FileResponse(STATIC/"control.css",media_type="text/css")

    @app.get("/fonts/{name}",include_in_schema=False)
    def font(name:str):
        if name not in ("space-400Regular.woff","space-700Bold.woff"):
            raise HTTPException(404,"Unknown font")
        return FileResponse(STATIC/"fonts"/name,media_type="font/woff")

    return app
