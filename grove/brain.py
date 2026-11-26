"""Talking to a language model: a local server (Ollama, LM Studio, llama.cpp, vLLM)
or, with explicit consent, OpenAI / Anthropic."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

LOCAL_PORTS = (11434, 1234, 8080, 8000)
CLOUD = {
    "openai": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
    "anthropic": {"base_url": "https://api.anthropic.com", "model": "claude-sonnet-4-5"},
}


class ModelError(RuntimeError):
    pass


def _get(url: str, timeout: float) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def detect_local(timeout: float = 0.6) -> list[dict]:
    """OpenAI-compatible servers answering on the usual local ports."""
    found = []
    for port in LOCAL_PORTS:
        base = f"http://127.0.0.1:{port}/v1"
        try:
            models = [m["id"] for m in _get(base + "/models", timeout).get("data", []) if m.get("id")]
        except (OSError, ValueError, KeyError):
            continue
        models = [m for m in models if "embed" not in m.lower()]
        if models:
            found.append({"base_url": base, "models": models})
    return found


def is_local(base_url: str) -> bool:
    host = re.sub(r"^https?://", "", base_url or "").split("/")[0].split(":")[0]
    return host in ("127.0.0.1", "localhost", "::1", "[::1]")


class Model:
    """settings: {provider: local|openai|anthropic|none, base_url, model, allow_cloud}."""

    def __init__(self, settings: dict, api_key: str = ""):
        self.provider = settings.get("provider") or "none"
        default = CLOUD.get(self.provider, {})
        self.base_url = (settings.get("base_url") or default.get("base_url") or "").rstrip("/")
        self.model = settings.get("model") or default.get("model") or ""
        self.api_key = api_key
        self.allow_cloud = bool(settings.get("allow_cloud"))

    @property
    def available(self) -> bool:
        if self.provider == "none" or not (self.base_url and self.model):
            return False
        return is_local(self.base_url) or self.allow_cloud

    @property
    def label(self) -> str:
        return self.model if self.available else "no model"

    def _post(self, url: str, body: dict, headers: dict, timeout: float) -> dict:
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise ModelError(f"the model server answered {e.code}: {detail}") from e
        except (OSError, ValueError) as e:
            raise ModelError(f"could not reach the model at {self.base_url} ({e})") from e

    def chat(self, system: str, user: str, timeout: float = 300.0) -> str:
        if not self.available:
            raise ModelError("no model is set up")
        if self.provider == "anthropic":
            data = self._post(
                self.base_url + "/v1/messages",
                {"model": self.model, "max_tokens": 4096, "system": system,
                 "messages": [{"role": "user", "content": user}], "temperature": 0.2},
                {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}, timeout)
            text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        else:
            headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
            data = self._post(
                self.base_url + "/chat/completions",
                {"model": self.model, "temperature": 0.2, "max_tokens": 4096,
                 "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]},
                headers, timeout)
            try:
                text = data["choices"][0]["message"]["content"] or ""
            except (KeyError, IndexError, TypeError) as e:
                raise ModelError("unexpected reply from the model server") from e
        return text

    def chat_json(self, system: str, user: str) -> dict:
        return parse_json(self.chat(system + "\nReply with one JSON object and nothing else.", user))


def parse_json(text: str) -> dict:
    """Pull the JSON object out of a reply that may carry reasoning or code fences."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    text = re.sub(r"```(?:json)?", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ModelError("the model did not return JSON")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise ModelError("the model returned malformed JSON") from e
