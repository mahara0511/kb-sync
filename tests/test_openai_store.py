"""OpenAIStore against a stub client: replace order, rollback, attribute parsing."""

from types import SimpleNamespace as NS

import pytest

from kbsync.models import RemoteFile
from kbsync.openai_store import OpenAIStore
from kbsync.ports import StoreError
from tests.conftest import make_doc


class StubClient:
    def __init__(self, statuses=("in_progress", "completed")):
        self.log: list[tuple] = []
        self._statuses = list(statuses)
        stub = self

        class Files:
            def create(self, file, purpose):
                stub.log.append(("files.create", file[0], purpose))
                return NS(id="file-new")

            def delete(self, file_id):
                stub.log.append(("files.delete", file_id))

        class VSFiles:
            def create(self, vector_store_id, file_id, attributes, chunking_strategy):
                stub.log.append(("vs.attach", file_id, attributes["article_id"], chunking_strategy["type"]))

            def retrieve(self, file_id, vector_store_id):
                status = stub._statuses.pop(0) if len(stub._statuses) > 1 else stub._statuses[0]
                return NS(status=status, last_error=NS(message="bad file") if status == "failed" else None)

            def delete(self, file_id, vector_store_id):
                stub.log.append(("vs.detach", file_id))

            def list(self, vector_store_id, limit):
                return [
                    NS(
                        id="f1",
                        status="completed",
                        attributes={
                            "article_id": "7",
                            "content_hash": "sha256:a",
                            "pipeline_version": 1.0,
                            "synced_at": 1766200000.0,
                        },
                    ),
                    NS(id="manual", status="completed", attributes=None),
                ]

        class VectorStores:
            files = VSFiles()

            def retrieve(self, vs_id):
                return NS(id=vs_id, file_counts=NS(completed=2))

        self.files = Files()
        self.vector_stores = VectorStores()


def store(client):
    s = OpenAIStore(client, chunking_strategy={"type": "static"}, pipeline_version=1, sleep=lambda s: None)
    s.ensure_store("vs_1")
    return s


def test_replace_is_add_then_delete():
    client = StubClient()
    new_id = store(client).upsert(make_doc("7"), RemoteFile("file-old", "completed", "7"))
    assert new_id == "file-new"
    ops = [e[0] + ":" + e[1] for e in client.log]
    assert ops == ["files.create:s-7.md", "vs.attach:file-new", "vs.detach:file-old", "files.delete:file-old"]


def test_failed_indexing_rolls_back_new_file_and_keeps_old():
    client = StubClient(statuses=("failed",))
    with pytest.raises(StoreError, match="bad file"):
        store(client).upsert(make_doc("7"), RemoteFile("file-old", "completed", "7"))
    assert ("vs.detach", "file-new") in client.log and ("files.delete", "file-new") in client.log
    assert not any("file-old" in e for e in client.log)


def test_list_files_parses_attributes():
    files = store(StubClient()).list_files()
    assert files[0] == RemoteFile("f1", "completed", "7", "sha256:a", 1, 1766200000)
    assert files[1].article_id is None
