"""Backup inspection and the restore guard rails."""

from pathlib import Path

import pytest

from app import db


def test_restore_rejects_files_outside_the_backup_pattern():
    for name in ("", "notes.txt", "config.db", "nexus.db", "nexus-data.bak"):
        with pytest.raises(ValueError):
            db.restore_database(name)


def test_restore_rejects_a_missing_backup():
    with pytest.raises(FileNotFoundError):
        db.restore_database("nexus-20990101-000000-abcdef.db")


def test_backup_inspect_and_restore_round_trip():
    db.init_db()
    conversation = db.create_conversation("Original", "ollama")
    db.add_exchange(conversation["id"], "hello", "hi", "ollama", "llama3.2")

    snapshot = db.backup_database(db.BACKUP_DIR / "nexus-test-0001.db")
    assert Path(snapshot["path"]).is_file()

    inspection = db.inspect_database(snapshot["path"])
    assert inspection["integrity"] == "ok"
    assert inspection["counts"]["conversations"] == 1

    # Change the live database, then restore the snapshot.
    db.create_conversation("Added later", "ollama")
    assert len(db.list_conversations()) == 2

    result = db.restore_database(snapshot["name"])

    assert result["restored"] == snapshot["name"]
    assert len(db.list_conversations()) == 1
    assert db.list_conversations()[0]["title"] == "Original"

    # A safety copy of the pre-restore database always exists.
    safety = Path(result["pre_restore"]["path"])
    assert safety.is_file()
    assert safety.name.startswith("nexus-prerestore-")


def test_inspect_database_on_a_non_nexus_file():
    path = db.BACKUP_DIR / "nexus-empty.db"
    db.init_db()
    db.backup_database(path)

    inspection = db.inspect_database(path)
    assert inspection["integrity"] == "ok"
    assert "conversations" in inspection["tables"]
