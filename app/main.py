from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings

from app.api.v1.routes import router
from app.api.v1.agent_chat import router as agent_chat_router
from app.api.v1.connections import router as connections_router


app = FastAPI(
    title="Shopify AI Commerce Readiness Agent",
    description=(
        "Audits Shopify product catalog data, identifies missing "
        "information, and prepares AI-generated description "
        "improvements for merchant approval."
    ),
    version="1.0.0",
)


# Cross-origin access is opt-in and must list the exact deployed frontend origins.
allowed_origins = [
    origin.strip().rstrip("/")
    for origin in settings.CORS_ORIGINS.split(",")
    if origin.strip()
]
if allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key"],
    )

# External application connection APIs
app.include_router(
    connections_router,
    prefix="/api/v1",
)
# Commerce readiness API
app.include_router(
    router,
    prefix="/api/v1",
)

# New natural-language agent API
app.include_router(
    agent_chat_router,
    prefix="/api/v1",
)


@app.get("/")
async def root():
    return {
        "status": "running",
        "message": "Shopify AI Commerce Readiness Agent is running.",
    }


@app.get("/health")
async def health():
    return {
        "status": "healthy",
    }