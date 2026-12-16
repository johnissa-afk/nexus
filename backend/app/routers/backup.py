"""Backup status, verification, download, creation, and restore routes."""

import asyncio
import os
import sqlite3
import tempfile
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from .. import (
    alerts, auth, automations, db, notifications, qa, runtime, security, trading,
    trends,
)

router = APIRouter(tags=["backup"])


class BackupRestore(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    confirm: str = Field(max_length=40)


class BackupVerifyBody(BaseModel):
    filename: str | None = Field(default=None, max_length=200)


def _remove_file(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


@router.get("/api/backup")
async def backup_status():
    backups = await asyncio.to_thread(db.list_backups)

    return {
        "backups": backups,
        "database_size": await asyncio.to_thread(db.database_size),
        "directory": str(db.BACKUP_DIR),
        "keep": db.MAX_LOCAL_BACKUPS,
        "encryption_enabled": db.BACKUP_ENCRYPTION,
    }


@router.post("/api/backup/verify")
async def verify_backup(request: BackupVerifyBody):
    try:
        if request.filename:
            result = await asyncio.to_thread(db.verify_backup, request.filename)
        else:
            result = await asyncio.to_thread(db.verify_latest_backup)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(500, f"Could not verify the backup: {exc}") from exc

    await asyncio.to_thread(
        notifications.notify,
        "Backup verified",
        f"{result['name']} passed integrity and restore checks.",
        "system",
    )
    return result


@router.post("/api/backup", status_code=201)
async def create_backup():
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    destination = db.BACKUP_DIR / f"nexus-{stamp}-{uuid.uuid4().hex[:6]}.db"

    try:
        result = await asyncio.to_thread(db.backup_database, destination)
    except OSError as exc:
        raise HTTPException(500, f"Could not create the backup: {exc}") from exc

    await asyncio.to_thread(db.prune_backups)
    return result


@router.get("/api/backup/database")
async def download_database():
    handle, path = tempfile.mkstemp(prefix="nexus-download-", suffix=".db")
    os.close(handle)

    try:
        await asyncio.to_thread(db.backup_database, path)
    except OSError as exc:
        _remove_file(path)
        raise HTTPException(500, f"Could not build the snapshot: {exc}") from exc

    return FileResponse(
        path,
        media_type="application/vnd.sqlite3",
        filename=f"nexus-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.db",
        background=BackgroundTask(_remove_file, path),
    )


@router.post("/api/backup/restore")
async def restore_backup(request: BackupRestore):
    if request.confirm.strip().upper() != "RESTORE":
        raise HTTPException(400, 'Type "RESTORE" to confirm.')

    if runtime.restore_lock.locked():
        raise HTTPException(409, "A restore is already running.")

    async with runtime.restore_lock:
        if trading.auto_state()["enabled"]:
            raise HTTPException(
                409, "Turn off auto-trading before restoring a backup."
            )

        if runtime.running_jobs:
            raise HTTPException(
                409, "Wait for running automations to finish before restoring."
            )

        if await asyncio.to_thread(automations.has_running_runs):
            raise HTTPException(
                409,
                "An automation run is still marked running; wait for it to "
                "finish before restoring.",
            )

        if security.scan_lock.locked():
            raise HTTPException(
                409, "Wait for the current security scan to finish before restoring."
            )

        if qa.scan_running():
            raise HTTPException(
                409, "Wait for the current QA scan to finish before restoring."
            )

        try:
            result = await asyncio.to_thread(db.restore_database, request.filename)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(500, f"Could not restore the backup: {exc}") from exc

        # Re-apply migrations, then reset in-memory module state to the restored data.
        for module in (
            db, auth, automations, notifications, security, trading, qa,
            alerts, trends,
        ):
            await asyncio.to_thread(module.init_db)

        # A restore must never silently disarm the kill switch. A snapshot taken
        # before it was engaged would otherwise bring the old state back.
        await asyncio.to_thread(
            trading.engage_kill,
            "Database restored. Verify open positions and risk limits before releasing.",
        )
        result["kill_engaged"] = True

        await asyncio.to_thread(
            notifications.notify,
            "Database restored",
            f"Restored {result['restored']}. Safety copy: "
            f"{result['pre_restore']['name']}. Auto-trading is off and the "
            "kill switch is engaged.",
            "system",
            "warning",
        )

        return result
