"""Local test server for the GovEase agent.

Serves the mobile web UI and proxies to AgentCore Runtime, so the browser never holds AWS credentials.

Run:  uv run --with boto3 --with fastapi --with uvicorn python webapp/server.py [--host 0.0.0.0]
"""
import argparse
import hmac
import json
import os
import secrets
import uuid
from functools import lru_cache
from pathlib import Path

import boto3
import uvicorn
from botocore.config import Config
from botocore.exceptions import ClientError
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

REGION = "us-west-2"
SPONSOR_ID = "CIT-03"  # demo sign-in: Omar Haddad
MAX_UPLOAD = 5 * 1024 * 1024
# Access code printed at startup. Needed because --host 0.0.0.0 exposes the proxy on the local network.
PIN = os.environ.get("DEMO_PIN") or secrets.token_urlsafe(6)

app = FastAPI()
# Long read timeout: one agent turn can chain several tool calls.
runtime = boto3.client("bedrock-agentcore", region_name=REGION, config=Config(read_timeout=300))
s3 = boto3.client("s3", region_name=REGION)


class Chat(BaseModel):
    prompt: str
    session_id: str = ""
    document_key: str | None = None
    language: str = "en"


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
def bucket() -> str:
    ssm = boto3.client("ssm", region_name=REGION)
    return ssm.get_parameter(Name="/app/workshop/govease/documents-bucket")["Parameter"]["Value"]


def check_pin(request: Request) -> None:
    if not hmac.compare_digest(request.headers.get("x-pin", ""), PIN):
        raise HTTPException(401, "Invalid access code")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.post("/api/chat")
def chat(body: Chat, request: Request) -> dict:
    check_pin(request)
    key = body.document_key
    # Only keys the app itself produces are allowed, so the model is never pointed at arbitrary objects.
    if key and not key.startswith(("samples/emirates-id-", "uploads/")):
        raise HTTPException(400, "Unsupported document key")
    # AgentCore requires a session id of at least 33 characters.
    session_id = body.session_id if len(body.session_id) >= 33 else str(uuid.uuid4())
    payload = {"prompt": body.prompt[:4000], "actor_id": SPONSOR_ID, "document_key": key,
               "language": "ar" if body.language == "ar" else "en"}
    try:
        resp = runtime.invoke_agent_runtime(
            agentRuntimeArn=runtime_arn(), runtimeSessionId=session_id,
            payload=json.dumps(payload).encode(), contentType="application/json", accept="application/json")
        raw = resp["response"].read().decode("utf-8")
    except ClientError as exc:  # return the error code only, never request content
        raise HTTPException(502, exc.response["Error"]["Code"])
    try:
        raw = json.loads(raw)  # the agent returns a JSON string
    except ValueError:
        pass
    return {"reply": raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False), "session_id": session_id}


@app.post("/api/upload")
async def upload(request: Request) -> dict:
    check_pin(request)
    data = await request.body()
    if not data or len(data) > MAX_UPLOAD:
        raise HTTPException(400, "File must be 1 byte to 5 MB")
    # Magic bytes, not the client's filename or content type, decide whether the file is allowed.
    kinds = {b"%PDF": "pdf", b"\x89PNG": "png", b"\xff\xd8\xff": "jpg"}
    ext = next((e for magic, e in kinds.items() if data.startswith(magic)), None)
    if not ext:
        raise HTTPException(400, "Only PDF, PNG, or JPG files are accepted")
    key = f"uploads/{uuid.uuid4()}.{ext}"
    s3.put_object(Bucket=bucket(), Key=key, Body=data, ServerSideEncryption="AES256")
    return {"document_key": key}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()
    print(f"\nOpen: http://{a.host if a.host != '0.0.0.0' else '<this-computer-LAN-IP>'}:{a.port}/?pin={PIN}\n")
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")
