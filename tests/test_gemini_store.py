"""GeminiStore against a stub client: replace order, rollback, force delete, metadata round-trip."""

from types import SimpleNamespace as NS

import pytest

from kbsync.gemini_store import GeminiStore
from kbsync.models import RemoteFile
from kbsync.ports import StoreError
from tests.conftest import make_doc

STORE = "fileSearchStores/kb-123"


class StubClient:
    def __init__(self, op_error=None, polls=1):
        self.log: list[tuple] = []
        stub = self

        class Documents:
            def list(self, parent, config):
                stub.log.append(("docs.list", parent, config["page_size"]))
                return [
                    NS(
                        name=f"{STORE}/documents/d1",
                        display_name="a-7.md",
                        state=NS(value="STATE_ACTIVE"),
                        custom_metadata=[
                            NS(key="article_id", string_value="7", numeric_value=None),
                            NS(key="content_hash", string_value="sha256:a", numeric_value=None),
                            NS(key="pipeline_version", string_value=None, numeric_value=1.0),
                            NS(key="synced_at", string_value=None, numeric_value=1766200000.0),
                        ],
                    ),
                    NS(
                        name=f"{STORE}/documents/d2",
                        display_name="x",
                        state="STATE_PENDING",
                        custom_metadata=None,
                    ),
                ]

            def delete(self, name, config):
                stub.log.append(("docs.delete", name, config.get("force")))

        class Stores:
            documents = Documents()

            def get(self, name):
                return NS(name=name, active_documents_count=2)

            def create(self, config):
                return NS(name="fileSearchStores/new")

            def upload_to_file_search_store(self, file_search_store_name, file, config):
                stub.uploaded_config = config
                stub.uploaded_bytes = file.read()
                stub.log.append(("upload", config["display_name"]))
                return NS(name="op-1", done=False, error=None, response=None)

        class Operations:
            def __init__(self):
                self.remaining = polls

            def get(self, op):
                self.remaining -= 1
                done = self.remaining <= 0
                response = NS(document_name=f"{STORE}/documents/new") if done else None
                return NS(name=op.name, done=done, error=op_error if done else None, response=response)

        self.file_search_stores = Stores()
        self.operations = Operations()


def store(client) -> GeminiStore:
    s = GeminiStore(
        client,
        chunking_config={"white_space_config": {"max_tokens_per_chunk": 400, "max_overlap_tokens": 80}},
        pipeline_version=1,
        sleep=lambda s: None,
        clock=lambda: 1766200000,
    )
    s.ensure_store(STORE)
    return s


def test_upload_sends_metadata_chunking_and_replaces_after_indexing():
    client = StubClient(polls=2)
    new = store(client).upsert(
        make_doc("7", "sha256:new"), RemoteFile(f"{STORE}/documents/old", "completed", "7")
    )
    assert new == f"{STORE}/documents/new"
    assert [e[0] for e in client.log] == ["upload", "docs.delete"]
    assert client.log[1] == ("docs.delete", f"{STORE}/documents/old", True)  # force: doc has chunks
    cfg = client.uploaded_config
    meta = {m["key"]: m.get("string_value", m.get("numeric_value")) for m in cfg["custom_metadata"]}
    assert meta["article_id"] == "7" and meta["content_hash"] == "sha256:new"
    assert meta["pipeline_version"] == 1 and meta["synced_at"] == 1766200000
    assert len(cfg["custom_metadata"]) <= 20  # API limit
    assert cfg["chunking_config"]["white_space_config"]["max_tokens_per_chunk"] == 400
    assert cfg["display_name"] == "s-7.md" and client.uploaded_bytes == b"r"


def test_failed_indexing_keeps_old_document():
    client = StubClient(op_error={"code": 3, "message": "bad file"})
    with pytest.raises(StoreError, match="bad file"):
        store(client).upsert(make_doc("7"), RemoteFile(f"{STORE}/documents/old", "completed", "7"))
    assert not any(e[0] == "docs.delete" and e[1].endswith("/old") for e in client.log)


def test_list_files_maps_state_and_metadata():
    files = store(StubClient()).list_files()
    assert files[0] == RemoteFile(f"{STORE}/documents/d1", "completed", "7", "sha256:a", 1, 1766200000)
    assert files[1].status == "in_progress" and files[1].article_id is None


def test_creates_store_when_no_id():
    s = GeminiStore(StubClient(), chunking_config={}, pipeline_version=1)
    assert s.ensure_store(None) == "fileSearchStores/new"
