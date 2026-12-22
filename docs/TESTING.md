# Testing & Verification Record

This document records the automated test results, isolated browser QA checks, and remaining live checks for LoreMasterBot on branch `feat/render-deployment-preparation`.

---

## 1. Environment & Dependency Baseline

- **Python runtime**: `3.12.16` (isolated `.venv`)
- **Key resolved packages**: `gradio 6.34.0`, `openai 3.75.0`, `requests 2.34.2`, `httpx 0.29.0`, `fastapi 0.168.4`, `pydantic 2.14.4`, `python-dotenv 1.2.4`, `pytest 9.2.0`
- **Bytecode compile check**: `python -m compileall -q main.py web.py src tests` — passed (0 errors)

---

## 2. Automated Test Suite (Baseline vs. Final)

All automated tests run **100% offline with mocked Blizzard and AI provider responses**. No live API keys or billable calls are required.

| Run | Passed | Failed | Skipped | Notes |
|---|---:|---:|---:|---|
| **Baseline** (commit `000ed51`) | 253 | 0 | 0 | Existing CLI, Blizzard expansion, provider, and web UI suites |
| **Final** (`feat/render-deployment-preparation`) | **284** | **0** | **0** | Added 31 new tests (28 in `tests/test_render_and_reliability.py` + 3 expanded 404/500/401 index-failure cases in `tests/test_blizzard_expansion.py`) |

### Coverage by Area
- `tests/test_render_and_reliability.py`:
  - Exact case-insensitive search match, unique partial match, numeric ID lookup, unrelated fuzzy hit rejection, and multi-match `AMBIGUOUS MATCHES` clarification
  - Blizzard HTTP 429 retry + distinct rate-limit message, HTTP 503 retry recovery, timeout temporary-failure distinction, HTTP 401 token refresh-and-retry, region/locale routing (`eu` / `de_DE`), and `BoundedTTLCache` max-size & TTL eviction
  - Missing tool-call blocking on factual queries (`MISSING_TOOL_CALL_FALLBACK`), conversational help queries (`help`, `what can you do`), malformed tool arguments, `max_tokens` enforcement, `MAX_PROMPT_CHARS` rejection, provider timeout/400 tool-error classification, and secret redaction in logs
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

> **Explicit Mock Disclosure**: Browser QA was executed against an isolated local Gradio instance running in `HOSTED_MODE=true` using **mocked Blizzard and AI provider responses** (`[MOCKED QA DEMO]`) and temporary local-only test credentials. Mock code lives outside the repository and cannot run in production.

### Verified in Real Headless Browser
- **Private authentication**: Unauthenticated `GET /` rendered the Gradio login form (`LoreMasterBot Private Access`); invalid password returned `403` and blocked the Search UI; valid test credentials unlocked `LOREMASTER SEARCH`.
- **Search-to-Chat workflow**: Empty-input validation banner, keyboard Enter submit (`Thunderfury`), long unbreakable URL wrapping inside chat bubbles, mocked ambiguous-match clarification (`Blade`), friendly provider timeout error without tracebacks, blocked unverified text when model omits tool calls, and `New Search` full session reset.
- **Keyboard & accessibility**: Tab traversal across inputs/buttons with visible 3px gold focus outlines; dark campfire surface contrast verified visually (initial Gradio 6 white-wrapper and light input-label contrast defects were identified from rendered screenshots and fixed in `src/web.py`).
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
