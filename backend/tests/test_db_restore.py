"""Backup inspection and the restore guard rails."""

import asyncio
from pathlib import Path

import pytest

from app import automations, db, runtime, security, trading
from app.routers import backup as backup_routes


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


def _restore_request(name):
    return backup_routes.BackupRestore(filename=name, confirm="RESTORE")


def test_restore_engages_the_kill_switch():
    db.init_db()
    automations.init_db()
    trading.init_db()
    trading.release_kill()

    # The snapshot predates the kill switch being engaged.
    snapshot = db.backup_database(db.BACKUP_DIR / "nexus-kill-0001.db")
    trading.engage_kill("engaged after the snapshot")

    runtime.restore_lock = asyncio.Lock()
    result = asyncio.run(
        backup_routes.restore_backup(_restore_request(snapshot["name"]))
    )

    assert result["kill_engaged"] is True
    assert trading.get_kill()["engaged"] is True
    assert "Verify open positions" in trading.get_kill()["reason"]


def test_restore_refuses_while_auto_trading_is_enabled(monkeypatch):
    db.init_db()
    automations.init_db()
    trading.init_db()
    snapshot = db.backup_database(db.BACKUP_DIR / "nexus-auto-0001.db")
    monkeypatch.setattr(
        trading, "auto_state", lambda: {"enabled": True, "config": {}}
    )

    runtime.restore_lock = asyncio.Lock()

    with pytest.raises(backup_routes.HTTPException) as error:
        asyncio.run(backup_routes.restore_backup(_restore_request(snapshot["name"])))

    assert error.value.status_code == 409


def test_restore_refuses_while_a_scan_is_running():
    db.init_db()
    automations.init_db()
    trading.init_db()
    snapshot = db.backup_database(db.BACKUP_DIR / "nexus-scan-0001.db")

    async def scenario():
        runtime.restore_lock = asyncio.Lock()

        async with security.scan_lock:
            with pytest.raises(backup_routes.HTTPException) as error:
                await backup_routes.restore_backup(_restore_request(snapshot["name"]))

        return error.value.status_code

    assert asyncio.run(scenario()) == 409
