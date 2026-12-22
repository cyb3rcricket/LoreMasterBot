# Known Limitations & Operational Boundaries

This document transparently lists what LoreMasterBot **cannot** guarantee and what separates private personal hosting from a future public portfolio demo.

---

## 1. Render Free Tier Constraints

- **15-minute idle spin-down & cold starts**: Free Render web services sleep after 15 minutes without traffic and take roughly 30–60 seconds to wake on the next visit. Do not add artificial keep-alive pingers to circumvent sleep policies.
- **Small resource envelope**: `0.1 CPU` and `512 MB RAM` per instance. Static caches are bounded (`500` entries / 6h TTL) and web concurrency is capped (`2` concurrent requests, queue size `10`), so heavy multi-user traffic would exhaust memory or queue slots.
- **Ephemeral filesystem**: Restarts/redeploys wipe local disk and in-memory state (caches, rate-limit timers, active Gradio sessions).

---

## 2. Authentication & Access Control Limitations

- **Single shared credential**: Hosted private mode uses Gradio's built-in `auth` callback with one `WEB_AUTH_USERNAME` / `WEB_AUTH_PASSWORD` pair compared via constant-time `hmac.compare_digest`. There are no per-user accounts, MFA/SSO, password-reset workflows, or login brute-force lockouts built into the app.
- **Gradio login feedback**: In Gradio `6.34.0`, rejected login attempts return HTTP `403` and stay on the login screen cleanly, though the default login card may not display a prominent custom error banner.
- **Not suitable for unauthenticated public access**: Exposing the service publicly without an external reverse proxy/WAF, per-IP/per-user rate limiting, strict quota accounting, and legal review could allow abuse of your AI provider and Blizzard API keys.

---

## 3. AI Model & Factual Grounding Boundaries

- **Tool-capable model required**: LoreMasterBot relies on OpenAI-style function/tool calling (`tool_choice="required"` for factual queries). Models that do not support tool calling cannot perform official Blizzard lookups and will trigger the friendly fallback error.
- **Reduced—not eliminated—hallucination risk**: Enforcing tool calls, blocking unverified non-tool responses, requiring clarification when multiple distinct entity IDs match (including duplicate exact names), and returning deterministic application-controlled responses when every lookup fails dramatically reduce invented lore. However, when official data IS returned and summarized by the second model pass, an LLM can still occasionally misread, omit, or embellish sparse fields.
- **No story/novel biographies**: Blizzard's official Game Data API stores structured in-game entities (items, quests, encounters, spells, factions, races, classes, professions), not narrative lore biographies.

---

## 4. Cost Control Limitations

- In-memory request throttling (`WEB_RATE_LIMIT_SECONDS`), prompt caps (`MAX_PROMPT_CHARS`), history trimming (`MAX_HISTORY_TURNS`), and output token caps (`LLM_MAX_TOKENS`) reduce per-session cost, **but they reset on every restart and cannot act as a hard financial ceiling**.
- Always configure **provider-side hard spending limits / prepaid caps / billing alerts** in your AI provider dashboard.

---

## 5. Unresolved Blizzard API Compliance Items (For Future Public Hosting)

- Direct automated retrieval of Blizzard's legal Developer API Terms of Use page was blocked during this audit.
- Before opening LoreMasterBot as a **public** portfolio demo (beyond private personal use), manually verify Blizzard's current Developer API Terms of Use regarding:
  - Required fan-project attribution and Blizzard trademark disclaimers
  - Non-commercial / portfolio-demo eligibility
  - Permitted caching durations and regional data rules
  - Prohibitions against automated scraping or unofficial sources (LoreMasterBot already uses official Blizzard Game Data APIs only).
