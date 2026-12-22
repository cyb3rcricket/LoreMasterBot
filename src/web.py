# Gradio 8bitcn-ui Search-to-Chat front-end for LoreMasterBot.
#
# Presents a classic search engine landing page styled with the 8bitcn-ui
# design system ("Press Start 2P" pixel typography, stepped 8-bit borders,
# hard offset shadows, and a Dark Azeroth Campfire palette). Submitting a
# query transitions the view into an in-character RPG Quest Log chat.
import hmac
import html
import random
import sys
import time

import gradio as gr

from src import config as app_config
from src.bot import initialize_bot, process_user_turn
from src.config import llm_provider_label

STARTER_QUERIES = (
    "Tell me about the mount Invincible",
    "Who is Professor Putricide?",
    "Tell me about Thunderfury",
    "Tell me the story of Karazhan",
    "What is the current WoW Token price?",
    "Tell me about the Human race",
)

HOSTED_AUTH_MESSAGE = (
    "LoreMasterBot Private Access — Enter your credentials to consult the Azeroth Archives."
)

# 8bitcn-ui inspired Dark Azeroth Campfire CSS theme.
# Uses "Press Start 2P" for headings/buttons/badges, monospace for readable
# multi-paragraph lore replies, 4px solid pixel borders, zero border radius,
# stepped hard offset shadows, and responsive mobile/tablet ergonomics.
EIGHTBIT_CAMPFIRE_CSS = """
@import url('https://fonts.googleapis.com/css2?family=Press+Start+2P&family=VT323&family=JetBrains+Mono:wght@400;600&display=swap');

:root {
    --eightbit-bg: #0d0b14;
    --eightbit-surface: #171326;
    --eightbit-surface-alt: #211b36;
    --eightbit-text: #f6ead4;
    --eightbit-muted: #d4c5a9;
    --eightbit-gold: #f59e0b;
    --eightbit-gold-bright: #fbbf24;
    --eightbit-ember: #ea580c;
    --eightbit-error-bg: #2b131b;
    --eightbit-error-border: #f87171;
    --eightbit-border: #000000;
    --eightbit-pixel-ring: #fbbf24;
    --font-pixel: 'Press Start 2P', 'Courier New', monospace;
    --font-lore: 'JetBrains Mono', 'VT323', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

*, *::before, *::after {
    box-sizing: border-box;
}

html, body, .gradio-container {
    background-color: var(--eightbit-bg) !important;
    background-image:
        radial-gradient(circle at 50% 18%, rgba(245, 158, 11, 0.14) 0%, transparent 55%),
        linear-gradient(180deg, #0d0b14 0%, #120f1d 100%) !important;
    color: var(--eightbit-text) !important;
    font-family: var(--font-lore) !important;
    min-height: 100vh;
    max-width: 100% !important;
    overflow-x: hidden;
    --body-background-fill: #0d0b14;
    --body-text-color: #f6ead4;
    --body-text-color-subdued: #d4c5a9;
    --background-fill-primary: #171326;
    --background-fill-secondary: #211b36;
    --block-background-fill: #171326;
    --block-border-color: #f59e0b;
    --block-label-background-fill: #211b36;
    --block-label-text-color: #fbbf24;
    --block-title-text-color: #fbbf24;
    --input-background-fill: #09070e;
    --input-border-color: #f59e0b;
    --neutral-50: #171326;
    --neutral-100: #1d1830;
    --neutral-200: #2a2342;
    --neutral-700: #e5d8bf;
    --neutral-800: #f6ead4;
    --neutral-900: #fff6e5;
}

/* Remove rounded corners everywhere to enforce 8bitcn-ui stepped pixel geometry */
.gradio-container *,
.gradio-container input,
.gradio-container textarea,
.gradio-container button {
    border-radius: 0px !important;
}

/* Keep Gradio's built-in login form readable and on-theme */
.gradio-container .auth-form,
.gradio-container form.login,
.gradio-container .login-container {
    background: var(--eightbit-surface) !important;
    color: var(--eightbit-text) !important;
    border: 4px solid var(--eightbit-gold) !important;
    box-shadow:
        0 0 0 4px var(--eightbit-border),
        8px 8px 0 4px var(--eightbit-border) !important;
}

/* Keep Gradio form/block/label wrappers opaque dark campfire surface */
.gradio-container .form,
#search-input-box,
#search-input-box > *,
#search-input-box label,
#search-input-box .container,
#search-input-box .input-container,
#chat-input-box,
#chat-input-box > *,
#chat-input-box label,
#chat-input-box .container,
#chat-input-box .input-container {
    background: var(--eightbit-surface) !important;
    background-color: var(--eightbit-surface) !important;
    border: none !important;
    box-shadow: none !important;
    padding: 0 !important;
}

#search-notice,
#chat-notice {
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    padding: 0 !important;
}

/* Search landing hero layout */
#search-view-container {
    width: 100%;
    max-width: 780px;
    margin: 5vh auto 1.5rem auto;
    padding: 2rem 1.75rem;
    background: var(--eightbit-surface);
    border: 4px solid var(--eightbit-gold);
    box-shadow:
        0 0 0 4px var(--eightbit-border),
        8px 8px 0 4px var(--eightbit-border);
}

.eightbit-logo-box {
    text-align: center;
    margin-bottom: 1.4rem;
}

.eightbit-title {
    font-family: var(--font-pixel) !important;
    font-size: clamp(1.1rem, 2.8vw, 1.95rem);
    line-height: 1.5;
    color: var(--eightbit-gold-bright);
    text-shadow: 4px 4px 0px var(--eightbit-border);
    margin: 0 0 0.75rem 0;
    letter-spacing: 1px;
    overflow-wrap: break-word;
}

.eightbit-subtitle {
    font-family: var(--font-lore) !important;
    font-size: 1rem;
    line-height: 1.5;
    color: var(--eightbit-muted);
    margin: 0 0 1rem 0;
}

.eightbit-badge-row {
    display: flex;
    justify-content: center;
    gap: 0.65rem;
    flex-wrap: wrap;
    margin-top: 0.5rem;
}

.eightbit-badge {
    display: inline-block;
    font-family: var(--font-pixel) !important;
    font-size: 0.62rem;
    line-height: 1.45;
    padding: 0.4rem 0.65rem;
    background: var(--eightbit-surface-alt);
    color: var(--eightbit-gold-bright);
    border: 2px solid var(--eightbit-gold);
    box-shadow: 3px 3px 0px 0px var(--eightbit-border);
    text-transform: uppercase;
    max-width: 100%;
    overflow-wrap: anywhere;
}

/* Accessible labels and inputs */
#search-input-box label,
#chat-input-box label {
    background: transparent !important;
}

#search-input-box label span,
#chat-input-box label span {
    font-family: var(--font-pixel) !important;
    font-size: 0.7rem !important;
    color: var(--eightbit-gold-bright) !important;
    background: transparent !important;
    text-transform: uppercase;
    display: inline-block;
    margin-bottom: 0.35rem;
}

#search-input-box textarea,
#search-input-box input,
#chat-input-box textarea,
#chat-input-box input {
    font-family: var(--font-lore) !important;
    font-size: 1rem !important;
    line-height: 1.5 !important;
    min-height: 48px !important;
    padding: 0.75rem 1rem !important;
    background-color: #09070e !important;
    color: var(--eightbit-text) !important;
    border: 3px solid var(--eightbit-gold) !important;
    box-shadow: 4px 4px 0px 0px var(--eightbit-border) !important;
}

#search-input-box textarea::placeholder,
#search-input-box input::placeholder,
#chat-input-box textarea::placeholder,
#chat-input-box input::placeholder {
    color: #b5a68c !important;
    opacity: 1 !important;
}

@media (pointer: coarse) {
    #search-input-box textarea,
    #search-input-box input,
    #chat-input-box textarea,
    #chat-input-box input,
    .eightbit-btn,
    .eightbit-chip-btn {
        min-height: 50px !important;
    }
}

/* High-contrast focus states */
.gradio-container input:focus-visible,
.gradio-container textarea:focus-visible,
.gradio-container button:focus-visible,
.gradio-container a:focus-visible {
    outline: 3px solid var(--eightbit-gold-bright) !important;
    outline-offset: 2px !important;
}

/* 8bitcn-ui pixel buttons */
.eightbit-btn {
    font-family: var(--font-pixel) !important;
    font-size: 0.72rem !important;
    line-height: 1.4 !important;
    min-height: 48px !important;
    padding: 0.75rem 1rem !important;
    border: 3px solid var(--eightbit-border) !important;
    box-shadow: 4px 4px 0px 0px var(--eightbit-border) !important;
    text-transform: uppercase;
    cursor: pointer;
    transition: transform 0.06s ease, box-shadow 0.06s ease !important;
}

.eightbit-btn-primary {
    background: var(--eightbit-gold) !important;
    color: #120d05 !important;
    border-color: var(--eightbit-gold-bright) !important;
}

.eightbit-btn-secondary {
    background: var(--eightbit-surface-alt) !important;
    color: var(--eightbit-text) !important;
    border-color: var(--eightbit-gold) !important;
}

.eightbit-btn:hover {
    filter: brightness(1.08);
}

.eightbit-btn:active {
    transform: translate(2px, 2px) !important;
    box-shadow: 2px 2px 0px 0px var(--eightbit-border) !important;
}

/* Status and validation notice banner */
.eightbit-notice {
    margin: 0.5rem 0;
    padding: 0.65rem 0.85rem;
    font-family: var(--font-lore) !important;
    font-size: 0.92rem;
    line-height: 1.45;
    color: var(--eightbit-text);
    background: var(--eightbit-surface-alt);
    border: 2px solid var(--eightbit-gold);
}

.eightbit-notice-error {
    background: var(--eightbit-error-bg);
    border-color: var(--eightbit-error-border);
    color: #fee2e2;
}

/* Starter query chips */
.eightbit-chips-heading {
    font-family: var(--font-pixel) !important;
    font-size: 0.66rem;
    color: var(--eightbit-muted);
    text-align: center;
    text-transform: uppercase;
    margin: 1.25rem 0 0.5rem 0;
}

.eightbit-chip-btn {
    font-family: var(--font-lore) !important;
    font-size: 0.92rem !important;
    line-height: 1.35 !important;
    min-height: 44px !important;
    padding: 0.55rem 0.75rem !important;
    background: #120e1e !important;
    color: var(--eightbit-text) !important;
    border: 2px solid #655485 !important;
    box-shadow: 3px 3px 0px 0px var(--eightbit-border) !important;
    white-space: normal !important;
    text-align: left !important;
}

.eightbit-chip-btn:hover {
    border-color: var(--eightbit-gold) !important;
    color: var(--eightbit-gold-bright) !important;
}

/* Chat Quest Log view */
#chat-view-container {
    width: 100%;
    max-width: 920px;
    margin: 1.5vh auto 1.25rem auto;
    padding: 1.25rem;
    background: var(--eightbit-surface);
    border: 4px solid var(--eightbit-gold);
    box-shadow:
        0 0 0 4px var(--eightbit-border),
        8px 8px 0 4px var(--eightbit-border);
}

.eightbit-chat-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 0.75rem;
    padding-bottom: 0.75rem;
    border-bottom: 3px solid var(--eightbit-gold);
    margin-bottom: 0.75rem;
}

.eightbit-chat-header-title {
    font-family: var(--font-pixel) !important;
    font-size: clamp(0.78rem, 2vw, 0.95rem);
    line-height: 1.5;
    color: var(--eightbit-gold-bright);
    text-shadow: 2px 2px 0px var(--eightbit-border);
    margin: 0;
}

#eightbit-chatbot {
    background: #0b0912 !important;
    border: 3px solid var(--eightbit-gold) !important;
    box-shadow: inset 0 0 0 2px var(--eightbit-border) !important;
    font-family: var(--font-lore) !important;
    font-size: 1rem !important;
    line-height: 1.6 !important;
}

#eightbit-chatbot > label,
#eightbit-chatbot .label-wrap {
    background: var(--eightbit-surface-alt) !important;
    color: var(--eightbit-gold-bright) !important;
    border-bottom: 2px solid var(--eightbit-gold) !important;
}

#eightbit-chatbot .message.bot,
#eightbit-chatbot [data-testid="bot"] {
    background: #1b162d !important;
    color: var(--eightbit-text) !important;
    border: 2px solid #52436e !important;
}

#eightbit-chatbot .message.user,
#eightbit-chatbot [data-testid="user"] {
    background: #2b2144 !important;
    color: #fff6e5 !important;
    border: 2px solid var(--eightbit-gold) !important;
}

#eightbit-chatbot p,
#eightbit-chatbot li,
#eightbit-chatbot span,
#eightbit-chatbot a,
#eightbit-chatbot code {
    color: inherit !important;
    overflow-wrap: anywhere !important;
    word-break: break-word !important;
}

#eightbit-chatbot code {
    background: #0d0b14 !important;
    color: var(--eightbit-gold-bright) !important;
    padding: 0.1rem 0.3rem;
}

#eightbit-chatbot pre {
    max-width: 100% !important;
    overflow-x: auto !important;
    background: #0d0b14 !important;
    border: 1px solid #52436e !important;
}

/* Unofficial fan-project disclosure footer */
.eightbit-footer-note {
    max-width: 920px;
    margin: 0.75rem auto 1.25rem auto;
    padding: 0 0.75rem;
    text-align: center;
    font-family: var(--font-lore) !important;
    font-size: 0.82rem;
    line-height: 1.5;
    color: var(--eightbit-muted);
}

/* Mobile adjustments (390px and narrow viewports) */
@media (max-width: 640px) {
    .gradio-container {
        padding-left: 0.5rem !important;
        padding-right: 0.5rem !important;
    }

    #search-view-container {
        margin: 0.75rem auto 1rem auto;
        padding: 1.15rem 0.9rem;
        box-shadow:
            0 0 0 3px var(--eightbit-border),
            5px 5px 0 3px var(--eightbit-border);
    }

    #chat-view-container {
        margin: 0.5rem auto 0.75rem auto;
        padding: 0.85rem 0.75rem;
        box-shadow:
            0 0 0 3px var(--eightbit-border),
            5px 5px 0 3px var(--eightbit-border);
    }

    .eightbit-btn {
        font-size: 0.66rem !important;
        padding: 0.7rem 0.75rem !important;
        width: 100%;
    }

    .eightbit-chip-row,
    .eightbit-action-row,
    .eightbit-chat-input-row {
        flex-direction: column !important;
        gap: 0.5rem !important;
    }

    #eightbit-chatbot {
        height: 55vh !important;
        min-height: 300px !important;
    }
}

/* Tablet portrait and landscape (iPad 768px - 1024px) */
@media (min-width: 641px) and (max-width: 1024px) {
    #search-view-container {
        margin: 3vh auto 1.25rem auto;
        padding: 1.75rem 1.4rem;
    }

    #chat-view-container {
        margin: 1.25rem auto;
        padding: 1.1rem;
    }
}

@media (prefers-reduced-motion: reduce) {
    .eightbit-btn {
        transition: none !important;
    }
    .eightbit-btn:active {
        transform: none !important;
    }
}
"""

