from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.v1 import api_router
from app.core.config import get_settings
from app.core.database import get_engine
from app.core.errors import DomainError, InsufficientStockError


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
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
        expose_headers=["X-Total-Count"],
    )

    @app.exception_handler(DomainError)
    async def domain_error_handler(_: Request, exc: DomainError):
        body = {"detail": exc.detail, "error": type(exc).__name__}
        if isinstance(exc, InsufficientStockError):
            body["available"] = exc.available
        return JSONResponse(status_code=exc.status_code, content=body)

    @app.get("/health", tags=["health"])
    def health():
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "ml_client": settings.ml_client}

    app.include_router(api_router)
    return app


app = create_app()
