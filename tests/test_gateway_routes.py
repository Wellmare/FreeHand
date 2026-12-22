"""Which API a gateway's model takes: `routes` says it, and only a model without a route is guessed at by name."""
from __future__ import annotations

import json

import pytest

from freehand import session, workbench
from freehand.runtime import providers
from freehand.runtime.agent import base_model

GW = {"api_base": "https://gw.example/v1", "api_key_env": "GW_KEY"}


def test_routes_pick_the_api_whatever_the_model_is_called(tmp_path):
    gw = {**GW, "routes": {"Anthropic/*": "anthropic", "claude-gpt-*": "openai-responses", "*": "openai-chat"}}
    route = session.gateway_route("anthropic/opus-5.6", gw)
    assert route["provider"] == "anthropic" and route["api_base"] == "https://gw.example"
    assert session.gateway_route("claude-gpt-6-sol", gw)["provider"] == "openai-responses"
    assert session.gateway_route("whatever", gw)["provider"] == "openai-chat"
    session.write_settings({"gateway": gw, "model": "Anthropic/opus-5.6", "cache_ttl": "1h"})
    config = session.new_config(tmp_path, interactive=True)
    assert (config["provider"], config["cache_ttl"], config["api_key_env"]) == ("anthropic", "1h", "GW_KEY")


def test_without_a_matching_route_the_name_decides_as_before():
    for gw in (GW, {**GW, "routes": {"other-*": "openai-chat"}}):
        assert session.gateway_route("gw-claude-opus-5-5", gw)["provider"] == "anthropic"
        assert session.gateway_route("gemini-4-neon", gw)["provider"] == "openai-chat"
        assert session.gateway_route("gpt-6-sol", gw)["provider"] == "openai-responses"


@pytest.mark.parametrize("routes", [["anthropic"], {"x": "messages"}, {"": "anthropic"}])
def test_a_wrong_route_is_refused_rather_than_ignored(routes):
    with pytest.raises(ValueError, match="gateway.routes"):
        workbench.validate_advanced({"gateway": {**GW, "routes": routes}})
    session.settings_path().parent.mkdir(parents=True, exist_ok=True)
    session.settings_path().write_text(json.dumps({"gateway": {**GW, "routes": routes}}), encoding="utf-8")
    with pytest.raises(session.SettingsError, match="gateway.routes"):
        session.read_settings()


@pytest.mark.parametrize("model, name", [
    ("Anthropic/opus-5.6", "claude-opus-5-6"), ("anthropic/claude-opus-5.5", "claude-opus-5-5"),
    ("claude-opus-5-5[1m]", "claude-opus-5-5[1m]"), ("claude-haiku-4-5-20251001", "claude-haiku-4-5-20251001"),
    ("claude-opus-4-20250514", "claude-opus-4-20250514"), ("gw-claude-fable-5", "claude-fable-5"),
    ("gpt-6-sol", "gpt-6-sol"), ("magnum-opus-2", "magnum-opus-2")])
def test_a_gateways_spelling_of_a_claude_model_is_read_as_anthropics(model, name):
    assert providers.claude_name(model) == name


def test_a_gateways_spelling_finds_the_price_and_system_messages():
    assert base_model("Anthropic/opus-5.5") == "claude-opus-5-5"
    assert providers.takes_system("Anthropic/opus-5.6") and not providers.takes_system("gpt-6-sol")