# Client-side setup for search input attributes & IME-safe Enter handling.
EIGHTBIT_CLIENT_JS = """
() => {
    const configureInputs = () => {
        const searchContainer = document.getElementById('search-input-box');
        if (searchContainer) {
            const searchField = searchContainer.querySelector('textarea, input');
            if (searchField && !searchField.dataset.eightbitConfigured) {
                searchField.setAttribute('autocorrect', 'off');
                searchField.setAttribute('autocapitalize', 'off');
                searchField.setAttribute('spellcheck', 'false');
                searchField.setAttribute('enterkeyhint', 'search');
                searchField.dataset.eightbitConfigured = 'true';
            }
        }

        const allFields = document.querySelectorAll('#search-input-box textarea, #search-input-box input, #chat-input-box textarea, #chat-input-box input');
        allFields.forEach((field) => {
            if (field.dataset.imeSafeBound) return;
            field.addEventListener('keydown', (event) => {
                if (event.key === 'Enter' && !event.shiftKey) {
                    if (event.isComposing || event.keyCode === 229) {
                        event.stopImmediatePropagation();
                        event.preventDefault();
                    }
                }
            }, true);
            field.dataset.imeSafeBound = 'true';
        });
    };

    configureInputs();
    const observer = new MutationObserver(() => configureInputs());
    observer.observe(document.body, { childList: true, subtree: true });
}
"""


