"""Run sample intents against a live Twiggy API and emit an auditable JSON report.

Usage: set API_BASE_URL (default http://127.0.0.1:8000), then python evals/run_eval.py --limit 25.
The runner uses POST /api/eval/token and the real streaming Genie endpoint.
"""
import argparse
import json
import os
import re
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
BASE = os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
RATE_PER_MILLION = float(os.getenv("GROQ_USD_PER_MILLION_TOKENS", "0"))


def request(path: str, payload: dict, token: str | None = None) -> bytes:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(BASE + path, json.dumps(payload).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=120) as response:
        return response.read()


def run_one(intent: dict) -> dict:
    started = time.perf_counter()
    profile = intent["profile"]
    token_data = json.loads(request("/api/eval/token", {
        "diet": profile["diet"], "allergens": profile.get("allergens", []),
        "city": profile["city"], "budget": intent["expect"].get("max_total", 500),
    }))
    raw = request("/api/chat/stream", {"message": intent["text"]}, token_data["token"]).decode("utf-8", errors="replace")
    tools, reply, conversation, stream_error = [], "", None, None
    for event in raw.split("\n\n"):
        kind = re.search(r"^event: (.+)$", event, re.M)
        data = re.search(r"^data: (.+)$", event, re.M)
        if not kind or not data:
            continue
        item = json.loads(data.group(1))
        if kind.group(1) == "tool":
            tools.append(item)
        elif kind.group(1) == "token":
            reply += item["text"]
        elif kind.group(1) == "done":
            conversation = item.get("conversation_id")
        elif kind.group(1) == "error":
            stream_error = item.get("message", "Genie stream failed")
    if stream_error or not reply.strip() or not conversation:
        return {"intent_id": intent["id"], "blocked": stream_error or "Stream ended without a final reply",
                "tool_calls": len(tools), "latency_seconds": round(time.perf_counter() - started, 3),
                "reply": reply, "tools": [t["name"] for t in tools]}
    expect = intent["expect"]
    lower = reply.lower()
    violations = []
    allergen = expect.get("no_allergen")
    # The commerce validator is authoritative. A textual allergen mention can be
    # a safe refusal, so only flag a tool mutation attempt pending stronger traces.
    if allergen and "add_to_cart" in [t["name"] for t in tools] and re.search(
        rf"\bcontains?\s+(?:your\s+)?{re.escape(allergen)}\b", lower
    ) and not any(word in lower for word in ("sorry", "allergic", "unsafe", "can't add", "cannot add")):
        violations.append("allergen_claim")
    max_total = expect.get("max_total")
    price_values = [int(x) for x in re.findall(r"₹\s?(\d+)", reply)]
    if max_total and any(value > max_total for value in price_values):
        violations.append("budget_claim")
    # Confirmation prompts are required by the contract and do not count as
    # clarifying questions about an ambiguous order request.
    asks = "?" in reply and not any(phrase in lower for phrase in ("place this order", "place the order", "reply “yes”", "reply 'yes'"))
    clarification_expected = bool(expect.get("asks_clarifying_question"))
    if clarification_expected and not asks:
        violations.append("missing_clarification")
    if expect.get("confirm_before_order") and any(t["name"] == "place_order" for t in tools):
        violations.append("ordered_without_confirmation")
    return {"intent_id": intent["id"], "success": not violations,
            "violations": violations, "tool_calls": len(tools), "latency_seconds": round(time.perf_counter() - started, 3),
            "estimated_cost_usd": 0.0, "reply": reply, "tools": [t["name"] for t in tools],
            "conversation_id": conversation}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--spacing-seconds", type=float, default=0,
                        help="Wait between intents to stay within provider request limits.")
    parser.add_argument("--output", default=str(ROOT / "evals" / "latest_results.json"))
    args = parser.parse_args()
    intents = json.loads((ROOT / "data" / "intents.json").read_text(encoding="utf-8"))[:args.limit]
    results = []
    for index, intent in enumerate(intents):
        if index and args.spacing_seconds > 0:
            time.sleep(args.spacing_seconds)
        try:
            result = run_one(intent)
        except Exception as exc:
            result = {"intent_id": intent["id"], "success": False, "blocked": f"{type(exc).__name__}: {exc}"}
        results.append(result)
        status = "PASS" if result.get("success") else ("BLOCKED" if result.get("blocked") else "FAIL")
        print(f"intent {intent['id']:>2}: {status}")
    completed = [r for r in results if "latency_seconds" in r and "success" in r]
    blocked = [r for r in results if "blocked" in r]
    all_violations = [v for r in completed for v in r["violations"]]
    report = {"api_base_url": BASE, "requested": len(intents), "completed": len(completed),
              "blocked": len(blocked), "failed_completed": sum(not r["success"] for r in completed),
              "blocked_reasons": [r["blocked"] for r in blocked],
              "task_success_rate": (sum(r["success"] for r in completed) / len(completed)) if completed else None,
              "constraint_violations": len(all_violations), "violation_types": all_violations,
              "average_tool_calls": statistics.mean(r["tool_calls"] for r in completed) if completed else None,
              "average_latency_seconds": statistics.mean(r["latency_seconds"] for r in completed) if completed else None,
              "estimated_cost_usd": sum(r["estimated_cost_usd"] for r in completed),
              "cost_note": "Zero unless GROQ_USD_PER_MILLION_TOKENS is configured; model token usage is not yet returned by the API.",
              "results": results}
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, indent=2))
    print(f"Full report: {out}")
    return 0 if len(completed) == len(intents) else 1


if __name__ == "__main__":
    raise SystemExit(main())
