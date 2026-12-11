"""Local test server for Fawri | فوري, the web app for the GovEase agent.

Serves the mobile web UI and proxies to AgentCore Runtime, so the browser never holds AWS credentials.
Users sign in with their first name from the citizens table and the shared demo password.

Run:  DEMO_PASSWORD=123456 uv run --with boto3 --with fastapi --with uvicorn python webapp/server.py [--host 0.0.0.0]
"""
import argparse
import hmac
import json
import os
import secrets
import sys
import time
import uuid
from functools import lru_cache
from pathlib import Path

import boto3
import uvicorn
from botocore.config import Config
from botocore.exceptions import ClientError
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

REGION = "us-west-2"
MAX_UPLOAD = 5 * 1024 * 1024
COOKIE = "govease_session"
SESSION_TTL = 8 * 3600
# The demo password comes from the environment, never from code.
PASSWORD = os.environ.get("DEMO_PASSWORD", "")

app = FastAPI()
# Long read timeout: one agent turn can chain several tool calls.
runtime = boto3.client("bedrock-agentcore", region_name=REGION, config=Config(read_timeout=300))
s3 = boto3.client("s3", region_name=REGION)
ssm = boto3.client("ssm", region_name=REGION)
ddb = boto3.resource("dynamodb", region_name=REGION)

# In-memory state is enough for a local demo; restarting the server signs everyone out.
SESSIONS: dict[str, dict] = {}
FAILED_LOGINS: dict[str, list[float]] = {}


class Login(BaseModel):
    username: str
    password: str


class Chat(BaseModel):
    prompt: str
    document_key: str | None = None
    language: str = "en"
    origin: str | None = None  # "lon,lat" from the browser's geolocation


@lru_cache
def runtime_arn() -> str:
    if os.environ.get("AGENT_RUNTIME_ARN"):
        return os.environ["AGENT_RUNTIME_ARN"]
    control = boto3.client("bedrock-agentcore-control", region_name=REGION)
    for r in control.list_agent_runtimes()["agentRuntimes"]:
        if r["agentRuntimeName"].endswith("GovEaseAgent"):
            return r["agentRuntimeArn"]
    raise RuntimeError("GovEaseAgent runtime not found")


@lru_cache
def param(name: str) -> str:
    return ssm.get_parameter(Name=f"/app/workshop/govease/{name}")["Parameter"]["Value"]


def find_user(username: str) -> dict | None:
    """Match the first name, case-insensitive, against the citizens table. Ambiguous names do not sign in."""
    wanted = username.strip().lower()
    items = ddb.Table(param("citizens-table")).scan().get("Items", [])
    matches = [i for i in items if i.get("name", "").split()[0].lower() == wanted]
    return matches[0] if len(matches) == 1 else None


def profile(user: dict, items: list[dict]) -> dict:
    """What the UI and the agent need to know about the signed-in person. No contact details or ID numbers."""
    dependents = [i for i in items if i.get("sponsor_id") == user["citizen_id"]]
    role = "sponsor" if dependents else "dependent" if user.get("sponsor_id") else "citizen"
    return {"citizen_id": user["citizen_id"], "name": user["name"], "first_name": user["name"].split()[0],
            "language": user.get("language", "en"), "role": role, "sponsor_id": user.get("sponsor_id"),
            "relation": user.get("relation"), "dependents": [d["name"].split()[0] for d in dependents],
            "dependent_ids": [d["citizen_id"] for d in dependents]}


def too_many_attempts(ip: str) -> bool:
    # Simple throttle: the shared demo password is weak, so limit guessing to 5 failures a minute per client.
    recent = [t for t in FAILED_LOGINS.get(ip, []) if time.time() - t < 60]
    FAILED_LOGINS[ip] = recent
    return len(recent) >= 5


def current(request: Request) -> dict:
    s = SESSIONS.get(request.cookies.get(COOKIE, ""))
    if not s or s["expires"] < time.time():
        raise HTTPException(401, "Please sign in")
    return s


@app.get("/")
def index() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/logo.jpg")
def logo() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "logo.jpg", media_type="image/jpeg")


