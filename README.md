# Twiggy Genie

Twiggy Genie is a conversational food ordering prototype backed by a shared Commerce API and authenticated MCP tools.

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

The returned token is used as `Authorization: Bearer <token>` for API routes and MCP at `/mcp`. Set `MCP_ALLOWED_HOSTS` to the public hostname (comma separated, including port patterns if needed) when deploying. Profile-only eval users have no delivery address; set one through `/api/profile/address` before order placement.

## Tests and evals

Run backend tests with `python -m pytest backend/tests -q`. Run at least 25 intents against a running API and configured Groq key with `python evals/run_eval.py --limit 25`.

### Current eval run (2026-12-23)

The first live run requested 25 intents against a local SQLite database and the configured Groq model. **20 completed and 5 were blocked** by Groq request timeouts or HTTP 429 rate limits. Of the 20 completed, the runner reported **4/20 task success (20%)**, 17 detected constraint violations, 1.4 average tool calls, and 22.23 seconds average latency. Reported cost is **$0.00 in the script**, which is a placeholder because token usage is not yet captured; it is not a measured cost.

These task-success and violation figures are preliminary: the evaluator currently treats most question marks as clarification mismatches, although some are required confirmation or choice questions, and it can mistake a safe allergen refusal for an allergen violation. Do not present the preliminary success rate as a validated quality score. The raw per-intent record is `evals/latest_results.json`; fix the evaluator’s classification and add usage accounting before using results for the final submission.

### Local smoke evaluation (2026-12-27)

Requested 25 intents against the local smoke database. **3 completed and 22 were blocked** by Groq HTTP 429 request limits (10 requests per minute). The 3 completed intents had no violations detected by the current heuristic, but this is too small a sample to claim a reliable success rate. Their average latency was 2.60 seconds and average tool calls were 1.0. Cost remains unmeasured; `$0.00` is only the script placeholder. The per-intent report is `evals/verification_2026-12-27.json`.

## Submission requirements still to complete

- Deploy the API and web app and keep the live solution online through the submission period.
- Verify `/mcp` with an external MCP client.
- Rerun at least 25 intents with enough Groq request quota, then report the measured results.
- Finish `ARCHITECTURE.md`, profile editing, and a dedicated order confirmation UI.
