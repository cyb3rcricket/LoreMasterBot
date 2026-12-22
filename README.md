# LoreMasterBot
A friendly campfire companion for exploring World of Warcraft game data with official Blizzard APIs — available in both a terminal CLI (`main.py`) and an 8-bit Gradio web interface (`web.py`).

> Independent fan project — not affiliated with or endorsed by Blizzard Entertainment.

## Features
- In-character WoW companion focused on Azeroth.
- Grounded two-pass AI tool calling: factual questions require official Blizzard lookups, ambiguous multi-match searches ask for clarification rather than silently guessing, and unverified non-tool factual replies are blocked.
- **29 Blizzard Game Data API tools**:
  - Creatures and NPC records, plus creature families and types
  - Items (by name or numeric item ID), item classes, item sets, and item appearance sets
  - Quests, plus quest areas, categories, and types
  - Mounts, titles, toys, battle pets, and heirlooms
  - Achievements and achievement categories
  - Spells and abilities
  - Raids and dungeons (Journal Instances), dungeon-journal encounters (bosses), and expansions
  - Playable races, classes, and specializations
  - Professions and official skill-tier names
  - Reputation factions and reputation standings/tiers
  - Player housing decor and rooms
  - Official media metadata (icon/asset URLs) for supported entities
  - Current WoW Token price (60-second TTL cache)
- **Two interfaces**:
  - Terminal CLI (`python main.py`) with loading spinner.
  - 8bitcn-ui styled Gradio Search-to-Chat web UI (`python web.py`) with isolated per-session history, mobile/iPad responsive layout, and private password authentication for hosted mode.
- **Multi-provider OpenAI-compatible AI support**: local Ollama by default (`ollama`), Google Gemini (`gemini`), or any OpenAI-compatible endpoint (`custom`, such as OpenAI, xAI/Grok, or Groq).
- **Operational safeguards**: OAuth token auto-refresh, bounded retries on HTTP 429/502–504, bounded in-memory TTL caches, configurable prompt/token/history/concurrency/rate limits, secret redaction in logs, and fail-closed hosted authentication.

LoreMasterBot answers from official Blizzard structured Game Data only. It does **not** provide general character biographies, unofficial lore write-ups, or location guides beyond what those APIs return.

## Project Structure

```text
LoreMasterBot/
├── main.py                      # Terminal CLI entry point
├── web.py                       # Gradio web UI entry point
├── render.yaml                  # Render Free Tier Blueprint (plan: free)
├── .python-version              # Pinned Python 3.12.16 for Render
├── requirements.txt             # Runtime dependencies
├── requirements-dev.txt         # Test dependencies
├── .env.example                 # Example environment variables (no secrets)
├── docs/
│   ├── ARCHITECTURE.md          # End-to-end flow and module map
│   ├── DEPLOYMENT-RENDER.md     # Render Free Tier setup & cost controls
│   ├── TECHNICAL-GUIDE.md       # Plain-English technical & interview guide
│   ├── TESTING.md               # Automated test & mocked browser QA record
│   └── KNOWN-LIMITATIONS.md     # Free-tier, auth, grounding & compliance limits
└── src/
    ├── config.py                # Env settings, hosted validation, secret redaction
    ├── bot.py                   # Two-pass tool-calling chat loop & client setup
    ├── web.py                   # Gradio Search-to-Chat UI, auth & session state
    ├── api/
    │   └── blizzard.py          # Blizzard OAuth, search disambiguation & TTL cache
    └── tools/
        ├── schemas.py           # 29 OpenAI tool schemas
        └── handlers.py          # Tool execution & structured error/grounding text
```

## Local Setup & Running

1. Create a virtual environment and install dependencies:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

For development and running tests:

```bash
python -m pip install -r requirements-dev.txt
```

2. Copy `.env.example` to `.env` and fill in your Blizzard credentials (and AI provider settings). For the default local Ollama setup:

```bash
ollama serve
ollama pull llama3.1:8b
```

```env
BLIZZARD_CLIENT_ID=your_client_id_here
BLIZZARD_CLIENT_SECRET=your_client_secret_here
LLM_PROVIDER=ollama
LLM_MODEL=llama3.1:8b
LLM_BASE_URL=http://localhost:11434/v1
```

3. Run either interface:

```bash
# Terminal CLI
python main.py

# Local Web UI (binds 127.0.0.1:7860)
python web.py
```

## How to Use
Ask naturally about official World of Warcraft entities:
- "Tell me about the Human race"
- "Who is Professor Putricide?"
- "What is item 19019?" / "Tell me about Thunderfury"
- "Tell me about the mount Invincible"
- "Tell me the story of Karazhan"
- "What is the current WoW Token price?"
- "help" / "What can you do?"

In the CLI, type `quit` to exit. In the web UI, click **New Search** to clear your session and start a new conversation.

## AI Providers

Set `LLM_PROVIDER` in `.env` (or Render environment variables):

- **`ollama`** — Local/private desktop default (`http://localhost:11434/v1`). Not allowed on `localhost` in hosted mode.
- **`gemini`** — Google Gemini via its OpenAI-compatible endpoint (`GEMINI_API_KEY` + `LLM_MODEL`).
- **`custom`** — Any OpenAI-compatible endpoint (`LLM_BASE_URL` + `LLM_API_KEY` + `LLM_MODEL`), such as OpenAI, xAI/Grok, or Groq.

Unused provider keys can be left blank. Never commit `.env` or real API keys.

## Hosted Deployment (Render Free Tier)

LoreMasterBot includes a ready-to-review `render.yaml` Blueprint and fail-closed `HOSTED_MODE=true` support (`0.0.0.0:$PORT`, mandatory `WEB_AUTH_USERNAME` / `WEB_AUTH_PASSWORD`, `share=False`, bounded queue/concurrency, and resource caps).

See **[docs/DEPLOYMENT-RENDER.md](docs/DEPLOYMENT-RENDER.md)** for full setup, provider options, spending-cap safeguards, and post-deploy verification steps.

## Documentation & Tests

- **Architecture**: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **Plain-English Technical Guide**: [docs/TECHNICAL-GUIDE.md](docs/TECHNICAL-GUIDE.md)
- **Testing & QA Record**: [docs/TESTING.md](docs/TESTING.md)
- **Known Limitations**: [docs/KNOWN-LIMITATIONS.md](docs/KNOWN-LIMITATIONS.md)

Run the offline automated test suite (no live API keys needed):

```bash
python -m pytest -q
```

## Security Notes
- Keep Blizzard, AI provider, and web auth credentials in `.env` locally or in Render's Environment dashboard — never in source files or `render.yaml`.
- Hosted mode fails closed if `WEB_AUTH_USERNAME` or `WEB_AUTH_PASSWORD` is missing (or password < 8 characters) or if `ollama` points to `localhost`.
- Error logs scrub configured secrets and bearer/API-key patterns before printing.
