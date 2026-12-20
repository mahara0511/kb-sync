"""End-to-end runs with fakes: the delta contract (added / updated / skipped) and exit codes."""

from pathlib import Path

from kbsync.config import Config
from kbsync.pipeline import EXIT_FATAL, EXIT_OK, EXIT_PARTIAL, run
from tests.conftest import FakeSource, FakeStore, RecordingReporter, make_article

TOKENS = lambda s: 100  # noqa: E731  (no tiktoken download in tests)


def cfg(tmp_path: Path, **kw) -> Config:
    return Config(
        api_key="k-test",
        store_id="store_1",
        output_dir=str(tmp_path / "articles"),
        last_run_path=str(tmp_path / "last_run.json"),
        **kw,
    )


def articles(n=30):
    return [make_article(i) for i in range(n)]


def test_first_run_adds_all_second_run_skips_all(tmp_path):
    store, rep = FakeStore(), RecordingReporter()
    assert run(cfg(tmp_path), FakeSource(articles()), store, rep, TOKENS) == EXIT_OK
    assert rep.published[-1]["counts"]["added"] == 30
    assert len(list((tmp_path / "articles").glob("*.md"))) == 30

    assert run(cfg(tmp_path), FakeSource(articles()), store, rep, TOKENS) == EXIT_OK
    counts = rep.published[-1]["counts"]
    assert (counts["added"], counts["updated"], counts["skipped"]) == (0, 0, 30)
    assert rep.published[-1]["embedding"]["files_embedded"] == 0


def test_changed_article_is_replaced_not_duplicated(tmp_path):
    store, rep = FakeStore(), RecordingReporter()
    run(cfg(tmp_path), FakeSource(articles()), store, rep, TOKENS)
    changed = articles()
    changed[3] = make_article(3, body="<p>New body</p>")
    assert run(cfg(tmp_path), FakeSource(changed), store, rep, TOKENS) == EXIT_OK
    assert rep.published[-1]["counts"]["updated"] == 1
    assert len(store.files) == 30
    assert "New body" in (tmp_path / "articles" / "article-3-1003.md").read_text(encoding="utf-8")


def test_failed_upload_keeps_old_file_and_exits_2(tmp_path):
    store, rep = FakeStore(), RecordingReporter()
    run(cfg(tmp_path), FakeSource(articles()), store, rep, TOKENS)
    store.fail_for = {"1003"}
    changed = articles()
    changed[3] = make_article(3, body="<p>New body</p>")
    assert run(cfg(tmp_path), FakeSource(changed), store, rep, TOKENS) == EXIT_PARTIAL
    assert rep.published[-1]["status"] == "partial"
    assert any(f.article_id == "1003" for f in store.files.values())  # old version still served


def test_dry_run_mutates_nothing_and_publishes_nothing(tmp_path):
    store, rep = FakeStore(), RecordingReporter()
    assert run(cfg(tmp_path, dry_run=True), FakeSource(articles()), store, rep, TOKENS) == EXIT_OK
    assert store.files == {} and not any(c[0] == "upsert" for c in store.calls) and rep.published == []


def test_offline_dry_run_without_store(tmp_path):
    c = Config(dry_run=True, output_dir=str(tmp_path / "a"), last_run_path=str(tmp_path / "r.json"))
    assert run(c, FakeSource(articles()), None, RecordingReporter(), TOKENS) == EXIT_OK


def test_too_few_articles_is_fatal_and_untouched(tmp_path):
    store = FakeStore()
    assert run(cfg(tmp_path), FakeSource(articles(29)), store, RecordingReporter(), TOKENS) == EXIT_FATAL
    assert store.calls == []


def test_removed_article_md_file_is_deleted_and_prune_removes_remote(tmp_path):
    store, rep = FakeStore(), RecordingReporter()
    run(cfg(tmp_path), FakeSource(articles(31)), store, rep, TOKENS)
    assert run(cfg(tmp_path, prune=True), FakeSource(articles(30)), store, rep, TOKENS) == EXIT_OK
    assert rep.published[-1]["counts"]["deleted"] == 1
    assert len(store.files) == 30
    assert len(list((tmp_path / "articles").glob("*.md"))) == 30
