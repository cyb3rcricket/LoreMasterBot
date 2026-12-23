# Testing & Verification Record

This document records the automated test results, isolated browser QA checks, and remaining live checks for LoreMasterBot on branch `feat/render-deployment-preparation`.

---

## 1. Environment & Dependency Baseline

- **Python runtime**: `3.12.16` (isolated `.venv`)
- **Key resolved packages**: `gradio 6.34.0`, `openai 3.75.0`, `requests 2.34.2`, `httpx 0.29.0`, `fastapi 0.168.4`, `pydantic 2.14.4`, `python-dotenv 1.2.4`, `pytest 9.2.0`
- **Bytecode compile check**: `python -m compileall -q main.py web.py src tests` — passed (0 errors)

---

## 2. Automated Test Suite (Baseline vs. Final)

All automated tests run **100% offline with mocked Blizzard and AI provider responses**. No live API keys or billable calls are required. GitHub Actions CI runs `compileall` and `pytest` across both **Python 3.11** and **Python 3.12**.

| Run | Passed | Failed | Skipped | Notes |
|---|---:|---:|---:|---|
| **Baseline** (commit `000ed51`) | 253 | 0 | 0 | Existing CLI, Blizzard expansion, provider, and web UI suites |
| **Final** (`feat/render-deployment-preparation`) | **300** | **0** | **0** | Added 47 new tests (44 in `tests/test_render_and_reliability.py` + 3 expanded 404/500/401 index-failure cases in `tests/test_blizzard_expansion.py`) |

### Coverage by Area
- `tests/test_render_and_reliability.py`:
  - Request-scoped lookup isolation across 5 overlapping concurrent threads (`200`, `401`, `429`, `404`, ambiguous), concurrent 401 single-refresh token reuse, and thread-safe `BoundedTTLCache` stress checks
  - Exact case-insensitive match, duplicate exact-name distinct-ID clarification with verified details, same-ID deduplication, explicit numeric ID resolution, unique partial match, unrelated fuzzy hit rejection, and multi-match `AMBIGUOUS MATCHES`
  - Deterministic application-controlled factual failure responses across all 8 failure/clarification cases (`invalid_args`, `unknown_tool`, `missing_record`, `auth_failure`, `temporary_failure`, `rate_limit`, `ambiguous_search`, `handler_exception`) blocking mocked second-pass fabrication, plus mixed successful + failed sibling lookups
  - Blizzard HTTP 429 retry, HTTP 503 retry recovery, timeout temporary-failure distinction, HTTP 401 token refresh, region/locale routing (`eu` / `de_DE`), and `BoundedTTLCache` max-size & TTL eviction
  - Missing tool-call blocking on factual queries (`MISSING_TOOL_CALL_FALLBACK`), conversational help queries (`help`, `what can you do`), `max_tokens` enforcement, `MAX_PROMPT_CHARS` rejection, provider timeout/400 tool-error classification, and secret redaction in logs
  - Hosted fail-closed startup (missing auth, short password, localhost Ollama), constant-time `hmac.compare_digest` verification, local partial-auth rejection, `0.0.0.0:$PORT` hosted launch + `share=False` + queue/concurrency config, multi-session isolation & independent rate throttling, reset flow, and HTML escaping in status badges
- `tests/test_blizzard_expansion.py`, `tests/test_bot_regressions.py`, `tests/test_p1_regressions.py`, `tests/test_nov6_audit_regressions.py`, `tests/test_llm_providers.py`, `tests/test_tool_call_metadata.py`, `tests/test_web_ui.py`:
  - All 29 tool schemas/handlers, multi-tool protocol order, Gemini `thought_signature` preservation, WoW Token TTL cache, CLI exit safety, and web view state transitions.

### Running Tests Locally
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -v
```

---

## 3. Isolated Rendered Browser QA (Mocked Data Only)

> **Explicit Mock Disclosure**: Browser QA was executed against an isolated local Gradio instance running in `HOSTED_MODE=true` exercising the real `src/bot.py`, `src/tools/handlers.py`, and `src/api/blizzard.py` paths with **mocked HTTP and AI provider responses** and temporary local-only test credentials. Mock code lives outside the repository and cannot run in production.

### Verified in Real Headless Browser
- **Private authentication**: Unauthenticated `GET /` rendered the Gradio login form (`LoreMasterBot Private Access`); invalid password returned `403` and blocked the Search UI; valid test credentials unlocked `LOREMASTER SEARCH`.
- **Search-to-Chat & real-handler verification**: Normal lookup (`Thunderfury`), duplicate exact-name clarification (`Fireball` listing both distinct IDs with verified Epic/Rare details without triggering a 2nd model pass), failed lookup (`GhostRelic` returning deterministic not-found without leaking mocked 2nd-pass fabrication), empty-input validation, keyboard Enter submit, and `New Search` full session reset.
- **Keyboard & accessibility**: Tab traversal across inputs/buttons with visible 3px gold focus outlines; dark campfire surface, input-label, and bubble contrast verified visually.
- **Session separation**: Opening a second tab while a conversation was active started clean on `LOREMASTER SEARCH` with empty chat state.
- **Responsive layout (zero horizontal overflow)**: Verified on both Search View and Chat View at `390x844` (mobile), `768x1024` (iPad portrait), `1024x768` (iPad landscape), `1366x768` (desktop), and `1920x1080` (widescreen).
- **Console/network errors**: Zero first-party localhost errors during normal flows. External Google Fonts (`fonts.googleapis.com`) were blocked by the test sandbox (expected sandbox limitation; monospace fallbacks rendered cleanly).

---

## 4. Live Checks Still Required After Deployment

The following could **not** be run in this offline preparation phase and must be checked once deployed on Render with real credentials:
1. Live Battle.net OAuth token acquisition and real Blizzard Game Data API lookups from Render's outbound network.
2. Live tool-calling compatibility and response quality with your chosen hosted AI provider/model (`gemini` or `custom`).
3. Live Render Free Tier build, startup health check on `/`, `0.0.0.0:$PORT` binding, and 15-minute idle spin-down / cold-start recovery on real iPad Safari.
4. External Google Fonts (`Press Start 2P` / `JetBrains Mono`) rendering on a real browser outside the sandbox.

## Hosted context regression checks

Run each profile in a fresh process with no local overrides.

```sh
COMPACT_CONTEXT=false python -m pytest -q
COMPACT_CONTEXT=true python -m pytest -q
python -m scripts.measure_context
```

The optional benchmark uses tiktoken (development only). Its first run may
download the o200k_base vocabulary. No prompts are sent to a provider.
The fixtures deliberately reuse an item question and vary the synthetic
payload size. They test input size only, not routing or answer quality.
Counts cover compact JSON for messages, tools and tool choice. Chat templates,
provider overhead, generated arguments, reasoning, output and retries can
change actual usage. The controls are per payload and per turn, not a hard
quota. Long answers and several large results can still exceed a minute limit.

Compact mode keeps original turn history available to the UI. Only previous
turns in outgoing requests lose tool protocol messages. Query hints include
the requested name or ID and, when available, a leading single-record ID.
They are not proof that a lookup succeeded. Before relying on hosted results,
compare provider usage and routing on IDs, ambiguous names, sparse records,
follow-ups, mixed failures and multi-tool questions. Check whether the shorter
payload cap drops needed details. Override MAX_TOOL_RESULT_CHARS separately
if needed. Remove explicit history and payload overrides to restore profile
defaults when switching COMPACT_CONTEXT.