@app.post("/api/login")
def login(body: Login, request: Request, response: Response) -> dict:
    ip = request.client.host if request.client else "unknown"
    if too_many_attempts(ip):
        raise HTTPException(429, "Too many attempts. Wait a minute.")
    user = find_user(body.username)
    if not user or not hmac.compare_digest(body.password.encode(), PASSWORD.encode()):
        FAILED_LOGINS.setdefault(ip, []).append(time.time())
        raise HTTPException(401, "Wrong username or password")
    items = ddb.Table(param("citizens-table")).scan().get("Items", [])
    token = secrets.token_urlsafe(32)
    # One AgentCore session per sign-in; AgentCore requires at least 33 characters.
    SESSIONS[token] = {"profile": profile(user, items), "runtime_session": str(uuid.uuid4()),
                       "uploads": set(), "expires": time.time() + SESSION_TTL}
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=SESSION_TTL)
    return SESSIONS[token]["profile"]


@app.get("/api/me")
def me(request: Request) -> dict:
    return current(request)["profile"]


@app.post("/api/logout")
def logout(request: Request, response: Response) -> dict:
    SESSIONS.pop(request.cookies.get(COOKIE, ""), None)
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.post("/api/chat")
def chat(body: Chat, request: Request) -> dict:
    s = current(request)
    key = body.document_key
    p = s["profile"]
    # Allow only files this session uploaded, or the synthetic sample cards of the user and their dependents.
    own_samples = {f"samples/emirates-id-{n.lower()}.pdf" for n in [p["first_name"], *p["dependents"]]}
    if key and key not in s["uploads"] and key not in own_samples:
        raise HTTPException(403, "This document is not yours")
    payload = {"prompt": body.prompt[:4000], "actor_id": p["citizen_id"], "document_key": key,
               "language": "ar" if body.language == "ar" else "en", "origin": _origin(body.origin),
               "user": {k: p[k] for k in ("citizen_id", "name", "role", "sponsor_id", "relation", "dependents", "dependent_ids")}}
    try:
        resp = runtime.invoke_agent_runtime(
            agentRuntimeArn=runtime_arn(), runtimeSessionId=s["runtime_session"], runtimeUserId=p["citizen_id"],
            payload=json.dumps(payload).encode(), contentType="application/json", accept="application/json")
        raw = resp["response"].read().decode("utf-8")
    except ClientError as exc:  # return the error code only, never request content
        raise HTTPException(502, exc.response["Error"]["Code"])
    try:
        raw = json.loads(raw)  # the agent returns JSON
    except ValueError:
        pass
    if isinstance(raw, dict) and "reply" in raw:
        return {"reply": raw["reply"], "evidence": raw.get("evidence", [])}
    return {"reply": raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False), "evidence": []}


def _origin(value: str | None) -> str | None:
    """Accept only two numbers inside a rough UAE bounding box, so free text never reaches the prompt this way."""
    try:
        lon, lat = (float(v) for v in (value or "").split(","))
    except ValueError:
        return None
    return f"{lon:.5f},{lat:.5f}" if 51 <= lon <= 57 and 22 <= lat <= 27 else None


@app.post("/api/upload")
async def upload(request: Request) -> dict:
    s = current(request)
    data = await request.body()
    if not data or len(data) > MAX_UPLOAD:
        raise HTTPException(400, "File must be 1 byte to 5 MB")
    # Magic bytes, not the client's filename or content type, decide whether the file is allowed.
    kinds = {b"%PDF": "pdf", b"\x89PNG": "png", b"\xff\xd8\xff": "jpg"}
    ext = next((e for magic, e in kinds.items() if data.startswith(magic)), None)
    if not ext:
        raise HTTPException(400, "Only PDF, PNG, or JPG files are accepted")
    key = f"uploads/{uuid.uuid4()}.{ext}"
    s3.put_object(Bucket=param("documents-bucket"), Key=key, Body=data, ServerSideEncryption="AES256")
    s["uploads"].add(key)
    return {"document_key": key}


if __name__ == "__main__":
    if not PASSWORD:
        sys.exit("Set the demo password first, for example:  DEMO_PASSWORD=123456 uv run ... webapp/server.py")
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()
    print(f"\nOpen: http://{a.host if a.host != '0.0.0.0' else '<this-computer-LAN-IP>'}:{a.port}/\n")
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")
