"""Website QA scan, comparison, summary, and report routes."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .. import providers, qa

logger = logging.getLogger("nexus")


class QAScanBody(BaseModel):
    url: str = Field(min_length=3, max_length=500)
    authorized: bool = False
    max_pages: int = Field(default=15, ge=1, le=30)
    check_external: bool = True


class QASummaryBody(BaseModel):
    provider: Literal["openai", "ollama", "gemini"] = "ollama"


def create_router(
    reply_with_fallback: Callable[
        [str, list[dict]], Awaitable[tuple[str, str, str, str | None]]
    ],
) -> APIRouter:
    """Build the QA router around the app's AI reply callback."""
    router = APIRouter(tags=["qa"])

    @router.post("/api/qa/scans")
    async def qa_start(request: QAScanBody):
        try:
            return await qa.start_scan(
                request.url,
                request.authorized,
                request.max_pages,
                request.check_external,
            )
        except qa.ScanError as error:
            code = 409 if "already running" in str(error) else 422
            raise HTTPException(status_code=code, detail=str(error))

    @router.get("/api/qa/scans")
    async def qa_list():
        return {"scans": await asyncio.to_thread(qa.list_scans)}

    @router.get("/api/qa/scans/{scan_id}")
    async def qa_get(scan_id: str):
        scan = await asyncio.to_thread(qa.get_scan, scan_id)

        if scan is None:
            raise HTTPException(status_code=404, detail="Scan not found.")

        return scan

    @router.post("/api/qa/scans/{scan_id}/cancel")
    async def qa_cancel(scan_id: str):
        return {"cancelled": qa.cancel_scan(scan_id)}

    @router.get("/api/qa/scans/{scan_id}/comparison")
    async def qa_comparison(scan_id: str, previous: str | None = None):
        try:
            comparison = await asyncio.to_thread(
                qa.compare_scans, scan_id, previous
            )
        except qa.ScanError as error:
            raise HTTPException(status_code=422, detail=str(error))

        return {"comparison": comparison}

    @router.delete("/api/qa/scans/{scan_id}")
    async def qa_delete(scan_id: str):
        if not await asyncio.to_thread(qa.delete_scan, scan_id):
            raise HTTPException(
                status_code=404, detail="Scan not found or still running."
            )

        return {"deleted": True}

    @router.post("/api/qa/scans/{scan_id}/ai-summary")
    async def qa_ai_summary(scan_id: str, request: QASummaryBody):
        scan = await asyncio.to_thread(qa.get_scan, scan_id)

        if scan is None or not scan["report"]:
            raise HTTPException(status_code=404, detail="Finished scan not found.")

        try:
            text, model, used, notice = await reply_with_fallback(
                request.provider, qa.summary_prompt(scan["report"])
            )
        except providers.ProviderFailure as failure:
            info = failure.info
            logger.warning("QA summary failed: %s", info["detail"])
            raise HTTPException(status_code=503, detail=info["detail"]) from failure

        text = text.strip()[:6000]
        await asyncio.to_thread(qa.save_summary, scan_id, text)
        return {
            "summary": text,
            "model": model,
            "provider": used,
            "notice": notice,
        }

    @router.get("/api/qa/scans/{scan_id}/report.{fmt}")
    async def qa_report(scan_id: str, fmt: Literal["html", "md", "pdf"]):
        scan = await asyncio.to_thread(qa.get_scan, scan_id)

        if scan is None or not scan["report"]:
            raise HTTPException(status_code=404, detail="Finished scan not found.")

        if fmt == "pdf":
            body = await asyncio.to_thread(qa.to_pdf, scan)
            media = "application/pdf"
        elif fmt == "html":
            body = qa.to_html(scan)
            media = "text/html; charset=utf-8"
        else:
            body = qa.to_markdown(scan)
            media = "text/markdown; charset=utf-8"

        return Response(
            body,
            media_type=media,
            headers={
                "Content-Disposition": (
                    f'attachment; filename="qa-report-{scan_id}.{fmt}"'
                )
            },
        )

    return router
