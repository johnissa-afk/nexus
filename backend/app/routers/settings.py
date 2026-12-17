"""Settings export and import routes."""

import asyncio
import json
from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import settings

router = APIRouter(tags=["settings"])


class SettingsImportBody(BaseModel):
    settings: dict
    include_secrets: bool = False
    confirm: str = Field(default="", max_length=40)


@router.get("/api/settings/export")
async def settings_export(include_secrets: bool = False):
    data = await asyncio.to_thread(settings.export_settings, include_secrets)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return JSONResponse(
        data,
        headers={
            "Content-Disposition": f'attachment; filename="nexus-settings-{stamp}.json"'
        },
    )


@router.post("/api/settings/import")
async def settings_import(request: SettingsImportBody):
    if request.confirm.strip().upper() != "IMPORT":
        raise HTTPException(400, 'Type "IMPORT" to confirm.')

    if len(json.dumps(request.settings)) > 2_000_000:
        raise HTTPException(400, "That settings file is too large.")

    try:
        result = await asyncio.to_thread(
            settings.import_settings, request.settings, request.include_secrets
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

    return result
