"""Hot path: providers, routing, fallback, guardrails, cache, budgets, tracing."""
import asyncio, json, os, re, time, uuid
import httpx
from .db import db, h

URLS = {"openai":"https://api.openai.com/v1","anthropic":"https://api.anthropic.com/v1",
        "gemini":"https://generativelanguage.googleapis.com/v1beta/openai",
        "groq":"https://api.groq.com/openai/v1","openrouter":"https://openrouter.ai/api/v1"}
PRICE = float(os.getenv("PRICE_PER_1K", "0.002"))  # flat estimate, USD per 1k tokens
MAX_OUT = 1024
breaker: dict = {}
traces: asyncio.Queue = asyncio.Queue(maxsize=10000)

class GatewayError(Exception):
    def __init__(self, status, msg): self.status, self.msg = status, msg

PII = [(re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[EMAIL]"),
       (re.compile(r"(?<!\d)(?:\d[ -]?){13,16}(?!\d)"), "[CARD]"),
       (re.compile(r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)"), "[AADHAAR]"),
       (re.compile(r"(?<!\d)(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\d)"), "[PHONE]")]
def redact(s):
    for rx, tag in PII: s = rx.sub(tag, s)
    return s

def tokens(x): return max(1, len(json.dumps(x)) // 4)

def mock(model, body):
    """Deterministic stand-in LLM, so the demo runs with no API keys."""
    msgs = body["messages"]
    user = " ".join(str(m.get("content")) for m in msgs if m["role"] == "user")
    last = msgs[-1]
    msg = {"role": "assistant", "content": f"[{model}] Received: {redact(user)[:200]}"}
    if body.get("tools"):
        def call(name, args):
            return {"role":"assistant","content":None,"tool_calls":[{"id":"call_"+uuid.uuid4().hex[:8],
                    "type":"function","function":{"name":name,"arguments":json.dumps(args)}}]}
        oid = re.search(r"ORD-\d+", user.upper())
        if last["role"] != "tool":
            msg = call("lookup_order", {"order_id": oid[0]}) if oid else {"role":"assistant","content":"Please share your order ID (like ORD-101)."}
        else:
            r = json.loads(last["content"])
            if "eligible" in r:
                msg = call("issue_refund" if r["eligible"] else "escalate", {"order_id": r["order_id"]})
            else:
                msg = {"role":"assistant","content":r.get("message","Done.")}
    return msg

def is_down(p):
    with db() as c: return bool(c.execute("SELECT 1 FROM down WHERE provider=?", (p,)).fetchone())

def targets(alias):
    with db() as c: row = c.execute("SELECT targets FROM routes WHERE alias=?", (alias,)).fetchone()
    if not row: raise GatewayError(404, f"Unknown model '{alias}'")
    out = []
    for t in json.loads(row["targets"]):
        p, _, m = t.partition(":")
        if p.startswith("mock"): out.append((p, m or "mock-large"))
        else:
            m = m or os.getenv(p.upper()+"_MODEL")
            if p in URLS and m and os.getenv(p.upper()+"_API_KEY"): out.append((p, m))
    return out

async def call_provider(p, m, body):
    if is_down(p): raise RuntimeError("provider down")
    if p.startswith("mock"):
        msg = mock(m, body)
        usage = {"prompt_tokens": tokens(body["messages"]), "completion_tokens": tokens(msg)}
        usage["total_tokens"] = sum(usage.values())
        return {"id":"chatcmpl-"+uuid.uuid4().hex,"object":"chat.completion","created":int(time.time()),"model":m,
                "choices":[{"index":0,"message":msg,"finish_reason":"tool_calls" if msg.get("tool_calls") else "stop"}],"usage":usage}
    async with httpx.AsyncClient(timeout=20) as cl:
        r = await cl.post(URLS[p]+"/chat/completions", json={**body,"model":m,"stream":False},
                          headers={"Authorization":"Bearer "+os.environ[p.upper()+"_API_KEY"]})
        if r.status_code in (400, 422): raise GatewayError(400, "Provider rejected the request")
        r.raise_for_status()
        return r.json()

async def route(body):
    tried = []
    for p, m in targets(body["model"]):
        fails, until = breaker.get(p, (0, 0))
        if time.time() < until: tried.append(p+":open"); continue
        try:
            res = await call_provider(p, m, body)
            breaker.pop(p, None)
            return res, p, tried
        except GatewayError: raise
        except Exception as e:
            breaker[p] = (fails+1, time.time()+30 if fails+1 >= 3 else 0)
            tried.append(f"{p}:{type(e).__name__}")
    raise GatewayError(503, "All providers failed: "+", ".join(tried))

def emit(**t):
    try: traces.put_nowait({"ts": time.time(), **t})
    except asyncio.QueueFull: pass  # drop a trace rather than slow a request

def save_queue(item):
    with db() as c: c.execute("INSERT INTO queue(payload) VALUES(?)", (json.dumps(item),))

async def flush():
    while True:
        item = await traces.get()
        try: await asyncio.to_thread(save_queue, item)
        except Exception as e: print("trace write failed", e)

async def complete(team, body, prompt=None, version=None):
    start = time.time()
    body = {k: v for k, v in body.items() if k != "stream_options"}
    msgs = body.get("messages")
    if not isinstance(msgs, list) or not msgs or not all(isinstance(m, dict) and "role" in m for m in msgs):
        raise GatewayError(400, "messages must be a non-empty list of {role, content}")
    if any(re.search(r"ignore (all )?(previous|prior) instructions", str(m.get("content")), re.I) for m in msgs if m["role"]=="user"):
        raise GatewayError(400, "Blocked by guardrail: prompt injection")
    if prompt:
        with db() as c:
            row = c.execute("SELECT version,content FROM prompts WHERE name=? AND "+("version=?" if version else "live=?"),
                            (prompt, version or 1)).fetchone()
        if not row: raise GatewayError(404, "Prompt not found")
        version, body["messages"] = row["version"], [{"role":"system","content":row["content"]}, *msgs]
    body["max_tokens"] = min(int(body.get("max_tokens") or MAX_OUT), MAX_OUT)
    key = h(json.dumps([team["id"], {k:v for k,v in body.items() if k!="stream"}], sort_keys=True))
    cacheable = body.get("temperature") == 0
    hit = None
    if cacheable:
        with db() as c: hit = c.execute("SELECT v FROM cache WHERE k=? AND expires>?", (key, time.time())).fetchone()
    if hit:
        res, provider, tried, cost = json.loads(hit["v"]), "cache", [], 0
    else:
        reserve = (tokens(body["messages"]) + body["max_tokens"]) / 1000 * PRICE
        with db() as c:
            ok = c.execute("UPDATE teams SET spent=spent+? WHERE id=? AND spent+?<=budget", (reserve, team["id"], reserve)).rowcount
        if not ok: raise GatewayError(429, "Team budget exceeded")
        cost = 0
        try:
            res, provider, tried = await route(body)
            cost = res.get("usage", {}).get("total_tokens", 0) / 1000 * PRICE
        finally:
            with db() as c: c.execute("UPDATE teams SET spent=spent-?+? WHERE id=?", (reserve, cost, team["id"]))
        if cacheable:
            with db() as c: c.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, json.dumps(res), time.time()+300))
    emit(team=team["name"], alias=body["model"], provider=provider, fallbacks=tried, cost=round(cost, 6),
         ms=round((time.time()-start)*1000), prompt=f"{prompt}@v{version}" if prompt else None,
         input=redact(json.dumps(body["messages"], ensure_ascii=False))[:2000],
         output=redact(json.dumps(res["choices"][0]["message"], ensure_ascii=False))[:2000])
    return res, provider

def sse(res):
    """Stream a finished completion as OpenAI chunks (buffered, so fallback stays safe)."""
    ch = res["choices"][0]; msg = ch["message"]
    base = {"id":res.get("id","x"),"object":"chat.completion.chunk","created":res.get("created",0),"model":res.get("model","")}
    def chunk(delta, fin=None): return "data: "+json.dumps({**base,"choices":[{"index":0,"delta":delta,"finish_reason":fin}]})+"\n\n"
    yield chunk({"role":"assistant"})
    text = msg.get("content") or ""
    for i in range(0, len(text), 20): yield chunk({"content": text[i:i+20]})
    if msg.get("tool_calls"): yield chunk({"tool_calls":[{"index":i, **t} for i,t in enumerate(msg["tool_calls"])]})
    yield chunk({}, ch.get("finish_reason","stop"))
    yield "data: [DONE]\n\n"
