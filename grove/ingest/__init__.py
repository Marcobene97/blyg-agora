"""Document + book ingest orchestration (soils in, Docs out)."""
from __future__ import annotations

from ..blyg_client import fetch_blyg
from ..config import Config
from ..model import Doc
from .blog import ingest_blog_dirs
from .logseq import ingest_logseq


def gather_docs(cfg: Config) -> tuple[list[Doc], list[str]]:
    """Collect Docs from every configured soil. Returns (docs, warnings)."""
    docs: list[Doc] = []
    warnings: list[str] = []

    for origin in getattr(cfg.sources, "blyg_origins", []) or []:
        try:
            _, bdocs = fetch_blyg(origin)
            docs.extend(bdocs)
        except Exception as err:  # noqa: BLE001 — soils are optional, never fatal
            warnings.append(f"blyg {origin}: {err}")

    if cfg.sources.logseq_dir:
        try:
            docs.extend(ingest_logseq(cfg.sources.logseq_dir))
        except Exception as err:  # noqa: BLE001
            warnings.append(f"logseq: {err}")

    try:
        docs.extend(ingest_blog_dirs(cfg.sources.blog_dirs))
    except Exception as err:  # noqa: BLE001
        warnings.append(f"blog: {err}")

    return docs, warnings
