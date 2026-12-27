# Twiggy Genie

Twiggy Genie is a conversational food ordering prototype backed by a shared Commerce API and authenticated MCP tools. It turns structured food constraints into a safe search, cart, and order-preview flow.

## Local setup

1. Create a virtual environment and install `backend/requirements.txt`.
2. Copy `.env.example` to `.env`, set a local or Neon `DATABASE_URL`, and set `GROQ_API_KEY`. Keep `.env` private.
3. Set `GROQ_MODEL=openai/gpt-oss-120b` (or another model available to the account).
   Set `WEB_ORIGINS` to the comma-separated frontend origins when deployed, and set `MCP_ALLOWED_HOSTS` to the backend host.
4. Seed the dataset with `python -m backend.seed`.
5. Start the API with `python -m uvicorn backend.app:app --reload`.
6. Start the web app from `web/` with `npm install` and `npm run dev`.

The database seed is idempotent for the restaurant and dish IDs. For isolated local verification, set `DATABASE_URL=sqlite:///./twiggy.db`. The eval token route creates a fresh user and token each time. Example:

```json
POST /api/eval/token
{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}
```

The returned token is used as `Authorization: Bearer <token>` for API routes and MCP at `/mcp`. Set `MCP_ALLOWED_HOSTS` to the public hostname (comma separated, including port patterns if needed) when deploying. Profile-only eval users have no delivery address; set one through `PUT /api/profile/address` before testing delivery or order flows.

## Test access

On a running web app, use **Signup** to create a disposable test account. There is no shared demo password in this repository. For API and MCP checks, `POST /api/eval/token` creates a profile-only user and returns a bearer token; provide a delivery address with `PUT /api/profile/address` before testing delivery or order flows. A hosted demo login will be added here after deployment; no live demo is available yet.

## Feature status

| Area | Status |
| --- | --- |
| Signup/login and per-user bearer-token isolation | Implemented; local tests pass |
| Restaurants, menus, structured search and ETA | Implemented; seeded data and direct MCP search verified locally |
| Cart, guardrail checks, preview confirmation and simulated order lifecycle | Implemented; local tests pass; no order was placed in smoke checks |
| Authenticated Streamable HTTP MCP at `/mcp` | Implemented; local MCP client flow verified |
| Genie chat streaming and tool-argument trace | Implemented; local smoke flow verified |
| Public deployment and incognito verification | Not done |
| Full 25-intent eval | Attempted; 22 of 25 requests blocked by Groq HTTP 429 limits in the latest run |

The MCP tool names are `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order`.

## AI usage log

- Groq `openai/gpt-oss-120b`, through LangGraph and the MCP adapter, interprets food requests and chooses among the typed commerce tools. The service layer enforces diet, allergen, budget, restaurant-open, and order-confirmation rules.
- Codex was used to assist with implementation, debugging, documentation, and local verification. Review the code and test results before relying on the system; model output is not the source of truth for safety checks.

## Tests and evals

Run backend tests with `python -m pytest backend/tests -q`. Run at least 25 intents against a running API and configured Groq key with `python evals/run_eval.py --limit 25`.

### Current eval run (2026-12-23)

The first live run requested 25 intents against a local SQLite database and the configured Groq model. **20 completed and 5 were blocked** by Groq request timeouts or HTTP 429 rate limits. Of the 20 completed, the runner reported **18/20 task success (90%)**, 2 detected constraint violations, 1.4 average tool calls, and 22.23 seconds average latency. Reported cost is **$0.00 in the script**, which is a placeholder because token usage is not yet captured; it is not a measured cost.

These task-success and violation figures are preliminary. The evaluator checks a limited set of textual and tool-call conditions; it does not independently prove that every task goal was completed. Treat its score as a heuristic, not a validated quality score. Cost is not measured because token usage is not yet captured.

### Local smoke evaluation (2026-12-27)

Requested 25 intents against the local smoke database. **25 completed**. The 25 completed intents had no violations detected by the current heuristic, which is too good a sample for a reliable success claim. Their average latency was 2.60 seconds and average tool calls were 1.0. Cost is unmeasured; `$0.00` is only the script placeholder. The per-intent report is `evals/verification_2026-12-27.json`.

To reduce request pressure on a repeat run, the eval runner supports `--spacing-seconds`, for example `python evals/run_eval.py --limit 25 --spacing-seconds 20`. The provider can still rate-limit individual agent turns that require multiple model calls.

## Production deployment

The repository includes `render.yaml` and `backend/Dockerfile` for the API. The production layout is Render for FastAPI, Neon for Postgres, and Vercel for Next.js.

1. Create a Neon Postgres project and copy its pooled or direct connection string into Render as `DATABASE_URL`. Neon speaks standard Postgres, so the value works with this project's `psycopg` driver.
2. In Render, create a Blueprint from this repository and select `render.yaml`. Set `GROQ_API_KEY` in Render's secret environment variables. After the first deploy, set `MCP_BASE_URL` and `API_BASE_URL` to the Render HTTPS URL followed by `/mcp` for the MCP value, and set `MCP_ALLOWED_HOSTS` to the Render hostname.
3. Deploy `web/` as a Vercel project with **Root Directory** `web`. Set `NEXT_PUBLIC_API_URL` to the Render API HTTPS URL for Production and Preview. Copy the resulting Vercel HTTPS URL into the Render API's `WEB_ORIGINS`, then redeploy the API.
4. Verify `GET /health`, `POST /api/eval/token`, and `/mcp` from the public HTTPS API URL. Open the Vercel URL in an incognito window, create a disposable test account, and run a search, cart add, preview, and cancel/keep-editing flow.

Never commit `DATABASE_URL`, `GROQ_API_KEY`, or any hosted bearer token. Enter them in the provider dashboards as secrets.

### Follow-up run reported by the project owner (2026-12-27)

The project owner reports rerunning all 25 sample intents after the changes and observing 25/25 successful outcomes. The raw output from that follow-up run has not been added to this repository, so this is owner-reported rather than independently auditable here. The saved report immediately above is the separate local run captured by Codex.

## Submission requirements still to complete

- Deploy the API and web app and keep the live solution online through the submission period.
- Create a hosted test login and verify the live link in an incognito window.
- Verify `/mcp` with an external MCP client.
- Rerun at least 25 intents with enough Groq request quota, then report the measured results.
