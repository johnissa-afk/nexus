"""Backup verification (test restore) and optional encryption."""

from pathlib import Path

from app import db


def _seed(title="Original"):
    db.init_db()
    conversation = db.create_conversation(title, "ollama")
    db.add_exchange(conversation["id"], "hello", "hi", "ollama", "llama3.2")
    return conversation


def test_verify_backup_runs_a_restore_test():
    _seed()
    snapshot = db.backup_database(db.BACKUP_DIR / "nexus-verify-0001.db")

    result = db.verify_backup(snapshot["name"])

    assert result["integrity"] == "ok"
    assert result["restore_test"] == "ok"
    assert result["counts"]["conversations"] == 1
    assert result["encrypted"] is False


def test_verify_latest_backup_picks_the_newest():
    _seed()
    db.backup_database(db.BACKUP_DIR / "nexus-older-0001.db")
    newest = db.backup_database(db.BACKUP_DIR / "nexus-newer-0001.db")

    result = db.verify_latest_backup()

    assert result["name"] == newest["name"]


def test_encrypted_backup_round_trip_and_restore():
    _seed("Before encryption")
    snapshot = db.backup_database(
        db.BACKUP_DIR / "nexus-sealed-0001.db", encrypt=True
    )

    assert snapshot["name"].endswith(".db.enc")
    assert snapshot["encrypted"] is True
    assert Path(snapshot["path"]).read_bytes().startswith(db.BACKUP_MAGIC)

    verification = db.verify_backup(snapshot["name"])
    assert verification["encrypted"] is True
    assert verification["restore_test"] == "ok"

    db.create_conversation("Added later", "ollama")
    assert len(db.list_conversations()) == 2

    result = db.restore_database(snapshot["name"])

    assert result["restored"] == snapshot["name"]
    assert len(db.list_conversations()) == 1
    assert db.list_conversations()[0]["title"] == "Before encryption"


def test_encrypted_name_is_not_double_suffixed():
    assert db.encrypted_name("nexus-a.db").name == "nexus-a.db.enc"
    assert db.encrypted_name("nexus-a.db.enc").name == "nexus-a.db.enc"


def test_list_backups_marks_encryption():
    _seed()
    plain = db.backup_database(db.BACKUP_DIR / "nexus-plain-0001.db")
    sealed = db.backup_database(
        db.BACKUP_DIR / "nexus-sealed-0002.db", encrypt=True
    )

    listed = {item["name"]: item for item in db.list_backups()}

    assert listed[plain["name"]]["encrypted"] is False
    assert listed[sealed["name"]]["encrypted"] is True
