from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pathlib import Path

from app.core.config import settings

from app.api.v1.routes import router
from app.api.v1.agent_chat import router as agent_chat_router
from app.api.v1.connections import router as connections_router
from app.api.v1.shopify_oauth import router as shopify_oauth_router


app = FastAPI(
    title="Shopify AI Commerce Readiness Agent",
    description=(
        "Audits Shopify product catalog data, identifies missing "
        "information, and prepares AI-generated description "
        "improvements for merchant approval."
    ),
    version="1.0.0",
)

# Ensure static directory exists and mount it for local generated images
static_dir = Path("static/generated_images")
static_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static/generated_images", StaticFiles(directory=str(static_dir)), name="generated_images")


# Cross-origin access: allow configured production origins and any local dev origin on localhost/127.0.0.1
configured_origins = [
    origin.strip().rstrip("/")
    for origin in settings.CORS_ORIGINS.split(",")
    if origin.strip()
]
# Ensure default Vite and dev origins are included
default_dev_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]
allowed_origins = list(dict.fromkeys(configured_origins + default_dev_origins))

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["*"],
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

# Shopify merchant connection & OAuth APIs
app.include_router(
    shopify_oauth_router,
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