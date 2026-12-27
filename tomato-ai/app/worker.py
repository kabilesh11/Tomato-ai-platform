"""Background jobs: move queued traces to the store and run evals."""
import asyncio, json
from . import core
from .db import db, init

def drain():
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        rows = c.execute("SELECT * FROM queue ORDER BY id LIMIT 100").fetchall()
        for r in rows:
            c.execute("INSERT INTO traces(payload) VALUES(?)", (r["payload"],))
            c.execute("DELETE FROM queue WHERE id=?", (r["id"],))

async def run_eval():
    with db() as c:
        job = c.execute("UPDATE evals SET status='running' WHERE id=(SELECT id FROM evals WHERE status='queued' LIMIT 1) RETURNING *").fetchone()
    if not job: return
    spec, out = json.loads(job["spec"]), []
    try:
        with db() as c: team = dict(c.execute("SELECT * FROM teams WHERE name='demo'").fetchone())
        for v in spec["versions"]:
            for m in spec["models"]:
                passed = 0
                for case in spec["cases"]:
                    res, _ = await core.complete(team, {"model":m,"messages":[{"role":"user","content":case["input"]}]}, spec["prompt"], v)
                    passed += case["expect"].lower() in (res["choices"][0]["message"].get("content") or "").lower()
                out.append({"version":v,"model":m,"passed":passed,"total":len(spec["cases"])})
        status = "done"
    except Exception as e:
        status, out = "failed", {"error": getattr(e, "msg", str(e))}
    with db() as c: c.execute("UPDATE evals SET status=?,result=? WHERE id=?", (status, json.dumps(out), job["id"]))

async def loop(flush=False):
    init()
    if flush: asyncio.create_task(core.flush())
    while True:
        try: drain(); await run_eval()
        except Exception as e: print("worker error", e)
        await asyncio.sleep(1)

if __name__ == "__main__": asyncio.run(loop(flush=True))
