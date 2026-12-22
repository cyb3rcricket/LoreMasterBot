"""Deterministic tests for reliability hardening, Blizzard disambiguation,
provider failure handling, private authentication, resource controls, and
Render hosted deployment readiness.

All external network calls are mocked; no live API keys are required.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests

import src.api.blizzard as blizzard
import src.bot as bot
import src.config as app_config
import src.tools.handlers as handlers
import src.web as web


@pytest.fixture(autouse=True)
def isolate_runtime(monkeypatch):
    """Reset shared caches/flags and block real network calls in every test."""
    bot.history.clear()
    blizzard.search_cache.clear()
    blizzard.data_cache.clear()
    blizzard.wow_token_cache["data"] = None
    blizzard.wow_token_cache["timestamp"] = 0.0
    blizzard.blizzard_token = "mock_token"
    blizzard.token_expiry = 9999999999.0
    blizzard._reset_lookup_state()
    monkeypatch.setattr("src.bot.ensure_valid_token", lambda: "mock_token")
    monkeypatch.setattr("src.bot.get_access_token", lambda: ("mock_token", 3600))
    monkeypatch.setattr("src.bot.Spinner", MagicMock(return_value=MagicMock()))
    yield
    bot.history.clear()
    blizzard.search_cache.clear()
    blizzard.data_cache.clear()
    blizzard._reset_lookup_state()


def _mock_http_response(payload=None, status_code=200, headers=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = headers or {}
    resp.json.return_value = payload if payload is not None else {}
    if status_code >= 400:
        err = requests.exceptions.HTTPError(f"{status_code} HTTP Error", response=resp)
        resp.raise_for_status.side_effect = err
    else:
        resp.raise_for_status = MagicMock()
    return resp


# ============================================================================
# 1. Ambiguous Blizzard Search Disambiguation & Normal/Missing Lookups
# ============================================================================

def test_search_exact_case_insensitive_match_wins_over_partial():
    """Exact case-insensitive match resolves cleanly even among partial matches."""
    results = [
        {"data": {"id": 10, "name": {"en_US": "Frostbolt Volley"}}},
        {"data": {"id": 116, "name": {"en_US": "Frostbolt"}}},
        {"data": {"id": 12, "name": {"en_US": "Greater Frostbolt"}}},
    ]
    analysis = blizzard._analyze_search_results(results, "  frostbolt ")
    assert analysis["status"] == "exact"
    assert analysis["id"] == 116


def test_search_multiple_plausible_matches_returns_ambiguous_clarification(monkeypatch):
    """Multiple plausible non-exact results must NOT silently pick results[0]."""
    results = [
        {"data": {"id": 101, "name": {"en_US": "Blade of Wizardry"}}},
        {"data": {"id": 202, "name": {"en_US": "Blade of Eternal Darkness"}}},
        {"data": {"id": 303, "name": {"en_US": "Blade of the Unrequited"}}},
    ]
    monkeypatch.setattr("requests.get", MagicMock(return_value=_mock_http_response({"results": results})))

    result = handlers.handle_search_item_by_name({"search_term": "Blade"}, "token")

    assert "AMBIGUOUS MATCHES" in result
    assert "Blade of Wizardry (ID: 101)" in result
    assert "Blade of Eternal Darkness (ID: 202)" in result
    assert ("item", "blade") not in blizzard.search_cache


def test_search_unrelated_results_return_not_found_instead_of_first_hit(monkeypatch):
    """An unrelated fuzzy hit from Blizzard search must not be presented as a match."""
    results = [
        {"data": {"id": 777, "name": {"en_US": "Copper Shortblade"}}},
    ]
    monkeypatch.setattr("requests.get", MagicMock(return_value=_mock_http_response({"results": results})))

    result = handlers.handle_search_item_by_name({"search_term": "Zyxwvut"}, "token")

    assert "NO OFFICIAL DATA FOUND" in result
    assert "Copper Shortblade" not in result


def test_search_unique_partial_match_resolves_cleanly(monkeypatch):
    """A single unambiguous plausible match resolves and fetches the record."""
    search_resp = _mock_http_response({
        "results": [
            {"data": {"id": 500, "name": {"en_US": "Reins of the Raven Lord"}}},
        ]
    })
    detail_resp = _mock_http_response({"id": 500, "name": "Reins of the Raven Lord"})
    monkeypatch.setattr("requests.get", MagicMock(side_effect=[search_resp, detail_resp]))

    result = handlers.handle_search_mount_by_name({"search_term": "Raven Lord"}, "token")

    assert "Mount data received:" in result
    assert "Reins of the Raven Lord" in result


def test_search_numeric_id_for_non_item_fetches_directly(monkeypatch):
    """Passing a numeric ID to a non-item search tool fetches that official ID directly."""
    detail_resp = _mock_http_response({"id": 36678, "name": "Professor Putricide"})
    mock_get = MagicMock(return_value=detail_resp)
    monkeypatch.setattr("requests.get", mock_get)

    result = handlers.handle_search_creature({"search_term": "36678"}, "token")

    assert "Creature data received:" in result
    assert "Professor Putricide" in result
    assert mock_get.call_args.args[0].endswith("/data/wow/creature/36678")


# ============================================================================
# 2. Blizzard API Errors, Retries, Token Refresh, Region/Locale & Cache Bounds
# ============================================================================

def test_blizzard_rate_limit_retries_once_then_reports_rate_limited(monkeypatch):
    """HTTP 429 retries once with capped delay and reports rate limiting instead of not-found."""
    resp_429 = _mock_http_response({}, status_code=429, headers={"Retry-After": "10"})
    mock_get = MagicMock(return_value=resp_429)
    mock_sleep = MagicMock()
    monkeypatch.setattr("requests.get", mock_get)
    monkeypatch.setattr("time.sleep", mock_sleep)

    result = handlers.handle_lookup_item({"item_id": "19019"}, "token")

    assert mock_get.call_count == 2
    mock_sleep.assert_called_once_with(blizzard.BLIZZARD_MAX_RETRY_DELAY_SECONDS)
    assert "RATE LIMITED (HTTP 429)" in result
    assert "NO OFFICIAL DATA FOUND" not in result


def test_blizzard_503_recovers_on_retry(monkeypatch):
    """A transient HTTP 503 followed by HTTP 200 succeeds cleanly."""
    resp_503 = _mock_http_response({}, status_code=503)
    resp_200 = _mock_http_response({"id": 19019, "name": "Thunderfury"})
    mock_get = MagicMock(side_effect=[resp_503, resp_200])
    monkeypatch.setattr("requests.get", mock_get)
    monkeypatch.setattr("time.sleep", MagicMock())

    result = handlers.handle_lookup_item({"item_id": "19019"}, "token")

    assert mock_get.call_count == 2
    assert "Item data received:" in result
    assert "Thunderfury" in result


def test_blizzard_timeout_reports_temporary_unavailable_not_missing(monkeypatch):
    """A network timeout must report temporary unavailability rather than NO OFFICIAL DATA FOUND."""
    monkeypatch.setattr("requests.get", MagicMock(side_effect=requests.exceptions.Timeout("timed out")))

    result = handlers.handle_lookup_item({"item_id": "19019"}, "token")

    assert "TEMPORARILY UNAVAILABLE" in result
    assert "NO OFFICIAL DATA FOUND" not in result


def test_blizzard_401_refreshes_token_and_succeeds(monkeypatch):
    """An expired token triggers a single refresh and succeeds on retry."""
    resp_401 = _mock_http_response({}, status_code=401)
    resp_200 = _mock_http_response({"id": 19019, "name": "Thunderfury"})
    mock_get = MagicMock(side_effect=[resp_401, resp_200])
    monkeypatch.setattr("requests.get", mock_get)
    monkeypatch.setattr(blizzard, "get_access_token", MagicMock(return_value=("fresh_token", 3600)))

    data = blizzard.get_item_data(19019, "stale_token")

    assert data["name"] == "Thunderfury"
    assert blizzard.blizzard_token == "fresh_token"
    assert mock_get.call_count == 2


def test_blizzard_region_and_locale_route_to_configured_endpoint(monkeypatch):
    """Configuring BLIZZARD_REGION=eu and BLIZZARD_LOCALE=de_DE updates URL and params."""
    monkeypatch.setattr(app_config, "BLIZZARD_REGION", "eu")
    monkeypatch.setattr(app_config, "BLIZZARD_LOCALE", "de_DE")
    mock_get = MagicMock(return_value=_mock_http_response({"id": 19019, "name": "Donnerzorn"}))
    monkeypatch.setattr("requests.get", mock_get)

    data = blizzard.get_item_data(19019, "token")

    assert data["name"] == "Donnerzorn"
    assert mock_get.call_args.args[0] == "https://eu.api.blizzard.com/data/wow/item/19019"
    assert mock_get.call_args.kwargs["params"] == {"namespace": "static-eu", "locale": "de_DE"}


def test_bounded_ttl_cache_evicts_oldest_and_expires(monkeypatch):
    """BoundedTTLCache enforces maxsize and expires entries past ttl_seconds."""
    clock = [100.0]
    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    cache = blizzard.BoundedTTLCache(maxsize=2, ttl_seconds=10.0)

    cache["a"] = 1
    cache["b"] = 2
    cache["c"] = 3
    assert "a" not in cache
    assert cache["b"] == 2
    assert cache["c"] == 3

    clock[0] = 115.0
    assert "b" not in cache
    assert cache.get("c") is None


# ============================================================================
# 3. Missing Tool Calls, Help Queries, Invalid Args & Provider Errors
# ============================================================================

def test_missing_tool_call_on_factual_query_blocks_unverified_text(monkeypatch):
    """If the model ignores tool_choice='required', unverified text must never be returned."""
    hallucinated = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="Made-up lore from memory.", tool_calls=None))]
    )
    monkeypatch.setattr(bot.client.chat.completions, "create", MagicMock(return_value=hallucinated))

    reply, _ = bot.process_user_turn("Tell me about Frostmourne", conversation_history=[], use_spinner=False)

    assert "Made-up lore from memory." not in reply
    assert reply == bot.MISSING_TOOL_CALL_FALLBACK


@pytest.mark.parametrize("prompt", ["help", "Help!", "What can you do?", "how do you work?"])
def test_help_prompts_are_conversational_and_skip_required_tools(prompt, monkeypatch):
    """Ordinary help queries use tool_choice='none' while short WoW names still require tools."""
    assert bot.is_conversational_prompt(prompt) is True
    assert bot.is_conversational_prompt("Invincible") is False

    resp = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="Ask me about WoW items and bosses!", tool_calls=None))]
    )
    mock_create = MagicMock(return_value=resp)
    monkeypatch.setattr(bot.client.chat.completions, "create", mock_create)

    reply, _ = bot.process_user_turn(prompt, conversation_history=[], use_spinner=False)

    assert reply == "Ask me about WoW items and bosses!"
    assert mock_create.call_args.kwargs["tool_choice"] == "none"


def test_provider_timeout_returns_friendly_message_and_redacts_secrets(monkeypatch, capsys):
    """Provider timeout returns a friendly message and never prints API keys."""
    monkeypatch.setattr(app_config, "LLM_API_KEY", "sk-supersecretkey12345")
    monkeypatch.setattr(
        bot.client.chat.completions,
        "create",
        MagicMock(side_effect=TimeoutError("Request timed out with Bearer sk-supersecretkey12345")),
    )

    reply, _ = bot.process_user_turn("Tell me about Karazhan", conversation_history=[], use_spinner=False)
    captured = capsys.readouterr().out

    assert "too long to respond" in reply.lower()
    assert "sk-supersecretkey12345" not in reply
    assert "sk-supersecretkey12345" not in captured
    assert "[REDACTED]" in captured


def test_unsupported_tool_calling_model_returns_clear_message(monkeypatch):
    """A provider 400 error about unsupported tools produces a clear user-facing message."""
    err = RuntimeError("Error code: 400 - model does not support tools")
    err.status_code = 400
    monkeypatch.setattr(bot.client.chat.completions, "create", MagicMock(side_effect=err))

    reply, _ = bot.process_user_turn("Tell me about Thunderfury", conversation_history=[], use_spinner=False)

    assert "tool-calling" in reply.lower()


def test_invalid_tool_arguments_and_max_tokens_passed(monkeypatch):
    """Malformed tool arguments are caught safely and max_tokens is sent on both calls."""
    bad_call = bot.ToolCall(id="call_bad_args", name="lookup_item", arguments="{not valid json")
    first_resp = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[bad_call]))])
    second_resp = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Could not parse that.", tool_calls=None))])
    mock_create = MagicMock(side_effect=[first_resp, second_resp])
    monkeypatch.setattr(bot.client.chat.completions, "create", mock_create)

    reply, updated_history = bot.process_user_turn("item 19019", conversation_history=[], use_spinner=False)

    assert reply == "Could not parse that."
    assert any(m.get("role") == "tool" and "Error parsing tool arguments" in m.get("content", "") for m in updated_history)
    assert mock_create.call_args_list[0].kwargs["max_tokens"] == app_config.LLM_MAX_TOKENS
    assert mock_create.call_args_list[1].kwargs["max_tokens"] == app_config.LLM_MAX_TOKENS


def test_prompt_length_limit_blocks_oversized_input(monkeypatch):
    """Prompts exceeding MAX_PROMPT_CHARS are rejected before calling the AI provider."""
    monkeypatch.setattr(app_config, "MAX_PROMPT_CHARS", 50)
    mock_create = MagicMock()
    monkeypatch.setattr(bot.client.chat.completions, "create", mock_create)

    reply, updated_history = bot.process_user_turn("A" * 80, conversation_history=[], use_spinner=False)

    assert not mock_create.called
    assert "limit: 50 characters" in reply
    assert updated_history == []


# ============================================================================
# 4. Hosted Auth, Fail-Closed Checks, Session Separation & Launch Settings
# ============================================================================

def test_hosted_mode_fails_closed_without_auth_credentials(monkeypatch):
    """Hosted mode must refuse to start if WEB_AUTH_USERNAME or WEB_AUTH_PASSWORD is missing."""
    monkeypatch.setattr(app_config, "HOSTED_MODE", True)
    monkeypatch.setattr(app_config, "WEB_AUTH_USERNAME", "")
    monkeypatch.setattr(app_config, "WEB_AUTH_PASSWORD", "")
    monkeypatch.setattr(app_config, "LLM_PROVIDER", "gemini")

    with pytest.raises(ValueError, match="WEB_AUTH_USERNAME"):
        web.resolve_web_auth()


def test_hosted_mode_fails_closed_on_short_password(monkeypatch):
    """Hosted mode rejects overly short passwords."""
    monkeypatch.setattr(app_config, "HOSTED_MODE", True)
    monkeypatch.setattr(app_config, "WEB_AUTH_USERNAME", "tommy")
    monkeypatch.setattr(app_config, "WEB_AUTH_PASSWORD", "short")
    monkeypatch.setattr(app_config, "LLM_PROVIDER", "gemini")

    with pytest.raises(ValueError, match="at least"):
        web.resolve_web_auth()


def test_hosted_mode_rejects_localhost_ollama(monkeypatch):
    """Hosted mode refuses localhost Ollama because Render cannot reach a local desktop."""
    monkeypatch.setattr(app_config, "HOSTED_MODE", True)
    monkeypatch.setattr(app_config, "WEB_AUTH_USERNAME", "tommy")
    monkeypatch.setattr(app_config, "WEB_AUTH_PASSWORD", "strong-test-pass")
    monkeypatch.setattr(app_config, "LLM_PROVIDER", "ollama")
    monkeypatch.setattr(app_config, "LLM_BASE_URL", "http://localhost:11434/v1")

    with pytest.raises(ValueError, match="localhost"):
        web.resolve_web_auth()


def test_auth_verifier_accepts_exact_match_and_rejects_invalid():
    """Constant-time auth verifier accepts valid creds and rejects wrong/non-string inputs."""
    verify = web.make_auth_verifier("tommy", "secret-pass-123")
    assert verify("tommy", "secret-pass-123") is True
    assert verify("tommy", "wrong-pass") is False
    assert verify("other", "secret-pass-123") is False
    assert verify(None, "secret-pass-123") is False


def test_local_mode_allows_unauthenticated_when_both_unset_but_rejects_partial(monkeypatch):
    """Local dev stays convenient with no auth vars, but partial config fails closed."""
    monkeypatch.setattr(app_config, "HOSTED_MODE", False)
    monkeypatch.setattr(app_config, "WEB_AUTH_USERNAME", "")
    monkeypatch.setattr(app_config, "WEB_AUTH_PASSWORD", "")
    assert web.resolve_web_auth() is None

    monkeypatch.setattr(app_config, "WEB_AUTH_USERNAME", "tommy")
    with pytest.raises(ValueError, match="Partial"):
        web.resolve_web_auth()


def test_web_launch_uses_hosted_host_port_queue_and_disables_share(monkeypatch):
    """Hosted launch binds 0.0.0.0:$PORT, enables auth, configures queue, and forces share=False."""
    monkeypatch.setattr(app_config, "HOSTED_MODE", True)
    monkeypatch.setattr(app_config, "WEB_HOST", "0.0.0.0")
    monkeypatch.setattr(app_config, "WEB_PORT", 10000)
    monkeypatch.setattr(app_config, "WEB_AUTH_USERNAME", "tommy")
    monkeypatch.setattr(app_config, "WEB_AUTH_PASSWORD", "strong-test-pass")
    monkeypatch.setattr(app_config, "LLM_PROVIDER", "gemini")

    mock_init = MagicMock()
    mock_queue = MagicMock()
    mock_launch = MagicMock()
    fake_app = SimpleNamespace(queue=mock_queue, launch=mock_launch)
    monkeypatch.setattr(web, "initialize_bot", mock_init)
    monkeypatch.setattr(web, "create_web_app", lambda: fake_app)

    web.launch_web(share=True)  # share=True must still be forced False

    mock_init.assert_called_once()
    mock_queue.assert_called_once_with(
        max_size=app_config.WEB_MAX_QUEUE_SIZE,
        default_concurrency_limit=app_config.WEB_CONCURRENCY_LIMIT,
        api_open=False,
    )
    launch_kwargs = mock_launch.call_args.kwargs
    assert launch_kwargs["server_name"] == "0.0.0.0"
    assert launch_kwargs["server_port"] == 10000
    assert launch_kwargs["share"] is False
    assert launch_kwargs["show_error"] is False
    assert callable(launch_kwargs["auth"])
    assert launch_kwargs["auth"]("tommy", "strong-test-pass") is True


def test_web_sessions_are_isolated_and_throttled_independently(monkeypatch):
    """Two web sessions keep separate histories and cooldown timers."""
    monkeypatch.setattr(app_config, "WEB_RATE_LIMIT_SECONDS", 5.0)
    monkeypatch.setattr(
        web,
        "process_user_turn",
        lambda q, conversation_history=None, use_spinner=False: (
            f"Reply: {q}",
            list(conversation_history or []) + [{"role": "user", "content": q}, {"role": "assistant", "content": f"Reply: {q}"}],
        ),
    )

    clock = [100.0]
    monkeypatch.setattr("time.monotonic", lambda: clock[0])

    # Session A asks a question
    _, _, msgs_a, hist_a, _, _, notice_a, _, ts_a = web._ui_start_search_chat("Invincible", [], [], 0.0)
    assert notice_a == ""
    assert len(msgs_a) == 2

    # Session A immediately sends another message -> throttled
    clock[0] = 101.0
    msgs_a2, hist_a2, kept_input, chat_notice_a, ts_a2 = web._ui_send_chat_message("Arthas", msgs_a, hist_a, ts_a)
    assert "Please wait" in chat_notice_a
    assert len(msgs_a2) == 2
    assert kept_input == "Arthas"
    assert ts_a2 == ts_a

    # Session B starts independently at the same timestamp -> allowed and isolated
    _, _, msgs_b, hist_b, _, _, notice_b, _, ts_b = web._ui_start_search_chat("Karazhan", [], [], 0.0)
    assert notice_b == ""
    assert msgs_b[0]["content"] == "Karazhan"
    assert all("Invincible" not in m["content"] for m in msgs_b)
    assert bot.history == []

    # Reset clears session cleanly
    s_vis, c_vis, r_msgs, r_hist, _, _, r_s_notice, r_c_notice, r_ts = web._ui_reset_to_search()
    assert s_vis["visible"] is True
    assert c_vis["visible"] is False
    assert r_msgs == []
    assert r_hist == []
    assert r_s_notice == ""
    assert r_c_notice == ""
    assert r_ts == 0.0


def test_provider_status_html_escapes_model_name(monkeypatch):
    """Untrusted characters in LLM_MODEL must be HTML-escaped in the status badge."""
    monkeypatch.setattr(app_config, "LLM_MODEL", "<script>alert(1)</script>")
    badge_html = web._provider_status_html()
    assert "<script>" not in badge_html
    assert "&lt;script&gt;" in badge_html
