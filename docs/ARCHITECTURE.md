# LoreMasterBot Architecture

This document summarizes the verified architecture of LoreMasterBot across its CLI (`main.py`) and web (`web.py`) entry points.

## High-Level Request Flow

```
User (CLI terminal or Gradio Web UI on desktop/iPad)
  │
  ▼
Entry point: main.py (src.bot.run) OR web.py (src.web.launch_web)
  │   • Validates provider, Blizzard region, credentials
  │   • In HOSTED_MODE: fails closed if WEB_AUTH_* missing or localhost Ollama selected
  │   • Acquires initial Blizzard OAuth token (client_credentials)
  ▼
src/bot.py :: process_user_turn(user_prompt, conversation_history)
  │   1. Enforces MAX_PROMPT_CHARS before calling the AI model
  │   2. Classifies exact conversational/help phrases (tool_choice="none")
  │      vs. factual WoW queries (tool_choice="required")
  │   3. First OpenAI-compatible Chat Completions call (bounded timeout & max_tokens)
  │   4. Parses official tool_calls (or fallback JSON tool arrays for local models),
  │      deduplicates, and caps at MAX_TOOL_CALLS_PER_TURN
  │   5. If factual query produced NO tool calls -> returns MISSING_TOOL_CALL_FALLBACK
  │      (never passes unverified model text through as factual lore)
  ▼
src/tools/handlers.py :: TOOL_HANDLERS[name](args, access_token)
  │   • 29 registered tools matching src/tools/schemas.py
  │   • Distinguishes: official record, AMBIGUOUS MATCHES, NO OFFICIAL DATA FOUND,
  │     HTTP 401 auth failure, HTTP 429 rate limit, and temporary 5xx/network outage
  ▼
src/api/blizzard.py
  │   • OAuth 2.0 client_credentials token management (60s pre-expiry refresh,
  │     401 single refresh-and-retry)
  │   • Region/locale routing (us/eu/kr/tw, static-{region} & dynamic-{region})
  │   • Bounded retry (1 retry) on HTTP 429 / 502 / 503 / 504 with capped Retry-After
  │   • BoundedTTLCache (500 entries, 6h TTL) for static search & detail docs;
  │     60s TTL for dynamic WoW Token gold price
  │   • Disambiguation (_analyze_search_results): exact ID/name -> unique partial ->
  │     ambiguous candidate list -> not_found (never silently picks unrelated results[0])
  ▼
src/bot.py :: Second OpenAI-compatible Chat Completions call (no tools)
  │   • Appends one assistant message containing all tool_calls + one tool message per result
  │   • Preserves provider extras (e.g., Gemini thought_signature)
  │   • Model writes grounded in-character reply from returned tool data
  │   • Trims history cleanly on complete turn boundaries (MAX_HISTORY_TURNS)
  ▼
User receives response (CLI stdout or Gradio session-isolated gr.Chatbot)
```

## Module Map

| File | Responsibility |
|---|---|
| `main.py` | Thin CLI launcher calling `src.bot.run()`. |
| `web.py` | Thin web launcher calling `src.web.launch_web()`. |
| `src/config.py` | Loads `.env` and environment variables, defines provider/region/resource limits, validates hosted-mode safety, redacts secrets from logs, and holds `SYSTEM_PROMPT`. Never talks to the network on import. |
| `src/bot.py` | Builds the OpenAI-compatible HTTP client (`trust_env=False`, bounded timeout/retries), runs the two-pass tool-calling loop, enforces factual tool usage, classifies provider errors, and manages turn-safe history trimming. |
| `src/api/blizzard.py` | Sole module contacting `oauth.battle.net` and `{region}.api.blizzard.com`. Handles OAuth token lifecycle, search disambiguation, static index resolution, bounded TTL caching, and error classification. |
| `src/tools/schemas.py` | JSON tool definitions (29 tools) sent to the AI model so it knows which Blizzard lookups exist and what parameters they require. |
| `src/tools/handlers.py` | Executes each requested tool against `src/api/blizzard.py`, caps oversized JSON responses (`MAX_TOOL_RESULT_CHARS=8000`), and formats strict grounding/clarification/error messages for the model. |
| `src/web.py` | 8bitcn-ui styled Gradio Search-to-Chat interface, constant-time private authentication (`hmac.compare_digest`), per-session `gr.State` isolation and throttling, queue/concurrency caps, HTML escaping, and mobile/iPad responsive styling. |
| `render.yaml` / `.python-version` | Render Free Tier Blueprint (`plan: free`) and pinned Python `3.12.16` runtime. |
