from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.errors import install_error_handlers
from app.api.routes.api_tokens import router as api_tokens_router
from app.api.routes.cases import router as cases_router
from app.api.routes.comparisons import router as comparisons_router
from app.api.routes.datasets import router as datasets_router
from app.api.routes.documents import router as documents_router
from app.api.routes.health import router as health_router
from app.api.routes.policies import router as policies_router
from app.api.routes.projects import router as projects_router
from app.api.routes.runs import router as runs_router
from app.api.routes.workflows import router as workflows_router
from app.config import get_settings
from app.db.session import engine
from app.logging_config import setup_logging


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: configure logging with secret redaction
    settings = get_settings()
    setup_logging(settings.log_level)
    yield
    # Shutdown
    engine.dispose()


app = FastAPI(
    title="ChangeGuard AI",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

install_error_handlers(app)

# Health endpoints at root level (per ARCHITECTURE.md decision 013)
app.include_router(health_router)

app.include_router(projects_router, prefix="/api/v1")
app.include_router(documents_router, prefix="/api/v1")
app.include_router(cases_router, prefix="/api/v1")
app.include_router(datasets_router, prefix="/api/v1")
app.include_router(workflows_router, prefix="/api/v1")
app.include_router(runs_router, prefix="/api/v1")
app.include_router(comparisons_router, prefix="/api/v1")
app.include_router(policies_router, prefix="/api/v1")
app.include_router(api_tokens_router, prefix="/api/v1")
