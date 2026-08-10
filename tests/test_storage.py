import json
import sqlite3
from datetime import UTC, datetime

from money_engine.models import ScanResult
from money_engine.storage import Repository
from money_engine.storage.repository import save_json


def test_empty_scan_persists(tmp_path) -> None:
    now = datetime.now(UTC)
    result = ScanResult("scan1", now, now, (), (), {"demo": "offline"})
    db_path = tmp_path / "history.db"
    Repository(db_path).save(result)
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT market_count FROM scans").fetchone()[0] == 0
    path = save_json(result, tmp_path / "json")
    assert json.loads(path.read_text(encoding="utf-8"))["scan_id"] == "scan1"