def _normalize_chatbot_messages(chat_messages):
    """Ensure Chatbot history items are clean {'role': ..., 'content': str} dicts."""
    normalized = []
    for item in list(chat_messages or []):
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content", "")
        if isinstance(content, list):
            parts = []
            for block in content:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    parts.append(block["text"])
                elif isinstance(block, str):
                    parts.append(block)
            content = "\n".join(parts)
        elif content is None:
            content = ""
        else:
            content = str(content)
        if role in ("user", "assistant"):
            normalized.append({"role": role, "content": content})
    return normalized


def _notice_html(message="", is_error=False):
    """Render an accessible live-region notice, or empty string when clear."""
    if not message:
        return ""
    css_class = "eightbit-notice eightbit-notice-error" if is_error else "eightbit-notice"
    return f'<div class="{css_class}" role="status" aria-live="polite">{html.escape(message)}</div>'


def _provider_status_html():
    """Render an escaped 8bitcn-ui status badge showing the active AI provider and model."""
    provider = html.escape(str(llm_provider_label()))
    model = html.escape(str(app_config.LLM_MODEL or "default"))
    region = html.escape(str(app_config.BLIZZARD_REGION or "us").upper())
    return (
        '<div class="eightbit-badge-row">'
        f'<span class="eightbit-badge">Realm: Azeroth ({region})</span>'
        f'<span class="eightbit-badge">Oracle: {provider} / {model}</span>'
        "</div>"
    )


