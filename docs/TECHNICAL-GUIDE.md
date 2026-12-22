# LoreMasterBot — Plain-English Technical Guide

This guide is a quick reference for explaining how LoreMasterBot works in plain English during technical conversations or interviews.

---

## 1. How the Application Works (The Big Picture)

LoreMasterBot is a World of Warcraft lookup assistant that pairs **official structured game data from Blizzard** with a **conversational AI model**.

When you ask a question like *"Tell me about Thunderfury"*, the app does **not** just let an AI model guess from memory:
1. It sends your question and a menu of 29 lookup tools to the AI model and requires it to pick a tool for factual questions.
2. Python receives the model's tool request and queries Blizzard's official Game Data API.
3. Python hands the exact official JSON record back to the AI model.
4. The AI model summarizes only what came back in that official record, in character as the Loremaster's Companion.

If the model refuses to call a tool on a factual question, LoreMasterBot blocks the unverified reply instead of showing a hallucinated answer. If Blizzard returns several plausible matches (like searching `"Blade"`), LoreMasterBot asks you to clarify rather than silently guessing the first result.

---

## 2. Purpose of Each Major Python Module

- **`main.py` & `web.py`** — Thin entry points. `main.py` starts the terminal CLI; `web.py` starts the Gradio web app. Keeping entry points thin makes the core modules easy to test without starting a server.
- **`src/config.py`** — Central settings and safety rules. Loads environment variables and `.env`, configures the AI provider (`ollama`, `gemini`, or `custom`), enforces resource limits (prompt length, output tokens, history turns, rate limits), checks hosted-mode auth requirements, and redacts secrets before anything is printed to logs.
- **`src/api/blizzard.py`** — The only file that talks to Blizzard's servers. Manages OAuth tokens, searches entities, fetches official JSON records, disambiguates search results, retries transient errors safely, and stores recent responses in a bounded in-memory TTL cache.
- **`src/tools/schemas.py`** — The "menu" of 29 tools (items, creatures, quests, mounts, bosses, spells, playable races/classes/specs, professions, factions, WoW Token price, housing decor/rooms, etc.) described in OpenAI tool-calling JSON schema format.
- **`src/tools/handlers.py`** — The bridge between AI tool names and `src/api/blizzard.py`. Validates inputs, runs the matching Blizzard lookup, trims huge payloads so they fit the model's context window, and clearly labels whether a lookup succeeded, was ambiguous, wasn't found, was rate-limited, failed authentication, or hit a temporary outage.
- **`src/bot.py`** — The conversation engine. Coordinates the two-pass AI workflow, builds the OpenAI-compatible client, enforces tool usage on factual prompts, keeps multi-tool history valid for the Chat Completions protocol, and trims older turns cleanly.
- **`src/web.py`** — The Gradio web interface. Provides the 8-bit campfire Search-to-Chat UI, password login for hosted mode, per-session isolated history (`gr.State`), per-session rate throttling, request queueing, and mobile/iPad responsive layout.

---

## 3. How Blizzard Authentication Works

Blizzard's Game Data API uses **OAuth 2.0 Client Credentials** (machine-to-machine login, no end-user Battle.net login required):
1. At startup, `src/api/blizzard.py` sends `BLIZZARD_CLIENT_ID` and `BLIZZARD_CLIENT_SECRET` via HTTP POST to `https://oauth.battle.net/token` with `grant_type=client_credentials`.
2. Blizzard returns a short-lived **Bearer access token** and its lifetime (`expires_in`).
3. Every Game Data request sends `Authorization: Bearer <token>`.
4. Before each tool call, `ensure_valid_token()` checks the expiration timestamp and refreshes the token **60 seconds early**. If Blizzard still returns HTTP `401 Unauthorized` (for example, a revoked token), `_authorized_get()` clears the dead token, refreshes once, and retries the request once.

---

## 4. How AI Tool Calling Works

The AI model **never calls Blizzard directly** and never sees your Blizzard credentials:
1. **Pass 1 (Tool Selection)**: `src/bot.py` sends your message + `SYSTEM_PROMPT` + `TOOL_SCHEMAS`. For greetings or `"help"`, it sets `tool_choice="none"`. For factual questions, it sets `tool_choice="required"`.
2. **Tool Execution**: The model replies with structured `tool_calls` (for example, `search_item_by_name({"search_term": "Thunderfury"})`). Python validates the arguments, runs the handler, and gets back official text.
3. **Pass 2 (Grounded Answer)**: Python appends one assistant message recording all tool calls, followed by one `role="tool"` message per result (linked by `tool_call_id`), then calls the model a second time **without** tools so it writes the final answer strictly from the returned Blizzard data.

Because `openai` Chat Completions is an industry-standard wire format, the exact same loop works with local Ollama, Google Gemini, OpenAI, xAI/Grok, or Groq simply by changing the base URL, API key, and model name.

---

## 5. How the Web Interface Communicates with the Backend

- `src/web.py` uses **Gradio Blocks** (which runs on FastAPI/Starlette + Uvicorn under the hood).
- When a browser submits a query, Gradio sends the event to the Python backend over its internal queue (`app.queue`), keeping each browser session's chat messages, LLM history, and cooldown timer isolated in `gr.State`.
- The backend calls the exact same `process_user_turn()` function used by the CLI (`main.py`), passing that user's session history instead of any shared global list.
- When `auth` is enabled, Gradio requires login before granting access to the app and its backend endpoints.

---

## 6. How Local and Hosted Configurations Differ

| Aspect | Local Desktop Mode (`HOSTED_MODE=false`) | Hosted Render Mode (`HOSTED_MODE=true` / `RENDER=true`) |
|---|---|---|
| **Network binding** | `127.0.0.1:7860` (your machine only) | `0.0.0.0:$PORT` (required by Render) |
| **Authentication** | Optional (convenient localhost dev) | **Mandatory fail-closed** (`WEB_AUTH_USERNAME` + `WEB_AUTH_PASSWORD` >= 8 chars) |
| **AI Provider** | Local Ollama works out of the box (`localhost:11434`) | Refuses `localhost` Ollama; requires a hosted provider (`gemini` or `custom`) |
| **Secrets source** | Local `.env` file (gitignored) | Render Dashboard environment variables |
| **Lifecycle** | Runs while your computer is on | Sleeps after 15 min idle; cold-starts in ~30–60s; ephemeral memory/disk |

---

## 7. What the Application Cannot Guarantee

Being honest about system boundaries is essential in support and systems work:
- **Not 100% hallucination-proof**: Requiring tool calls and strict prompts dramatically reduces invented lore, but an LLM can still misinterpret, omit, or over-embellish sparse fields from a valid Blizzard JSON payload.
- **No lore biographies**: Blizzard's Game Data API is a structured in-game database (items, quests, bosses, spells, factions), not an encyclopedia of novel/story biographies.
- **Not a permanent billing firewall**: In-memory rate limits and token caps reduce waste, but they reset on restart; provider-side hard spending limits are still required.
- **Not ready for unauthenticated public traffic**: Hosted mode uses a single shared password and free-tier single-instance memory (`512 MB`), which is appropriate for private personal access but not public multi-user hosting.
