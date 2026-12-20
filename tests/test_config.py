import pytest

from kbsync.config import ConfigError, load_config


def test_gemini_is_default_with_word_chunking():
    cfg = load_config([], {"GEMINI_API_KEY": "g-1"})
    assert cfg.provider == "gemini" and cfg.api_key == "g-1"
    assert (cfg.chunk_max, cfg.chunk_overlap, cfg.chunk_unit) == (400, 80, "words")
    assert cfg.chunking_strategy == {
        "white_space_config": {"max_tokens_per_chunk": 400, "max_overlap_tokens": 80}
    }
    assert "g-1" not in repr(cfg)


def test_api_key_alias_works_for_both_providers():
    assert load_config([], {"API_KEY": "k"}).api_key == "k"
    assert load_config(["--provider", "openai"], {"API_KEY": "k"}).api_key == "k"


def test_provider_specific_key_wins_over_alias():
    assert load_config([], {"API_KEY": "a", "GEMINI_API_KEY": "b"}).api_key == "b"
    assert load_config([], {"PROVIDER": "openai", "API_KEY": "a", "OPENAI_API_KEY": "b"}).api_key == "b"


def test_openai_defaults():
    cfg = load_config([], {"PROVIDER": "openai", "OPENAI_API_KEY": "o"})
    assert (cfg.chunk_max, cfg.chunk_overlap, cfg.chunk_unit) == (800, 200, "tokens")
    assert cfg.chunking_strategy["type"] == "static"


def test_store_id_and_legacy_alias():
    assert (
        load_config([], {"API_KEY": "k", "STORE_ID": "fileSearchStores/a"}).store_id == "fileSearchStores/a"
    )
    assert load_config([], {"API_KEY": "k", "VECTOR_STORE_ID": "vs_1"}).store_id == "vs_1"


def test_key_required_unless_offline_dry_run():
    with pytest.raises(ConfigError, match="GEMINI_API_KEY"):
        load_config([], {})
    assert load_config(["--dry-run"], {}).needs_store is False
    with pytest.raises(ConfigError):
        load_config(["--dry-run"], {"STORE_ID": "s"})  # dry run against a real store needs a key


@pytest.mark.parametrize(
    "env",
    [
        {"MAX_ARTICLES": "10"},
        {"CHUNK_MAX": "600"},  # above Gemini's 512-word cap
        {"CHUNK_OVERLAP": "300"},
        {"MAX_ARTICLES": "x"},
        {"PROVIDER": "claude"},
    ],
)
def test_invalid_values_rejected(env):
    with pytest.raises(ConfigError):
        load_config([], {"API_KEY": "k", **env})