def _footer_disclosure_html():
    """Render a concise fan-project and session-privacy notice."""
    return (
        '<footer class="eightbit-footer-note">'
        "Independent World of Warcraft fan project (not affiliated with Blizzard Entertainment). "
        "Structured game data comes from the official Blizzard Game Data API; replies are AI-generated. "
        "Conversations stay in your active session and are not permanently stored."
        "</footer>"
    )


def make_auth_verifier(expected_username, expected_password):
    """Return a constant-time Gradio auth callable using hmac.compare_digest."""
    user_bytes = expected_username.encode("utf-8")
    pass_bytes = expected_password.encode("utf-8")

    def verify(username, password):
        if not isinstance(username, str) or not isinstance(password, str):
            return False
        user_ok = hmac.compare_digest(username.encode("utf-8"), user_bytes)
        pass_ok = hmac.compare_digest(password.encode("utf-8"), pass_bytes)
        return bool(user_ok and pass_ok)

    return verify


def resolve_web_auth():
    """Return a Gradio auth callable when required/configured, or None for local dev.

    Hosted mode fails closed (raises ValueError) if credentials are missing or too short.
    Local mode fails closed if only one of username/password is configured.
    """
    hosted_err = app_config.hosted_web_config_error()
    if hosted_err:
        raise ValueError(hosted_err)

    username = app_config.WEB_AUTH_USERNAME
    password = app_config.WEB_AUTH_PASSWORD
    if username and password:
        return make_auth_verifier(username, password)
    if username or password:
        raise ValueError(
            "Partial web authentication configuration detected. "
            "Set both WEB_AUTH_USERNAME and WEB_AUTH_PASSWORD, or leave both unset for local-only use."
        )
    return None


