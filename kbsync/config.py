"""Runtime configuration from environment variables (+ a few CLI overrides). See docs/API_SPEC.md §A."""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass, field

MIN_ARTICLES = 30
PROVIDERS = ("gemini", "openai")

# Chunking defaults per provider. Gemini counts whitespace-separated words (max 512 per chunk);
# OpenAI counts tokens (100-4096). Values chosen from measurements on the live corpus (README).
CHUNK_DEFAULTS = {"gemini": (400, 80), "openai": (800, 200)}
CHUNK_LIMITS = {"gemini": (50, 512), "openai": (100, 4096)}
KEY_ENV = {
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY", "API_KEY"),
    "openai": ("OPENAI_API_KEY", "API_KEY"),
}


class ConfigError(ValueError):
    pass


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(env: dict, name: str, default: int) -> int:
    raw = env.get(name, "")
    if raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


@dataclass(frozen=True)
class Config:
    provider: str = "gemini"
    api_key: str | None = field(default=None, repr=False)
    store_id: str | None = None  # Gemini: fileSearchStores/...  OpenAI: vs_...
    zendesk_base_url: str = "https://support.optisigns.com"
    zendesk_locale: str = "en-us"
    max_articles: int = 0
    output_dir: str = "articles"
    last_run_path: str = "last_run.json"
    chunk_max: int = 400
    chunk_overlap: int = 80
    pipeline_version: int = 1
    upload_concurrency: int = 4
    prune: bool = False
    dry_run: bool = False
    gist_id: str | None = None
    github_token: str | None = field(default=None, repr=False)
    log_level: str = "INFO"

    @property
    def chunk_unit(self) -> str:
        return "words" if self.provider == "gemini" else "tokens"

    @property
    def chunking_strategy(self) -> dict:
        """Provider-native chunking config (also echoed in the run summary)."""
        if self.provider == "gemini":
            return {
                "white_space_config": {
                    "max_tokens_per_chunk": self.chunk_max,
                    "max_overlap_tokens": self.chunk_overlap,
                }
            }
        return {
            "type": "static",
            "static": {"max_chunk_size_tokens": self.chunk_max, "chunk_overlap_tokens": self.chunk_overlap},
        }

    @property
    def needs_store(self) -> bool:
        """A dry run without a store id can run fully offline."""
        return not (self.dry_run and not self.store_id)

    def validate(self) -> Config:
        errors = []
        if self.provider not in PROVIDERS:
            errors.append(f"PROVIDER must be one of {PROVIDERS}")
        else:
            lo, hi = CHUNK_LIMITS[self.provider]
            if not lo <= self.chunk_max <= hi:
                errors.append(
                    f"CHUNK_MAX must be between {lo} and {hi} {self.chunk_unit} for {self.provider}"
                )
            if not 0 <= self.chunk_overlap <= self.chunk_max // 2:
                errors.append("CHUNK_OVERLAP must be between 0 and CHUNK_MAX/2")
            if self.needs_store and not self.api_key:
                errors.append(f"{' or '.join(KEY_ENV[self.provider])} is required")
        if self.max_articles and self.max_articles < MIN_ARTICLES:
            errors.append(f"MAX_ARTICLES must be 0 (all) or >= {MIN_ARTICLES}")
        if self.upload_concurrency < 1:
            errors.append("UPLOAD_CONCURRENCY must be >= 1")
        if errors:
            raise ConfigError("; ".join(errors))
        return self


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Sync the help center into a Gemini/OpenAI file search store.")
    p.add_argument("--dry-run", action="store_true", help="compute and log the delta, mutate nothing")
    p.add_argument("--prune", action="store_true", help="remove documents whose article disappeared upstream")
    p.add_argument("--limit", type=int, help="max articles (>=30); default all")
    p.add_argument("--out", help="output directory for <slug>.md files")
    p.add_argument("--store", help="store id (overrides STORE_ID)")
    p.add_argument("--provider", choices=PROVIDERS, help="overrides PROVIDER")
    p.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    return p.parse_args(argv)


def load_config(argv: list[str] | None = None, env: dict | None = None) -> Config:
    env = dict(os.environ if env is None else env)
    args = parse_args(argv)
    provider = (args.provider or env.get("PROVIDER") or "gemini").strip().lower()
    default_max, default_overlap = CHUNK_DEFAULTS.get(provider, CHUNK_DEFAULTS["gemini"])
    api_key = next((env[k] for k in KEY_ENV.get(provider, ()) if env.get(k)), None)
    cfg = Config(
        provider=provider,
        api_key=api_key,
        store_id=args.store or env.get("STORE_ID") or env.get("VECTOR_STORE_ID") or None,
        zendesk_base_url=(env.get("ZENDESK_BASE_URL") or Config.zendesk_base_url).rstrip("/"),
        zendesk_locale=env.get("ZENDESK_LOCALE") or Config.zendesk_locale,
        max_articles=args.limit if args.limit is not None else _int(env, "MAX_ARTICLES", 0),
        output_dir=args.out or env.get("OUTPUT_DIR") or Config.output_dir,
        last_run_path=env.get("LAST_RUN_PATH") or Config.last_run_path,
        chunk_max=_int(env, "CHUNK_MAX", default_max),
        chunk_overlap=_int(env, "CHUNK_OVERLAP", default_overlap),
        pipeline_version=_int(env, "PIPELINE_VERSION", 1),
        upload_concurrency=_int(env, "UPLOAD_CONCURRENCY", 4),
        prune=args.prune or _bool(env.get("PRUNE")),
        dry_run=args.dry_run or _bool(env.get("DRY_RUN")),
        gist_id=env.get("GIST_ID") or None,
        github_token=env.get("GITHUB_TOKEN") or None,
        log_level="DEBUG" if args.verbose else (env.get("LOG_LEVEL") or "INFO").upper(),
    )
    return cfg.validate()
