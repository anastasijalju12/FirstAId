import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from sqlalchemy.orm.exc import StaleDataError
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.v1 import api_router
from app.core.config import get_settings
from app.core.database import get_engine
from app.core.errors import DomainError, InsufficientStockError, TooManyAttemptsError


log = logging.getLogger(__name__)
# Application logs (e.g. the daily refresh) at INFO; uvicorn configures only its own loggers.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Starts the daily refresh loop (DAILY_REFRESH_ENABLED); it is cancelled on shutdown."""
    task = None
    if get_settings().daily_refresh_enabled:
        from app.services.scheduler import daily_loop

        task = asyncio.create_task(daily_loop(), name="daily-refresh")
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        lifespan=lifespan,
        title="FirstAId API",
        version="0.1.0",
        description="Medical resource inventory, procurement and ML-assisted planning. "
        f"ML client: {settings.ml_client}"
        + (" (SIMULATED results)" if settings.ml_client == "mock" else ""),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Total-Count", "X-Recalculating-Pairs"],
    )

    @app.exception_handler(DomainError)
    async def domain_error_handler(_: Request, exc: DomainError):
        body = {"detail": exc.detail, "error": type(exc).__name__}
        if isinstance(exc, InsufficientStockError):
            body["available"] = exc.available
        headers = {"Retry-After": str(exc.retry_after)} if isinstance(exc, TooManyAttemptsError) else None
        return JSONResponse(status_code=exc.status_code, content=body, headers=headers)

    @app.exception_handler(StaleDataError)
    async def stale_data_handler(_: Request, exc: StaleDataError):
        # Two transactions changed the same row; the version column caught the second one.
        return JSONResponse(status_code=409, content={
            "detail": "This item was changed by someone else in the meantime; reload and try again",
            "error": "StaleVersionError"})

    @app.get("/health", tags=["health"])
    def health():
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "ml_client": settings.ml_client, "ml_optimize_client": settings.ml_optimize_client,
                "ml_schema_version": settings.ml_schema_version}

    app.include_router(api_router)
    return app


app = create_app()
