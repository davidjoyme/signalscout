"""LLM connection for the classify step, through any OpenAI-compatible Chat Completions API.

Pick a provider with SIGNALSCOUT_LLM_PROVIDER, or let it be detected from which key is set:

  provider  key env var        default base URL                                      default model
  openai    OPENAI_API_KEY     (OpenAI)                                               gpt-5.4-nano
  qwen      DASHSCOPE_API_KEY  https://dashscope-intl.aliyuncs.com/compatible-mode/v1  qwen-flash
  custom    LLM_API_KEY        LLM_BASE_URL (required, e.g. Ollama/vLLM/LM Studio)    SIGNALSCOUT_MODEL

Override the model with SIGNALSCOUT_MODEL and the endpoint with LLM_BASE_URL (for example
https://dashscope-us.aliyuncs.com/compatible-mode/v1 for Model Studio's US region).
The model is asked for a JSON object (JSON mode), which OpenAI, Qwen and Ollama all support.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Callable

PROVIDERS = {
    "openai": {"key_env": "OPENAI_API_KEY", "base_url": None, "model": "gpt-5.4-nano"},
    "qwen": {"key_env": "DASHSCOPE_API_KEY",
             "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
             "model": "qwen-flash"},
    "custom": {"key_env": "LLM_API_KEY", "base_url": None, "model": None},
}


@dataclass
class LLMConfig:
    provider: str
    api_key: str
    base_url: str | None
    model: str


def resolve_config(env: dict | None = None) -> LLMConfig | None:
    """Work out provider, key, endpoint and model from env vars. None if no key is set."""
    env = os.environ if env is None else env
    provider = (env.get("SIGNALSCOUT_LLM_PROVIDER") or "").strip().lower()
    if not provider:
        provider = next((p for p, c in PROVIDERS.items() if env.get(c["key_env"])), "")
        if not provider and env.get("LLM_BASE_URL"):
            provider = "custom"
    if not provider:
        return None
    if provider not in PROVIDERS:
        raise SystemExit(f"SIGNALSCOUT_LLM_PROVIDER must be one of {', '.join(PROVIDERS)}")
    preset = PROVIDERS[provider]
    api_key = env.get(preset["key_env"]) or env.get("LLM_API_KEY") or ""
    base_url = env.get("LLM_BASE_URL") or preset["base_url"]
    model = env.get("SIGNALSCOUT_MODEL") or preset["model"]
    if provider == "custom":
        if not base_url:
            raise SystemExit("provider 'custom' needs LLM_BASE_URL, e.g. http://localhost:11434/v1")
        if not model:
            raise SystemExit("provider 'custom' needs SIGNALSCOUT_MODEL, e.g. qwen3:8b")
        api_key = api_key or "not-needed"  # local servers usually ignore the key
    if not api_key:
        return None
    return LLMConfig(provider, api_key, base_url, model)


def parse_json(text: str) -> dict:
    """Parse the model's reply, tolerating ```json fences or text around the object."""
    text = (text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fenced:
        text = fenced.group(1)
    try:
        out = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise ValueError(f"no JSON object in model reply: {text[:200]!r}")
        out = json.loads(text[start:end + 1])
    if not isinstance(out, dict):
        raise ValueError("model reply is not a JSON object")
    return out


def make_llm(cfg: LLMConfig | None = None) -> Callable[[str, str], dict]:
    """Return a function (system, user) -> parsed JSON dict."""
    from openai import OpenAI

    cfg = cfg or resolve_config()
    if cfg is None:
        raise SystemExit("No LLM key found: set OPENAI_API_KEY or DASHSCOPE_API_KEY.")
    client = OpenAI(api_key=cfg.api_key, base_url=cfg.base_url, max_retries=5, timeout=60)

    extra: dict = {}
    if cfg.provider == "openai":
        # GPT-5-family models reason before answering; leave room for that plus the JSON.
        extra["max_completion_tokens"] = 2000
    else:
        extra["max_tokens"] = 400
        extra["temperature"] = 0
    if cfg.provider == "qwen":
        # Qwen3 models: thinking mode doesn't support JSON output, so turn it off.
        extra["extra_body"] = {"enable_thinking": False}

    def call(system: str, user: str) -> dict:
        resp = client.chat.completions.create(
            model=cfg.model,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            response_format={"type": "json_object"},
            **extra,
        )
        return parse_json(resp.choices[0].message.content or "")

    call.model = f"{cfg.provider}:{cfg.model}"  # type: ignore[attr-defined]
    return call
