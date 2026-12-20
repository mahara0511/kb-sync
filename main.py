"""Entry point: scrape the help center, sync the delta to the Gemini (or OpenAI) file search store, exit.

python main.py [--dry-run] [--prune] [--limit N] [--out DIR] [--store ID] [--provider gemini|openai] [-v]
docker run --rm -e API_KEY=... <image> main.py
"""

from __future__ import annotations

import logging
import sys
import time

from dotenv import load_dotenv

from kbsync.config import Config, ConfigError, load_config
from kbsync.pipeline import EXIT_FATAL, run
from kbsync.renderer import count_tokens, count_words
from kbsync.reporter import GistReporter, NullReporter
from kbsync.scraper import ZendeskSource


def build_store(cfg: Config):
    """Adapters are imported lazily so each provider's SDK is only needed when it is used."""
    if cfg.provider == "gemini":
        from google import genai

        from kbsync.gemini_store import GeminiStore

        return GeminiStore(
            genai.Client(api_key=cfg.api_key),
            chunking_config=cfg.chunking_strategy,
            pipeline_version=cfg.pipeline_version,
        )
    import openai

    from kbsync.openai_store import OpenAIStore

    return OpenAIStore(
        openai.OpenAI(api_key=cfg.api_key, max_retries=5, timeout=60),
        chunking_strategy=cfg.chunking_strategy,
        pipeline_version=cfg.pipeline_version,
    )


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    try:
        cfg = load_config(argv)
    except ConfigError as exc:
        logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)-5s %(message)s")
        logging.error("config error: %s", exc)
        return EXIT_FATAL

    logging.basicConfig(
        level=cfg.log_level,
        format="%(asctime)s %(levelname)-5s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
    )
    logging.Formatter.converter = time.gmtime  # timestamps are UTC, as the trailing Z says
    for noisy in ("httpx", "httpx2", "httpcore", "openai", "urllib3", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.info("config %s", cfg)  # secrets are excluded from repr

    store = build_store(cfg) if cfg.needs_store else None
    tokenizer = count_words if cfg.provider == "gemini" else count_tokens
    reporter = (
        GistReporter(cfg.gist_id, cfg.github_token) if cfg.gist_id and cfg.github_token else NullReporter()
    )
    return run(cfg, ZendeskSource(cfg.zendesk_base_url, cfg.zendesk_locale), store, reporter, tokenizer)


if __name__ == "__main__":
    sys.exit(main())
