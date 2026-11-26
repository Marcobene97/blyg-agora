"""LLM client: OpenAI-compatible, Mistral, and Anthropic — stdlib urllib only.

Pick with `llm.provider` in config.json, or leave "" to infer from the base URL.
Examples that just work:
  - local ollama/llama.cpp/vLLM: base_url http://localhost:11434/v1 (openai shape)
  - ChatGPT:   base_url https://api.openai.com/v1,   model gpt-4o-mini,       key OPENAI_API_KEY
  - Mistral:   base_url https://api.mistral.ai/v1,   model mistral-large-latest, key MISTRAL_API_KEY
  - Claude:    base_url https://api.anthropic.com,   model claude-sonnet-4-5, key ANTHROPIC_API_KEY
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request

from .config import LLMConfig

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)

JSON_ONLY = "Respond with ONLY a single valid JSON object and nothing else."

DEFAULT_BASES = {
    "openai": "https://api.openai.com/v1",
    "mistral": "https://api.mistral.ai/v1",
    "anthropic": "https://api.anthropic.com",
}


class LLMError(RuntimeError):
    pass


class LLMClient:
    def __init__(self, cfg: LLMConfig):
        self.base_url = (cfg.base_url or DEFAULT_BASES.get(cfg.provider or "", "")).rstrip("/")
        self.model = cfg.model
        self.temperature = cfg.temperature
        self.api_key = os.environ.get(cfg.api_key_env, "") if cfg.api_key_env else ""
        self.provider = cfg.provider or self._infer_provider(self.base_url)

    @staticmethod
    def _infer_provider(base_url: str) -> str:
        b = (base_url or "").lower()
        if "anthropic" in b:
            return "anthropic"
        if "mistral" in b:
            return "mistral"
        return "openai"

    def available(self) -> bool:
        return bool(self.base_url)

    # ---- provider request builders --------------------------------------
    def _request(self, system: str, user: str, json_mode: bool, timeout: int):
        if self.provider == "anthropic":
            if json_mode:
                system = f"{system}\n\n{JSON_ONLY}"
            body = {
                "model": self.model,
                "max_tokens": 2000,
                "temperature": self.temperature,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            }
            headers = {
                "Content-Type": "application/json",
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
            }
            url = self.base_url + "/v1/messages"
            pick = lambda p: "".join(  # noqa: E731
                b.get("text", "") for b in p.get("content", []) if isinstance(b, dict) and b.get("type") == "text"
            )
        else:  # openai-compatible + mistral share the chat/completions shape
            body: dict = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": f"{system}\n\n{JSON_ONLY}" if json_mode and self.provider == "mistral" else system},
                    {"role": "user", "content": user},
                ],
                "temperature": self.temperature,
            }
            headers = {"Content-Type": "application/json"}
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"
            json_mode_native = json_mode and self.provider != "mistral"
            if json_mode_native:
                body["response_format"] = {"type": "json_object"}
            url = self.base_url + "/chat/completions"
            pick = lambda p: p["choices"][0]["message"]["content"]  # noqa: E731
        return url, json.dumps(body).encode("utf-8"), headers, pick

    def chat(self, system: str, user: str, *, json_mode: bool = False, timeout: int = 180) -> str:
        if not self.available():
            raise LLMError("no llm base_url configured (set llm.base_url in config.json)")
        url, data, headers, pick = self._request(system, user, json_mode, timeout)
        last_err: Exception | None = None
        for attempt in range(3):
            req = urllib.request.Request(url, data=data, headers=headers)  # noqa: S310
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
                    payload = json.load(resp)
                return pick(payload)
            except (urllib.error.URLError, TimeoutError, KeyError, IndexError, json.JSONDecodeError) as err:
                last_err = err
                time.sleep(2 * (attempt + 1))
        raise LLMError(f"chat failed after retries: {last_err}")

    def chat_json(self, system: str, user: str, timeout: int = 180) -> dict:
        text = self.chat(system, user, json_mode=True, timeout=timeout)
        return parse_json_loose(text)


def parse_json_loose(text: str) -> dict:
    """Parse model output that may be fenced or have prose around the JSON object."""
    cleaned = _FENCE.sub("", text.strip()).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise LLMError(f"no JSON object in model output: {text[:200]!r}")
        return json.loads(cleaned[start : end + 1])
