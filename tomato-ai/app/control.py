import json, os, secrets, sqlite3
from pathlib import Path
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from .db import db, h, init

TOKEN = os.getenv("ADMIN_TOKEN") or secrets.token_urlsafe(16)
if not os.getenv("ADMIN_TOKEN"): print("ADMIN_TOKEN (temporary):", TOKEN)

def admin(x_admin_token: str = Header("")):
    if not secrets.compare_digest(x_admin_token.encode(), TOKEN.encode()):
        raise HTTPException(401, "Wrong admin token")

ui = APIRouter()
api = APIRouter(prefix="/admin", dependencies=[Depends(admin)])

@ui.get("/", response_class=HTMLResponse)
def home(): return (Path(__file__).parent/"static/admin.html").read_text()

class Team(BaseModel): name: str; budget: float = Field(gt=0)
class Route(BaseModel): alias: str; targets: list[str]
class Prompt(BaseModel): name: str; content: str
class Live(BaseModel): name: str; version: int
class Chaos(BaseModel): provider: str; down: bool
class Case(BaseModel): input: str; expect: str
class Eval(BaseModel): prompt: str; versions: list[int]; models: list[str]; cases: list[Case]

def q(sql, *a):
    with db() as c: return [dict(r) for r in c.execute(sql, a)]

@api.get("/overview")
def overview():
    return {"teams": q("SELECT name,budget,round(spent,5) spent FROM teams"),
            "routes": q("SELECT * FROM routes"), "prompts": q("SELECT * FROM prompts"),
            "down": [r["provider"] for r in q("SELECT * FROM down")],
            "traces": [json.loads(r["payload"]) for r in q("SELECT payload FROM traces ORDER BY id DESC LIMIT 30")],
            "evals": q("SELECT * FROM evals ORDER BY id DESC LIMIT 10")}

@api.post("/teams")
def team(t: Team):
    key = "tk-" + secrets.token_urlsafe(24)
    try:
        with db() as c: c.execute("INSERT INTO teams(name,key_hash,budget) VALUES(?,?,?)", (t.name, h(key), t.budget))
    except sqlite3.IntegrityError: raise HTTPException(409, "Team already exists")
    return {"name": t.name, "api_key": key, "note": "Shown once"}

@api.post("/routes")
def route(r: Route):
    q("INSERT OR REPLACE INTO routes VALUES(?,?)", r.alias, json.dumps(r.targets)); return {"ok": True}

@api.post("/prompts")
def prompt(p: Prompt):
    with db() as c:
        c.execute("INSERT INTO prompts SELECT ?,coalesce(max(version),0)+1,?,0 FROM prompts WHERE name=?", (p.name, p.content, p.name))
    return {"ok": True}

@api.post("/prompts/live")
def live(l: Live):
    if not q("SELECT 1 FROM prompts WHERE name=? AND version=?", l.name, l.version): raise HTTPException(404, "No such version")
    q("UPDATE prompts SET live=(version=?) WHERE name=?", l.version, l.name); return {"ok": True}

@api.post("/chaos")
def chaos(x: Chaos):
    q("INSERT OR IGNORE INTO down VALUES(?)" if x.down else "DELETE FROM down WHERE provider=?", x.provider); return {"ok": True}

@api.post("/evals")
def evals(e: Eval):
    with db() as c:
        i = c.execute("INSERT INTO evals(status,spec) VALUES('queued',?)", (e.model_dump_json(),)).lastrowid
    return {"id": i}

app = FastAPI(title="Tomato Control Plane", on_startup=[init])
app.include_router(ui); app.include_router(api)
