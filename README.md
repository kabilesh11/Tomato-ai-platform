# Tomato AI Platform
An OpenAI-compatible LLM gateway with a control plane, async traces, evals and a refund agent.

## Run
    pip install -r requirements.txt
    ADMIN_TOKEN=secret uvicorn app.main:app --port 8000   # open http://localhost:8000
    pytest -q
Separate services: `cp .env.example .env && docker compose up --build`.
With compose, the admin page is on :8001 (its agent box and eval results need the agent and worker services).

## Architecture
    client / agent -> gateway (auth, guardrail, prompt, cache, budget, routing, fallback) -> providers
                         └-> memory queue -> SQLite queue -> worker -> trace store
    control plane -> teams, keys, budgets, routes, prompts, chaos, eval jobs

## Use it
    curl localhost:8000/v1/chat/completions -H "Authorization: Bearer tk-demo-local" \
      -d '{"model":"smart","messages":[{"role":"user","content":"hi"}]}'
Send header `x-prompt: refund-agent` to apply the live prompt version.

## Deploy (Render)
New > Blueprint > pick this repo, then set ADMIN_TOKEN.

## Known limits (honest)
- Without provider keys, a deterministic mock LLM answers; it is not a real model.
- Streaming is buffered: the full reply is fetched, then sent as chunks.
- SQLite suits one host; use Postgres and Redis to scale.
- Cost uses one flat token price. PII redaction and the injection check are regex based.
- Traces still in memory are lost if the gateway crashes.
- Admin UI covers overview, chaos and evals; other changes go through the /admin API (see /docs).
- Evals score by substring match and are billed to the demo team.
