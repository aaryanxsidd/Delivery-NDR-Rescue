
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.conversations import router as conversations_router
from app.api.operations import router as operations_router
from app.database import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize application resources during startup."""
    init_db()
    yield


app = FastAPI(
    title="Dellivery NDR Rescue",
    description="AI-powered delivery failure recovery system",
    version="1.0.0",
    lifespan=lifespan
)


@app.get("/")
def home():
    return {
        "message": "Dellivery NDR Rescue backend is running!",
        "status": "success"
    }


@app.get("/health")
def health_check():
    return {
        "status": "healthy"
    }


# Register API routers
app.include_router(conversations_router)
app.include_router(operations_router)
