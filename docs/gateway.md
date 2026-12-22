# Through a gateway

A gateway that serves GPT through the Responses API and Claude through the Messages API with one key (for example
[LiteLLM](https://docs.litellm.ai/)) is set once in `~/.freehand/config.json`:

```json
{"gateway": {"api_base": "http://127.0.0.1:4000/v1", "api_key_env": "GATEWAY_API_KEY"},
 "model": "gw-gpt-6-astra", "reasoning_effort": "high"}
```

`/model` then lists every model the gateway serves. Say which API each of them takes with `routes`, in which `*`
stands for any text and the first pattern that matches the model's name (in any case) wins:

```json
{"gateway": {"api_base": "https://gateway.example/v1", "api_key_env": "GATEWAY_API_KEY",
             "routes": {"Anthropic/*": "anthropic", "gemini-*": "openai-chat", "*": "openai-responses"}}}
```

`anthropic` is the Messages API, at the base without `/v1` or at `gateway.anthropic_api_base`. A model that no route
matches is guessed at from its name: `claude-` in it means `anthropic`, `gemini-` means `openai-chat`, and anything else
`openai-responses`. A Claude model sent to the Responses API still answers, but without what only the Messages API has:
prompt-cache breakpoints, `cache_ttl` and signed thinking.

A gateway whose models all take one API needs no `gateway` setting: set `provider`, `api_base` and `api_key_env`, or
save it as a named connection (see [config.md](config.md#models-settings-web-and-desktop)).

Switching between the two in a running session converts `transcript.json` to the other format and tells the model.
Earlier reasoning is left out, because it only verifies for the model that wrote it.

A gateway prefix such as `gw-` is ignored when looking up built-in prices and context windows.

## Pinning an account

`"accounts": {"gw-": "team-a"}` in `gateway` sends every `gw-` model to that one account behind the gateway, using
LiteLLM's deployment names: `gw-gpt-6-astra` goes out as `gw/gpt-6-astra@team-a`. This keeps the prompt cache on one
account instead of a random one per request. The session still shows and prices the model under its own name; other
models are not affected.