def _check_session_throttle(last_request_ts):
    """Enforce per-session cooldown; return (allowed, error_message, now_ts)."""
    now = time.monotonic()
    cooldown = app_config.WEB_RATE_LIMIT_SECONDS
    if cooldown > 0 and last_request_ts and (now - last_request_ts) < cooldown:
        remaining = max(1, int(cooldown - (now - last_request_ts) + 0.99))
        return (
            False,
            f"Please wait {remaining}s before sending another question.",
            last_request_ts,
        )
    return True, "", now


def start_search_chat(query, chat_messages, llm_history):
    """Handle submission from the search landing page and transition to chat view.

    If the query is blank, stays on the search landing page without calling the LLM.
    """
    cleaned_query = (query or "").strip()
    current_messages = _normalize_chatbot_messages(chat_messages)
    current_llm_history = list(llm_history or [])

    if not cleaned_query:
        return (
            gr.update(visible=True),
            gr.update(visible=False),
            current_messages,
            current_llm_history,
            "",
            "",
        )

    reply, updated_llm_history = process_user_turn(
        cleaned_query,
        conversation_history=current_llm_history,
        use_spinner=False,
    )
    current_messages.append({"role": "user", "content": cleaned_query})
    current_messages.append({"role": "assistant", "content": reply})

    return (
        gr.update(visible=False),
        gr.update(visible=True),
        current_messages,
        updated_llm_history,
        "",
        "",
    )


