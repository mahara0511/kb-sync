import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "run_summary", Path(__file__).resolve().parents[1] / "scripts" / "run_summary.py"
)
run_summary = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run_summary)


def test_renders_counts_and_items():
    md = run_summary.render(
        {
            "status": "success",
            "counts": {"added": 2, "updated": 1, "skipped": 396, "deleted": 0, "failed": 0},
            "embedding": {"files_embedded": 3, "est_chunks_embedded": 9, "store_total_files": 399},
            "source": {"articles_fetched": 399, "pages": 4},
            "store_id": "fileSearchStores/x",
            "provider": "gemini",
            "duration_s": 30.2,
            "items": [{"action": "added", "slug": "a-1", "reason": "new article"}],
        }
    )
    assert "## ✅ OptiBot sync: success" in md
    assert "| 2 | 1 | 396 | 0 | 0 |" in md
    assert "| added | `a-1` | new article |" in md


def test_missing_report_does_not_fail(tmp_path, capsys):
    assert run_summary.main(["x", str(tmp_path / "none.json")]) == 0
    assert "no run report" in capsys.readouterr().out
