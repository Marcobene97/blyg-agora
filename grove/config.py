"""Config loading. Zero dependencies: JSON in, dataclasses out."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class LLMConfig:
    base_url: str = ""          # OpenAI-compatible (ollama, llama.cpp, vLLM, LM Studio...), or https://api.openai.com/v1, https://api.mistral.ai/v1, https://api.anthropic.com
    model: str = "llama3.2"
    api_key_env: str = ""
    temperature: float = 0.2
    provider: str = ""          # "openai" | "anthropic" | "mistral"; "" = infer from base_url


@dataclass
class BlygConfig:
    origin: str = "https://example.com/blyg/"
    title: str = "agora"
    author_name: str = "anonymous"
    author_url: str = ""
    generator_url: str = ""


@dataclass
class SourcesConfig:
    blyg_origins: list[str] = field(default_factory=list)  # blyg base URLs or file:// dirs
    blog_dirs: list[str] = field(default_factory=list)
    logseq_dir: str = ""
    goodreads_csv: str = ""


@dataclass
class PathsConfig:
    state: str = "state"
    site: str = "site"
    blyg_out: str = "blyg-out"
    web: str = "web"


@dataclass
class PublishConfig:
    autofill_tk: bool = True
    stale_days: int = 45


@dataclass
class Config:
    llm: LLMConfig = field(default_factory=LLMConfig)
    blyg: BlygConfig = field(default_factory=BlygConfig)
    sources: SourcesConfig = field(default_factory=SourcesConfig)
    paths: PathsConfig = field(default_factory=PathsConfig)
    publish: PublishConfig = field(default_factory=PublishConfig)
    root: Path = Path(".")

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        cfg_path = Path(path or os.environ.get("AGORA_CONFIG", "config.json"))
        root = cfg_path.parent.resolve() if cfg_path.exists() else Path.cwd()
        raw: dict[str, Any] = {}
        if cfg_path.exists():
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg = cls(
            llm=LLMConfig(**{**LLMConfig().__dict__, **raw.get("llm", {})}),
            blyg=BlygConfig(**{**BlygConfig().__dict__, **raw.get("blyg", {})}),
            sources=SourcesConfig(**{**SourcesConfig().__dict__, **raw.get("sources", {})}),
            paths=PathsConfig(**{**PathsConfig().__dict__, **raw.get("paths", {})}),
            publish=PublishConfig(**{**PublishConfig().__dict__, **raw.get("publish", {})}),
            root=root,
        )
        # env overrides for the values you most often set per-run
        if os.environ.get("AGORA_LLM_BASE_URL"):
            cfg.llm.base_url = os.environ["AGORA_LLM_BASE_URL"]
        if os.environ.get("AGORA_LLM_MODEL"):
            cfg.llm.model = os.environ["AGORA_LLM_MODEL"]
        if os.environ.get("AGORA_LLM_PROVIDER"):
            cfg.llm.provider = os.environ["AGORA_LLM_PROVIDER"]
        return cfg

    # ---- resolved absolute helpers ----
    def state_dir(self) -> Path:
        return self.root / self.paths.state

    def site_dir(self) -> Path:
        return self.root / self.paths.site

    def blyg_out_dir(self) -> Path:
        return self.root / self.paths.blyg_out

    def web_dir(self) -> Path:
        return self.root / self.paths.web

    def source_path(self, raw: str) -> Path:
        return Path(os.path.expanduser(raw)).resolve()
