"""LLM connection tests: provider config, JSON parsing, and real SDK calls against a fake server."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from signalscout.classify import normalize, system_prompt, user_message
from signalscout.llm import LLMConfig, make_llm, parse_json, resolve_config
from signalscout.packs import load_all


def test_no_key_means_no_llm():
    assert resolve_config({}) is None


def test_openai_detected_from_key():
    c = resolve_config({"OPENAI_API_KEY": "sk-1"})
    assert (c.provider, c.model, c.base_url) == ("openai", "gpt-5.4-nano", None)


def test_qwen_detected_from_key_with_overrides():
    c = resolve_config({"DASHSCOPE_API_KEY": "sk-q"})
    assert c.provider == "qwen" and c.model == "qwen-flash"
    assert c.base_url == "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
    c = resolve_config({"DASHSCOPE_API_KEY": "sk-q", "SIGNALSCOUT_MODEL": "qwen-plus",
                        "LLM_BASE_URL": "https://dashscope-us.aliyuncs.com/compatible-mode/v1"})
    assert c.model == "qwen-plus" and "dashscope-us" in c.base_url


def test_explicit_provider_wins_when_both_keys_set():
    env = {"OPENAI_API_KEY": "a", "DASHSCOPE_API_KEY": "b", "SIGNALSCOUT_LLM_PROVIDER": "qwen"}
    assert resolve_config(env).api_key == "b"


def test_custom_local_server_needs_url_and_model():
    c = resolve_config({"SIGNALSCOUT_LLM_PROVIDER": "custom",
                        "LLM_BASE_URL": "http://localhost:11434/v1", "SIGNALSCOUT_MODEL": "qwen3:8b"})
    assert c.api_key == "not-needed" and c.model == "qwen3:8b"
    with pytest.raises(SystemExit):
        resolve_config({"SIGNALSCOUT_LLM_PROVIDER": "custom", "LLM_BASE_URL": "http://x/v1"})
    with pytest.raises(SystemExit):
        resolve_config({"SIGNALSCOUT_LLM_PROVIDER": "gemini", "LLM_API_KEY": "x"})


@pytest.mark.parametrize("reply", [
    '{"relevant": true, "signals": ["gpu_infra"]}',
    '```json\n{"relevant": true, "signals": ["gpu_infra"]}\n```',
    'Sure! Here you go: {"relevant": true, "signals": ["gpu_infra"]} Hope that helps.',
])
def test_parse_json_tolerates_wrappers(reply):
    assert parse_json(reply)["signals"] == ["gpu_infra"]


def test_parse_json_rejects_garbage():
    with pytest.raises(ValueError):
        parse_json("I cannot help with that.")


def test_prompt_asks_for_json():
    # OpenAI JSON mode requires the word JSON in the prompt
    assert "JSON" in system_prompt(load_all()["gtm_tools"])


class FakeOpenAI(BaseHTTPRequestHandler):
    requests: list = []
    reply = '{"relevant": true, "signals": ["inference_team"], "summary": "building an ' \
            'inference team", "confidence": 0.9, "reason": "serving role"}'

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeOpenAI.requests.append({"path": self.path, "auth": self.headers.get("Authorization"),
                                    "body": body})
        out = {"id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
               "choices": [{"index": 0, "finish_reason": "stop",
                            "message": {"role": "assistant", "content": FakeOpenAI.reply}}],
               "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def fake_server():
    FakeOpenAI.requests = []
    srv = HTTPServer(("127.0.0.1", 0), FakeOpenAI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


POSTING = {"company": "Acme AI", "domain": "acme.ai", "title": "Inference Engineer",
           "department": "Eng", "location": "SF", "description": "vLLM and TensorRT."}


@pytest.mark.parametrize("provider,model", [("openai", "gpt-5.4-nano"), ("qwen", "qwen-flash")])
def test_real_sdk_call_shape(fake_server, provider, model):
    pack = load_all()["ai_infra"]
    llm = make_llm(LLMConfig(provider, "sk-test", fake_server, model))
    verdict = normalize(pack, llm(system_prompt(pack), user_message(POSTING)))
    assert verdict["relevant"] and verdict["signals"] == ["inference_team"]
    assert llm.model == f"{provider}:{model}"

    req = FakeOpenAI.requests[-1]
    assert req["path"] == "/v1/chat/completions" and req["auth"] == "Bearer sk-test"
    body = req["body"]
    assert body["model"] == model
    assert body["response_format"] == {"type": "json_object"}
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert "Title: Inference Engineer" in body["messages"][1]["content"]
    if provider == "openai":
        assert body["max_completion_tokens"] == 2000 and "temperature" not in body
    else:
        assert body["enable_thinking"] is False and body["temperature"] == 0
