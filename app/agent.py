"""Refund agent. Reaches LLMs only through the gateway's HTTP API."""
import json, os
import httpx
from fastapi import APIRouter, FastAPI, HTTPException
from pydantic import BaseModel, Field
from .db import db, init, DEMO_KEY

GATEWAY = os.getenv("GATEWAY_URL", f"http://127.0.0.1:{os.getenv('PORT','8000')}")
ORDERS = {"ORD-101":{"amount":450,"issue":"damaged","days":1},
          "ORD-102":{"amount":5200,"issue":"damaged","days":2},
          "ORD-103":{"amount":300,"issue":"late","days":30}}

def eligible(o): return o["issue"]=="damaged" and o["days"]<=7 and o["amount"]<=2000

def run_tool(name, args):
    oid = str(args.get("order_id","")).upper(); o = ORDERS.get(oid)
    if not o: return {"message": "Order not found. Please check the order ID."}
    if name == "lookup_order": return {"order_id":oid, **o, "eligible":eligible(o)}
    if name == "issue_refund" and eligible(o):  # policy is enforced here, not by the model
        with db() as c: new = c.execute("INSERT OR IGNORE INTO refunds VALUES(?,?)", (oid, o["amount"])).rowcount
        return {"message": f"Refund of ₹{o['amount']} issued for {oid}." if new else f"{oid} was already refunded."}
    return {"message": f"{oid} needs a human agent. I have escalated it."}

TOOLS = [{"type":"function","function":{"name":n,"description":n.replace("_"," "),
          "parameters":{"type":"object","properties":{"order_id":{"type":"string"}},"required":["order_id"]}}}
         for n in ("lookup_order","issue_refund","escalate")]

router = APIRouter()
class Ask(BaseModel): message: str = Field(min_length=1, max_length=1000)

@router.post("/agent/refund")
async def refund(a: Ask):
    msgs, steps = [{"role":"user","content":a.message}], []
    async with httpx.AsyncClient(timeout=60) as cl:
        for _ in range(5):
            r = await cl.post(GATEWAY+"/v1/chat/completions", json={"model":"smart","messages":msgs,"tools":TOOLS},
                              headers={"Authorization":"Bearer "+DEMO_KEY, "x-prompt":"refund-agent"})
            if r.status_code != 200: raise HTTPException(r.status_code, r.json()["error"]["message"])
            m = r.json()["choices"][0]["message"]; msgs.append(m)
            if not m.get("tool_calls"): return {"reply": m["content"], "steps": steps, "provider": r.headers["x-tomato-provider"]}
            for t in m["tool_calls"]:
                out = run_tool(t["function"]["name"], json.loads(t["function"]["arguments"] or "{}"))
                steps.append(t["function"]["name"])
                msgs.append({"role":"tool","tool_call_id":t["id"],"content":json.dumps(out)})
    return {"reply":"I have escalated this to a human agent.", "steps":steps}

app = FastAPI(title="Refund agent", on_startup=[init]); app.include_router(router)
