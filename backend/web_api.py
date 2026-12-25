"""HTTP routes for resumable PDF uploads and OCR results."""

import asyncio
from typing import Annotated, Literal

import simplejson as json
from fastapi import APIRouter, Depends, HTTPException, Path, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, StrictInt, StrictStr, ValidationError
from starlette.requests import ClientDisconnect

from .page_selection import DEFAULT_SELECTION
from .web_jobs import CHUNK_SIZE, JobStore

router = APIRouter(prefix="/api/jobs", tags=["OCR jobs"])
JobId = Annotated[str, Path(pattern=r"^[a-f0-9]{32}$")]
PageNumber = Annotated[int, Path(ge=1, le=999_999_999)]
JSON_LIMIT = 4096
BODY_TIMEOUT_SECONDS = 120


class UploadRequest(BaseModel):
    name: StrictStr
    size: StrictInt
    selection: StrictStr = DEFAULT_SELECTION
    workers: StrictInt | None = None


def get_jobs(request: Request) -> JobStore:
    return request.app.state.jobs


Jobs = Annotated[JobStore, Depends(get_jobs)]


async def receive_bytes(request: Request, limit: int) -> bytes:
    try:
        expected_size = int(request.headers.get("content-length", ""))
    except ValueError as error:
        raise HTTPException(400, "Не указан размер запроса.") from error
    if not 0 < expected_size <= limit:
        raise HTTPException(413, "Превышен размер запроса.")

    async def read_stream():
        buffer = bytearray()
        async for chunk in request.stream():
            if len(buffer) + len(chunk) > expected_size:
                raise HTTPException(413, "Превышен размер запроса.")
            buffer.extend(chunk)
        return bytes(buffer)

    try:
        body = await asyncio.wait_for(read_stream(), timeout=BODY_TIMEOUT_SECONDS)
    except TimeoutError as error:
        raise HTTPException(408, "Истекло время передачи части файла.") from error
    except ClientDisconnect as error:
        raise HTTPException(400, "Передача части файла прервалась.") from error
    if len(body) != expected_size:
        raise HTTPException(400, "Передача части файла прервалась.")
    return body


async def receive_json(request: Request) -> dict:
    content_type = (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    )
    if content_type != "application/json":
        raise HTTPException(415, "Ожидается запрос в формате JSON.")
    body = await receive_bytes(request, JSON_LIMIT)
    try:
        value = json.loads(body)
    except ValueError as error:
        raise HTTPException(400, "Некорректный JSON.") from error
    if not isinstance(value, dict):
        raise HTTPException(400, "Ожидается объект JSON.")
    return value


@router.post("/{job_id}")
async def create_upload(job_id: JobId, request: Request, jobs: Jobs):
    fields = await receive_json(request)
    try:
        upload = UploadRequest.model_validate(fields)
    except ValidationError as error:
        raise HTTPException(
            400, "Укажите имя, размер PDF и корректный выбор страниц."
        ) from error
    return await run_in_threadpool(
        jobs.create, job_id, upload.name, upload.size, upload.selection, upload.workers
    )


@router.get("/{job_id}")
def get_upload(job_id: JobId, jobs: Jobs):
    return jobs.get(job_id)


@router.put("/{job_id}/content")
async def upload_chunk(job_id: JobId, request: Request, jobs: Jobs):
    try:
        offset = int(request.headers.get("upload-offset", ""))
    except ValueError as error:
        raise HTTPException(400, "Не указана позиция загрузки.") from error
    chunk = await receive_bytes(request, CHUNK_SIZE)
    accepted, snapshot = await run_in_threadpool(jobs.append, job_id, offset, chunk)
    return JSONResponse(snapshot, status_code=200 if accepted else 409)


@router.post("/{job_id}/start", status_code=202)
async def start_recognition(job_id: JobId, request: Request, jobs: Jobs):
    await receive_json(request)
    return await run_in_threadpool(jobs.start, job_id)


@router.post("/{job_id}/resume", status_code=202)
def resume_recognition(job_id: JobId, jobs: Jobs):
    return jobs.resume(job_id)


@router.post("/{job_id}/cancel", status_code=202)
def cancel_recognition(job_id: JobId, jobs: Jobs):
    return jobs.cancel(job_id)


@router.post("/{job_id}/pages/{page}/restart", status_code=202)
def restart_page(job_id: JobId, page: PageNumber, jobs: Jobs):
    return jobs.restart_page(job_id, page)


@router.get("/{job_id}/pages/{page}")
def get_page(job_id: JobId, page: PageNumber, jobs: Jobs):
    path = jobs.page_result(job_id, page)
    return FileResponse(path, media_type="application/json")


@router.get("/{job_id}/pages/{page}/sources/{source_index}")
def get_page_source(job_id: JobId, page: PageNumber, source_index: int, jobs: Jobs):
    return Response(
        jobs.page_source(job_id, page, source_index),
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/{job_id}/{filename}")
def download_artifact(
    job_id: JobId, filename: Literal["result.json", "report.json", "validation.json"], jobs: Jobs
):
    path = jobs.artifact(job_id, filename)
    if filename == "report.json":
        usage = json.loads(path.read_bytes()).get("api_usage", {})
        return JSONResponse(
            {"api_usage": {key: usage.get(key, 0) for key in (
                "input_tokens", "cached_input_tokens", "output_tokens",
            )}},
            headers={"Content-Disposition": 'attachment; filename="report.json"'},
        )
    return FileResponse(path, media_type="application/json", filename=filename)
