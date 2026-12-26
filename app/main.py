
from fastapi import FastAPI

# Create our FastAPI application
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
