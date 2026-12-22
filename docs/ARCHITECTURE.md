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
  │   • Every handler runs inside blizzard.lookup_scope() (ContextVar request-local state)
  │   • Distinguishes: official record, AMBIGUOUS MATCHES (with IDs & verified details),
  │     NO OFFICIAL DATA FOUND, HTTP 401 auth failure, HTTP 429 rate limit, and
  │     temporary 5xx/network outage
  ▼
src/api/blizzard.py
  │   • Thread-safe OAuth 2.0 client_credentials token management (_token_lock,
  │     60s pre-expiry refresh, 401 single refresh-and-retry without stomping newer tokens)
  │   • Region/locale routing (us/eu/kr/tw, static-{region} & dynamic-{region})
  │   • Bounded retry (1 retry) on HTTP 429 / 502 / 503 / 504 with capped Retry-After
  │   • Thread-safe BoundedTTLCache (500 entries, 6h TTL) for static search & detail docs;
  │     locked 60s TTL cache for dynamic WoW Token gold price
  │   • Disambiguation (_analyze_search_results): deduplicates by ID; explicit numeric ID
  │     or single exact name resolves; multiple distinct IDs (exact or partial) require
  │     clarification with IDs & verified distinguishing details; unrelated hits -> not_found
  ▼
src/bot.py :: Verified outcome handling & second model pass
  │   • Appends one assistant message containing all tool_calls + one tool message per result
  │   • If EVERY requested lookup failed or requires clarification -> returns a
  │     deterministic application-controlled response directly (skips 2nd model call so
  │     unverified lore cannot be fabricated after failed retrieval)
  │   • If mixed success + failure -> runs 2nd model pass on verified evidence and appends
  │     concise verified notes for failed/ambiguous sibling lookups
  │   • Preserves provider extras (e.g., Gemini thought_signature) & turn-safe trimming
  ▼
User receives response (CLI stdout or Gradio session-isolated gr.Chatbot)
```

## Module Map

| File | Responsibility |
|---|---|
| `main.py` | Thin CLI launcher calling `src.bot.run()`. |
| `web.py` | Thin web launcher calling `src.web.launch_web()`. |
| `src/config.py` | Loads `.env` and environment variables, defines provider/region/resource limits, validates hosted-mode safety, redacts secrets from logs, and holds `SYSTEM_PROMPT`. Never talks to the network on import. |
| `src/bot.py` | Builds the OpenAI-compatible HTTP client (`trust_env=False`, bounded timeout/retries), runs the two-pass tool-calling loop, enforces factual tool usage and deterministic failed-retrieval responses, classifies provider errors, and manages turn-safe history trimming. |
| `src/api/blizzard.py` | Sole module contacting `oauth.battle.net` and `{region}.api.blizzard.com`. Handles thread-safe OAuth token lifecycle, ContextVar request-scoped lookup state, search disambiguation (including duplicate exact names), static index resolution, and locked bounded TTL caching. |
| `src/tools/schemas.py` | JSON tool definitions (29 tools) sent to the AI model so it knows which Blizzard lookups exist and what parameters they require. |
| `src/tools/handlers.py` | Executes each requested tool inside `lookup_scope()`, caps oversized JSON responses (`MAX_TOOL_RESULT_CHARS=8000`), and formats strict grounding/clarification/error messages for the model. |
| `src/web.py` | 8bitcn-ui styled Gradio Search-to-Chat interface, constant-time private authentication (`hmac.compare_digest`), per-session `gr.State` isolation and throttling, queue/concurrency caps, HTML escaping, and mobile/iPad responsive styling. |
| `render.yaml` / `.python-version` | Render Free Tier Blueprint (`plan: free`) and pinned Python `3.12.16` runtime. |
