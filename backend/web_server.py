"""Start the web application and manage the lifetime of the OCR worker."""

import argparse
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .config import PROJECT_ROOT, load_openai_settings
from .openai_api import MODEL
from .recognition import create_document_runner
from .web_api import router
from .web_jobs import JobError, JobStore

JOB_ERROR_STATUS = {"invalid_request": 400, "not_found": 404, "conflict": 409}


def create_app(
    *,
    data_dir: Path,
    static_dir: Path,
    recognize_document,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        jobs = JobStore(data_dir, recognize_document)
        app.state.jobs = jobs
        try:
            yield
        finally:
            await run_in_threadpool(jobs.close)

    app = FastAPI(title="Распознавание УПД", lifespan=lifespan)
    app.include_router(router)

    @app.exception_handler(JobError)
    async def handle_job_error(request: Request, error: JobError):
        return JSONResponse(
            {"error": str(error)}, status_code=JOB_ERROR_STATUS[error.reason]
        )

    @app.exception_handler(HTTPException)
    async def handle_http_error(request: Request, error: HTTPException):
        return JSONResponse(
            {"error": error.detail},
            status_code=error.status_code,
            headers=error.headers,
        )

    @app.middleware("http")
    async def set_response_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/healthz", include_in_schema=False)
    def health():
        return {"status": "ok"}

    @app.get("/", include_in_schema=False)
    def index():
        page = static_dir / "index.html"
        if not page.is_file():
            raise HTTPException(
                404, "Интерфейс не собран. Выполните npm run build в frontend."
            )
        return FileResponse(page, media_type="text/html")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return Response(status_code=204)

    assets = static_dir / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")
    return app


def main():
    parser = argparse.ArgumentParser(description="Веб-интерфейс распознавания УПД.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--data-dir", type=Path, default=PROJECT_ROOT / "output" / "web"
    )
    parser.add_argument("--model", default=MODEL)
    args = parser.parse_args()
    app = create_app(
        data_dir=args.data_dir,
        static_dir=PROJECT_ROOT / "frontend" / "dist",
        recognize_document=create_document_runner(args.model, load_openai_settings()),
    )
    uvicorn.run(app, host=args.host, port=args.port, workers=1, proxy_headers=False)


if __name__ == "__main__":
    main()