def start_random_lore_quest(chat_messages, llm_history):
    """Pick a random starter lore query and begin a chat session immediately."""
    chosen_query = random.choice(STARTER_QUERIES)
    return start_search_chat(chosen_query, chat_messages, llm_history)


def send_chat_message(user_message, chat_messages, llm_history):
    """Send a follow-up message inside the active chat view."""
    cleaned_message = (user_message or "").strip()
    current_messages = _normalize_chatbot_messages(chat_messages)
    current_llm_history = list(llm_history or [])

    if not cleaned_message:
        return current_messages, current_llm_history, ""

    reply, updated_llm_history = process_user_turn(
        cleaned_message,
        conversation_history=current_llm_history,
        use_spinner=False,
    )
    current_messages.append({"role": "user", "content": cleaned_message})
    current_messages.append({"role": "assistant", "content": reply})

    return current_messages, updated_llm_history, ""


def reset_to_search():
    """Clear the current session conversation and return to the search landing view."""
    return (
        gr.update(visible=True),
        gr.update(visible=False),
        [],
        [],
        "",
        "",
    )


def _ui_start_search_chat(query, chat_messages, llm_history, last_request_ts):
    """Gradio event wrapper adding input validation, notice banners, and per-session throttling."""
    cleaned_query = (query or "").strip()
    current_messages = _normalize_chatbot_messages(chat_messages)
    current_llm_history = list(llm_history or [])

    if not cleaned_query:
        return (
            gr.update(visible=True),
            gr.update(visible=False),
            current_messages,
            current_llm_history,
            "",
            "",
            _notice_html("Enter a World of Warcraft topic, item, boss, quest, or spell to search.", is_error=True),
            "",
            last_request_ts,
        )

    if len(cleaned_query) > app_config.MAX_PROMPT_CHARS:
        return (
            gr.update(visible=True),
            gr.update(visible=False),
            current_messages,
            current_llm_history,
            query,
            "",
            _notice_html(
                f"Question is too long ({len(cleaned_query)} chars). Please stay under {app_config.MAX_PROMPT_CHARS} characters.",
                is_error=True,
            ),
            "",
            last_request_ts,
        )

    allowed, throttle_msg, next_ts = _check_session_throttle(last_request_ts)
    if not allowed:
        return (
            gr.update(visible=True),
            gr.update(visible=False),
            current_messages,
            current_llm_history,
            query,
            "",
            _notice_html(throttle_msg, is_error=True),
            "",
            last_request_ts,
        )

    search_vis, chat_vis, updated_msgs, updated_hist, search_val, chat_val = start_search_chat(
        cleaned_query,
        current_messages,
        current_llm_history,
    )
    return (
        search_vis,
        chat_vis,
        updated_msgs,
        updated_hist,
        search_val,
        chat_val,
        "",
        "",
        next_ts,
    )


def _ui_start_random_lore_quest(chat_messages, llm_history, last_request_ts):
    chosen_query = random.choice(STARTER_QUERIES)
    return _ui_start_search_chat(chosen_query, chat_messages, llm_history, last_request_ts)


def _ui_send_chat_message(user_message, chat_messages, llm_history, last_request_ts):
    cleaned_message = (user_message or "").strip()
    current_messages = _normalize_chatbot_messages(chat_messages)
    current_llm_history = list(llm_history or [])

    if not cleaned_message:
        return (
            current_messages,
            current_llm_history,
            "",
            _notice_html("Type a follow-up question before sending.", is_error=True),
            last_request_ts,
        )

    if len(cleaned_message) > app_config.MAX_PROMPT_CHARS:
        return (
            current_messages,
            current_llm_history,
            user_message,
            _notice_html(
                f"Message is too long ({len(cleaned_message)} chars). Please stay under {app_config.MAX_PROMPT_CHARS} characters.",
                is_error=True,
            ),
            last_request_ts,
        )

    allowed, throttle_msg, next_ts = _check_session_throttle(last_request_ts)
    if not allowed:
        return (
            current_messages,
            current_llm_history,
            user_message,
            _notice_html(throttle_msg, is_error=True),
            last_request_ts,
        )

    updated_msgs, updated_hist, cleared_input = send_chat_message(
        cleaned_message,
        current_messages,
        current_llm_history,
    )
    return updated_msgs, updated_hist, cleared_input, "", next_ts


