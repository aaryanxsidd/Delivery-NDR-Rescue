from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import database
from app.api.conversations import router as conversations_router
from app.api.customer_chat import router as customer_chat_router
from app.api.operations import cron_router, router as operations_router
from app.api.public_demo import router as public_demo_router
from app.auth import CSRF_HEADER_NAME, auth_router
from app.config import settings, validate_startup_config
from app.services.background_worker import background_worker


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
SPA_ROUTES = {"/", "/ndr", "/conversations", "/analytics", "/evaluation", "/settings", "/chat"}


def require_eval_endpoints_enabled():
    """Gate evaluation endpoints behind ENABLE_EVAL_ENDPOINTS."""
    if not settings.ENABLE_EVAL_ENDPOINTS:
        raise HTTPException(status_code=404, detail="Not Found")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize application resources during startup."""
    validate_startup_config()
    database.try_init_db()
    if settings.ENABLE_BACKGROUND_WORKER:
        background_worker.start()
    try:
        yield
    finally:
        background_worker.stop()


def create_app(frontend_dist_dir: Path | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    application = FastAPI(
        title="Dellivery NDR Rescue",
        description="AI-powered delivery failure recovery system",
        version="1.0.0",
        lifespan=lifespan,
    )

    if settings.CORS_ALLOWED_ORIGINS:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=settings.CORS_ALLOWED_ORIGINS,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
            allow_headers=[
                "Content-Type",
                "Authorization",
                "X-Operator-Key",
                CSRF_HEADER_NAME,
            ],
        )

    @application.exception_handler(database.DatabaseUnavailableError)
    async def database_unavailable_handler(_request, exc: database.DatabaseUnavailableError):
        return JSONResponse(
            status_code=503,
            content={
                "detail": "Database temporarily unavailable.",
                "error_category": exc.error_category,
            },
        )

    @application.get("/health")
    def health_check():
        db_status = database.get_db_status()
        return {
            "status": "healthy",
            "database_status": db_status["status"],
            "database_error": db_status["error_category"],
        }

    application.include_router(
        conversations_router,
        dependencies=[Depends(require_eval_endpoints_enabled)],
    )
    application.include_router(customer_chat_router)
    application.include_router(public_demo_router)
    application.include_router(auth_router)
    application.include_router(operations_router)
    application.include_router(cron_router)

    dist_dir = frontend_dist_dir or DEFAULT_FRONTEND_DIST
    index_file = dist_dir / "index.html"
    assets_dir = dist_dir / "assets"

    if index_file.is_file():
        if assets_dir.is_dir():
            application.mount(
                "/assets",
                StaticFiles(directory=str(assets_dir)),
                name="frontend-assets",
            )

        @application.get("/favicon.svg", include_in_schema=False)
        def serve_favicon():
            favicon = dist_dir / "favicon.svg"
            if favicon.is_file():
                return FileResponse(favicon)
            raise HTTPException(status_code=404, detail="Not Found")

        @application.get("/icons.svg", include_in_schema=False)
        def serve_icons():
            icons = dist_dir / "icons.svg"
            if icons.is_file():
                return FileResponse(icons)
            raise HTTPException(status_code=404, detail="Not Found")

        @application.get("/{spa_path:path}", include_in_schema=False)
        def serve_spa(spa_path: str):
            normalized = "/" + spa_path.strip("/")
            if spa_path.strip("/") == "":
                normalized = "/"
            if normalized in SPA_ROUTES:
                return FileResponse(index_file)
            raise HTTPException(status_code=404, detail="Not Found")
    else:
        @application.get("/")
        def home():
            return {
                "message": "Dellivery NDR Rescue backend is running!",
                "status": "success",
            }

    return application


app = create_app()
