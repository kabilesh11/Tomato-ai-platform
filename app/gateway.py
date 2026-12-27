import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse, StreamingResponse
from . import core
from .db import db, h, init

@asynccontextmanager
async def lifespan(app):
    init(); task = asyncio.create_task(core.flush())
    yield
    task.cancel()

app = FastAPI(title="Tomato AI Gateway", lifespan=lifespan)

@app.exception_handler(core.GatewayError)
async def on_error(_, e):
    return JSONResponse({"error":{"message":e.msg,"type":"gateway_error"}}, e.status)

@app.get("/health")
def health(): return {"ok": True}

@app.post("/v1/chat/completions")
async def chat(req: Request, authorization: str = Header(""), x_prompt: str | None = Header(None)):
    with db() as c:
        team = c.execute("SELECT * FROM teams WHERE key_hash=?", (h(authorization.removeprefix("Bearer ")),)).fetchone()
    if not team: raise core.GatewayError(401, "Invalid API key")
    try:
        body = await req.json(); stream = bool(body.get("stream")); body["model"]
    except Exception: raise core.GatewayError(400, "Body must be JSON with model and messages")
    res, provider = await core.complete(dict(team), body, x_prompt)
    headers = {"x-tomato-provider": provider}
    if stream: return StreamingResponse(core.sse(res), media_type="text/event-stream", headers=headers)
    return JSONResponse(res, headers=headers)