def _ui_reset_to_search():
    search_vis, chat_vis, msgs, hist, search_val, chat_val = reset_to_search()
    return search_vis, chat_vis, msgs, hist, search_val, chat_val, "", "", 0.0


def create_web_app():
    """Construct and return the Gradio Blocks Search-to-Chat application.

    Does not contact Blizzard or any LLM at build time.
    """
    with gr.Blocks(title="LoreMaster Search — 8-Bit Azeroth Archive") as app:
        llm_history_state = gr.State([])
        last_request_ts_state = gr.State(0.0)

        # ====================================================================
        # VIEW 1: Classic Search Engine Landing Page (8bitcn-ui styled)
        # ====================================================================
        with gr.Column(visible=True, elem_id="search-view-container") as search_view:
            gr.HTML(
                '<div class="eightbit-logo-box">'
                '<h1 class="eightbit-title">🔥 LOREMASTER SEARCH</h1>'
                '<p class="eightbit-subtitle">'
                "Search the official chronicles of Azeroth to begin your campfire chat"
                "</p>"
                f"{_provider_status_html()}"
                "</div>"
            )

            search_notice = gr.HTML("", elem_id="search-notice")

            search_input = gr.Textbox(
                label="Search the Scrolls of Azeroth",
                placeholder="Ask about a mount, item, boss, quest, faction, or spell...",
                lines=1,
                max_lines=1,
                max_length=app_config.MAX_PROMPT_CHARS,
                elem_id="search-input-box",
            )

            with gr.Row(elem_classes=["eightbit-action-row"]):
                search_btn = gr.Button(
                    "🔍 Search Azeroth",
                    variant="primary",
                    elem_classes=["eightbit-btn", "eightbit-btn-primary"],
                )
                lucky_btn = gr.Button(
                    "🎲 Random Lore Quest",
                    variant="secondary",
                    elem_classes=["eightbit-btn", "eightbit-btn-secondary"],
                )

            gr.HTML('<div class="eightbit-chips-heading">⚡ Popular Lore Searches</div>')

            chip_buttons = []
            for row_start in range(0, len(STARTER_QUERIES), 2):
                with gr.Row(elem_classes=["eightbit-chip-row"]):
                    for sample_query in STARTER_QUERIES[row_start : row_start + 2]:
                        chip_btn = gr.Button(
                            sample_query,
                            elem_classes=["eightbit-chip-btn"],
                        )
                        chip_buttons.append((chip_btn, sample_query))

        # ====================================================================
        # VIEW 2: Full Chat Quest Log View (transitions in on search)
        # ====================================================================
        with gr.Column(visible=False, elem_id="chat-view-container") as chat_view:
            with gr.Row(elem_classes=["eightbit-chat-header"]):
                gr.HTML(
                    "<div>"
                    '<h2 class="eightbit-chat-header-title">🔥 LOREMASTER CAMPFIRE LOG</h2>'
                    f"{_provider_status_html()}"
                    "</div>"
                )
                new_search_btn = gr.Button(
                    "⬅ New Search",
                    elem_classes=["eightbit-btn", "eightbit-btn-secondary"],
                )

            chat_notice = gr.HTML("", elem_id="chat-notice")

            chatbot = gr.Chatbot(
                label="Campfire Chronicle",
                height=460,
                elem_id="eightbit-chatbot",
                placeholder="The campfire crackles warmly. Ask a question to consult the ancient scrolls...",
                sanitize_html=True,
                render_markdown=True,
                allow_file_downloads=False,
                autoscroll=True,
                buttons=["copy"],
            )

            with gr.Row(elem_classes=["eightbit-chat-input-row"]):
                chat_input = gr.Textbox(
                    label="Continue Your Inquiry",
                    placeholder="Ask a follow-up question by the campfire...",
                    lines=1,
                    max_lines=3,
                    max_length=app_config.MAX_PROMPT_CHARS,
                    scale=4,
                    elem_id="chat-input-box",
                )
                send_btn = gr.Button(
                    "⚔️ Send",
                    variant="primary",
                    scale=1,
                    elem_classes=["eightbit-btn", "eightbit-btn-primary"],
                )

        gr.HTML(_footer_disclosure_html())

        # Wire search box Enter & Search button -> transition to chat view
        search_outputs = [
            search_view,
            chat_view,
            chatbot,
            llm_history_state,
            search_input,
            chat_input,
            search_notice,
            chat_notice,
            last_request_ts_state,
        ]

        search_input.submit(
            fn=_ui_start_search_chat,
            inputs=[search_input, chatbot, llm_history_state, last_request_ts_state],
            outputs=search_outputs,
            show_progress="minimal",
        )
        search_btn.click(
            fn=_ui_start_search_chat,
            inputs=[search_input, chatbot, llm_history_state, last_request_ts_state],
            outputs=search_outputs,
            show_progress="minimal",
        )
        lucky_btn.click(
            fn=_ui_start_random_lore_quest,
            inputs=[chatbot, llm_history_state, last_request_ts_state],
            outputs=search_outputs,
            show_progress="minimal",
        )

        # Wire starter query chips -> start chat directly with that query
        for chip_btn, sample_query in chip_buttons:
            chip_btn.click(
                fn=lambda msgs, hist, ts, q=sample_query: _ui_start_search_chat(q, msgs, hist, ts),
                inputs=[chatbot, llm_history_state, last_request_ts_state],
                outputs=search_outputs,
                show_progress="minimal",
            )

        # Wire follow-up chat input & Send button
        chat_outputs = [chatbot, llm_history_state, chat_input, chat_notice, last_request_ts_state]
        chat_input.submit(
            fn=_ui_send_chat_message,
            inputs=[chat_input, chatbot, llm_history_state, last_request_ts_state],
            outputs=chat_outputs,
            show_progress="minimal",
        )
        send_btn.click(
            fn=_ui_send_chat_message,
            inputs=[chat_input, chatbot, llm_history_state, last_request_ts_state],
            outputs=chat_outputs,
            show_progress="minimal",
        )

        # Wire New Search button -> reset state and return to search landing view
        new_search_btn.click(
            fn=_ui_reset_to_search,
            inputs=[],
            outputs=search_outputs,
            show_progress="hidden",
        )

        app.load(fn=None, js=EIGHTBIT_CLIENT_JS)

    return app


