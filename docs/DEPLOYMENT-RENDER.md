# Deploying LoreMasterBot to Render (Free Tier, Private Access)

This guide covers deploying **LoreMasterBot** as a private, password-protected personal web service on **Render's Free Tier** so you can use it remotely (for example, from an iPad) without keeping a home computer running.

> **Important**: This repository is prepared for deployment, **not** deployed automatically. Review the configuration, enter your own credentials directly in Render's dashboard, and verify live behavior after your first deploy.

---

## 1. Exact Render Service Configuration

You can deploy either via the included Blueprint (`render.yaml`) or manually in the Render Dashboard.

### Option A: Blueprint (`render.yaml`) — Recommended
1. In Render Dashboard, click **New → Blueprint** and connect `cyb3rcricket/LoreMasterBot`.
2. Confirm Render reads `render.yaml` with `plan: free` (never omit `plan: free`, because Render's Blueprint spec defaults to a paid tier if `plan` is unset).
3. Enter the `sync: false` environment variables listed below when prompted.

### Option B: Manual Web Service Configuration
| Setting | Exact Value |
|---|---|
| **Service Type** | Web Service |
| **Runtime** | Python 3 |
| **Instance Type / Plan** | **Free** (`0.1 CPU`, `512 MB RAM`) |
| **Build Command** | `pip install -r requirements.txt` |
| **Start Command** | `python web.py` |
| **Health Check Path** | `/` |
| **Python Version** | `3.12.16` (set via `PYTHON_VERSION=3.12.16` and `.python-version` so Render does not default to Python 3.14) |

---

## 2. Environment Variables

Enter all secrets directly in **Render Dashboard → Environment**. Never commit real keys or passwords to git or `render.yaml`.

### Required in Hosted Mode
| Variable | Purpose |
|---|---|
| `HOSTED_MODE` | Set to `true` (Render also sets `RENDER=true` automatically). Enables fail-closed hosted checks and `0.0.0.0:$PORT` binding. |
| `PYTHON_VERSION` | `3.12.16` (matches `.python-version` and tested dependency wheels). |
| `BLIZZARD_CLIENT_ID` | Battle.net Developer Portal OAuth client ID (`https://develop.battle.net`). |
| `BLIZZARD_CLIENT_SECRET` | Battle.net Developer Portal OAuth client secret. |
| `WEB_AUTH_USERNAME` | Private login username for Gradio authentication. |
| `WEB_AUTH_PASSWORD` | Strong private login password (**minimum 8 characters**; use a unique passphrase of 16+ characters from a password manager). |
| `LLM_PROVIDER` | `gemini` or `custom`. (Do **not** use `ollama` pointing to `localhost` — hosted mode refuses to start with localhost Ollama.) |
| `LLM_MODEL` | Exact model identifier supported by your chosen provider (must support OpenAI-style tool/function calling). |

### Provider-Specific Required Variables
- **If `LLM_PROVIDER=gemini`**:
  - `GEMINI_API_KEY` — API key from Google AI Studio.
  - `LLM_MODEL` — A current tool-capable Gemini model listed in Google AI Studio documentation.
- **If `LLM_PROVIDER=custom`** (OpenAI, xAI/Grok, Groq, OpenRouter, etc.):
  - `LLM_BASE_URL` — Provider's OpenAI-compatible base URL:
    - OpenAI: `https://api.openai.com/v1`
    - xAI / Grok: `https://api.x.ai/v1`
    - Groq: `https://api.groq.com/openai/v1`
  - `LLM_API_KEY` — Provider API key.
  - `LLM_MODEL` — A current tool-capable model ID from that provider.

### Optional Tuning & Safeguard Variables
| Variable | Default | Notes |
|---|---|---|
| `BLIZZARD_REGION` | `us` | Allowed: `us`, `eu`, `kr`, `tw`. |
| `BLIZZARD_LOCALE` | `en_US` | Locale passed to Blizzard API (`en_US`, `en_GB`, `de_DE`, etc.). |
| `LLM_MAX_TOKENS` | `700` | Caps output tokens per model call (range: `64`–`4096`). |
| `LLM_REQUEST_TIMEOUT` | `30` | Seconds before an AI provider request times out (`5`–`120`). |
| `MAX_PROMPT_CHARS` | `1000` | Rejects oversized prompts before calling the AI provider (`50`–`4000`). |
| `COMPACT_CONTEXT` | `true` | Short instructions and tool descriptions. Historical lookups become hints. Set false for standard local behavior. |
| `MAX_TOOL_RESULT_CHARS` | `3500` | Per formatted payload, 1000–8000. Standard default 8000. |
| `MAX_HISTORY_TURNS` | `4` | Number of recent conversation turns kept in context (`1`–`20`). |
| `MAX_TOOL_CALLS_PER_TURN` | `5` | Maximum Blizzard tool calls executed in one user turn (`1`–`10`). |
| `WEB_RATE_LIMIT_SECONDS` | `2` | Per-session cooldown between submissions (`0`–`60`). |
| `WEB_MAX_QUEUE_SIZE` | `10` | Maximum queued web requests (`1`–`100`). |
| `WEB_CONCURRENCY_LIMIT` | `2` | Concurrent active requests handled at once (`1`–`10`). |

---

## 3. Private Authentication Setup

In hosted mode (`HOSTED_MODE=true` or `RENDER=true`):
- LoreMasterBot **fails closed** on startup if `WEB_AUTH_USERNAME` or `WEB_AUTH_PASSWORD` is missing or if the password is under 8 characters.
- Credentials are checked server-side using constant-time `hmac.compare_digest` via Gradio's `auth` callback.
- Public Gradio sharing (`share=True`) is always disabled, `api_open=False` is set on the queue, and `show_error=False` suppresses raw tracebacks in the browser.
- API keys (`BLIZZARD_CLIENT_SECRET`, `LLM_API_KEY`, `GEMINI_API_KEY`) stay strictly on the server and are never sent to the browser.

---

## 4. Choosing an AI Provider & Preventing Unintended Charges

LoreMasterBot does **not** hardcode paid models or silently fall back to paid providers. You choose your provider in Render's environment variables.

### Potential Low-Cost / Free-Tier Providers to Evaluate
Verify current official pricing, quotas, and terms before choosing (provider free tiers change frequently):
- **Google Gemini (Google AI Studio)**: Documented free tier available with rate limits on select models via its OpenAI-compatible endpoint (`LLM_PROVIDER=gemini`).
- **Groq**: Documented free developer tier with per-minute/per-day limits on select open-weight tool-capable models via `LLM_PROVIDER=custom` (`LLM_BASE_URL=https://api.groq.com/openai/v1`).
- **OpenAI / xAI (Grok)**: Pay-as-you-go API access via `LLM_PROVIDER=custom`; convenient if you already have prepaid credits and strict hard spend caps enabled.

### Preventing Unintended API Charges (Defense in Depth)
Application-level caps (`LLM_MAX_TOKENS`, `MAX_PROMPT_CHARS`, `WEB_RATE_LIMIT_SECONDS`, `WEB_MAX_QUEUE_SIZE`) reduce per-request waste, **but in-memory counters reset on restarts and are NOT a permanent spending cap**. Always pair them with provider-side controls:
1. **Set a hard monthly spending limit / credit cap** in your AI provider's billing dashboard (or use a free-tier key with billing disabled).
2. **Enable billing email alerts** at low thresholds (e.g., $1 / $5).
3. **Use a dedicated API key** just for LoreMasterBot so you can revoke it in one click without affecting other projects.
4. **Rotate `WEB_AUTH_PASSWORD`** immediately if you suspect anyone else accessed your URL.

---

## 5. Blizzard API Credentials & Hosting Compliance Notes

- Create a client at the **Battle.net Developer Portal** (`https://develop.battle.net`) to obtain `BLIZZARD_CLIENT_ID` and `BLIZZARD_CLIENT_SECRET`.
- Blizzard's documented standard client-credentials rate limits are **36,000 requests/hour** and **100 requests/second**; LoreMasterBot also caches static documents (bounded to 500 entries / 6-hour TTL) and WoW Token prices (60-second TTL) to minimize calls.
- **Compliance note for future public hosting**: Direct automated verification of Blizzard's legal Developer API Terms of Use page was blocked in this environment. Before ever opening LoreMasterBot publicly (beyond private personal use), manually review Blizzard's current Developer API Terms of Use regarding public fan-app attribution, branding/trademark notices, non-commercial rules, and caching requirements.

---

## 6. Render Free-Tier Limits & Cold-Start Behavior

Per Render's Free Tier documentation:
- **Compute**: `0.1 CPU`, `512 MB RAM` per instance.
- **Monthly allowance**: `750` free instance hours per workspace per month (one service running continuously uses ~720–744 hours/month; sleeping services consume hours only while awake).
- **Idle spin-down**: Free web services spin down after **15 minutes** without inbound HTTP/WebSocket traffic.
- **Cold starts**: The first visit after spin-down displays Render's loading page for roughly **30–60 seconds** while the Python/Gradio server boots and authenticates with Blizzard.
- **No persistent disk**: Local filesystem changes are wiped on restart/redeploy. LoreMasterBot does not rely on persistent local storage (conversation history is session-only in memory).
- **No keep-alive pings**: Do **not** add cron pingers or background keep-alive traffic to bypass Render's sleep policy.

---

## 7. Shutting Down or Suspending the Service

To stop the hosted service immediately:
1. Open the service in the Render Dashboard.
2. Go to **Settings → Suspend Web Service** (pauses hosting while keeping configuration) or **Delete Web Service** (removes it completely).
3. Optionally revoke the dedicated AI provider API key and Blizzard client secret if you are retiring the deployment.

---

## 8. Post-Deploy Live Verification Checklist

After deploying to Render for the first time, verify these live checks (none of these could be executed during offline preparation):
1. **Startup logs**: Confirm Render logs show `LoreMasterBot web starting | mode=hosted | bind=0.0.0.0:... | auth=enabled` with zero secrets printed and `Authentication successful!` from Blizzard.
2. **Private access**: Visit your `https://<service>.onrender.com` URL from an iPad or desktop browser. Confirm the login page appears, a wrong password is rejected (`403`), and your real credentials open `LOREMASTER SEARCH`.
3. **Grounded Blizzard lookup**: Ask `"Tell me about Thunderfury"` or `"What is the current WoW Token price?"` and confirm an official Blizzard-grounded reply returns.
4. **Ambiguous query**: Search a partial term such as `"Blade"` and confirm LoreMasterBot asks for clarification instead of guessing an unintended item.
5. **Conversational & reset flow**: Send `"help"`, verify a friendly reply without errors, then click **New Search** and confirm the session clears cleanly.
6. **Cold-start recovery**: Wait 15+ minutes for Render spin-down, revisit the URL from iPad Safari, and verify the service wakes cleanly and prompts for login again.
