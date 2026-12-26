
from fastapi import FastAPI

from app.api.conversations import router as conversations_router


app = FastAPI(
    title="Dellivery NDR Rescue",
    description="AI-powered delivery failure recovery system",
    version="1.0.0"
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


app.include_router(conversations_router)