def _log_startup_diagnostics(server_name, server_port, auth_enabled):
    """Print concise, secret-free startup diagnostics for local or hosted logs."""
    mode = "hosted" if app_config.HOSTED_MODE else "local"
    print(
        f"LoreMasterBot web starting | mode={mode} | bind={server_name}:{server_port} "
        f"| provider={llm_provider_label()}/{app_config.LLM_MODEL or 'unset'} "
        f"| region={app_config.BLIZZARD_REGION} | auth={'enabled' if auth_enabled else 'disabled'} "
        f"| queue_max={app_config.WEB_MAX_QUEUE_SIZE} | concurrency={app_config.WEB_CONCURRENCY_LIMIT} "
        f"| max_tokens={app_config.LLM_MAX_TOKENS} | max_prompt_chars={app_config.MAX_PROMPT_CHARS}"
    )


def launch_web(server_name=None, server_port=None, share=False):
    """Validate config, enforce hosted auth, authenticate with Blizzard, and launch Gradio."""
    try:
        auth_verifier = resolve_web_auth()
    except ValueError as err:
        print(f"Configuration error: {err}")
        sys.exit(1)

    initialize_bot()

    resolved_host = server_name if server_name is not None else app_config.WEB_HOST
    resolved_port = server_port if server_port is not None else app_config.WEB_PORT
    # Public Gradio share tunnels are always disabled to protect API keys and private access.
    resolved_share = False

    app = create_web_app()
    if hasattr(app, "queue"):
        app.queue(
            max_size=app_config.WEB_MAX_QUEUE_SIZE,
            default_concurrency_limit=app_config.WEB_CONCURRENCY_LIMIT,
            api_open=False,
        )

    _log_startup_diagnostics(resolved_host, resolved_port, auth_enabled=auth_verifier is not None)

    app.launch(
        server_name=resolved_host,
        server_port=resolved_port,
        share=resolved_share,
        auth=auth_verifier,
        auth_message=HOSTED_AUTH_MESSAGE if auth_verifier is not None else None,
        show_error=False,
        allowed_paths=[],
        footer_links=[],
        css=EIGHTBIT_CAMPFIRE_CSS,
    )


if __name__ == "__main__":
    launch_web()
