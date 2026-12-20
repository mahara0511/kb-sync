from kbsync.models import RemoteFile
from kbsync.sync import plan
from tests.conftest import make_doc


def remote(fid, article_id, h="sha256:x", status="completed", version=1, synced_at=1):
    return RemoteFile(fid, status, article_id, h, version, synced_at, {"slug": f"s-{article_id}"})


def test_new_article_is_added():
    p = plan([make_doc("1")], [], pipeline_version=1)
    assert [d.article_id for d in p.add] == ["1"] and not p.update and not p.skip


def test_same_hash_is_skipped():
    p = plan([make_doc("1")], [remote("f1", "1")], pipeline_version=1)
    assert [d.article_id for d in p.skip] == ["1"] and not p.has_changes


def test_changed_hash_is_updated_with_old_file():
    p = plan([make_doc("1", "sha256:new")], [remote("f1", "1", "sha256:old")], pipeline_version=1)
    assert [(d.article_id, r.file_id) for d, r in p.update] == [("1", "f1")]


def test_pipeline_version_bump_forces_update():
    p = plan([make_doc("1")], [remote("f1", "1", version=1)], pipeline_version=2)
    assert len(p.update) == 1


def test_failed_remote_file_is_reuploaded():
    p = plan([make_doc("1")], [remote("f1", "1", status="failed")], pipeline_version=1)
    assert len(p.update) == 1


def test_duplicates_keep_newest_completed_and_heal_the_rest():
    files = [
        remote("old", "1", synced_at=5),
        remote("new", "1", synced_at=9),
        remote("broken", "1", status="failed", synced_at=99),
    ]
    p = plan([make_doc("1")], files, pipeline_version=1)
    assert sorted(f.file_id for f in p.heal) == ["broken", "old"]
    assert [d.article_id for d in p.skip] == ["1"]


def test_article_gone_upstream_is_stale_unless_prune():
    files = [remote("f1", "1"), remote("f2", "2")]
    keep = plan([make_doc("1")], files, pipeline_version=1)
    assert [f.file_id for f in keep.stale] == ["f2"] and not keep.delete
    pruned = plan([make_doc("1")], files, pipeline_version=1, prune=True)
    assert [f.file_id for f in pruned.delete] == ["f2"] and not pruned.stale


def test_files_without_article_id_are_never_touched():
    manual = RemoteFile("manual", "completed")
    p = plan([make_doc("1")], [manual], pipeline_version=1, prune=True)
    assert p.unmanaged == [manual] and manual not in p.delete + p.heal
