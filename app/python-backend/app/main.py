from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.api.v1.merchant_image_routes import router as merchant_image_router
from app.core.config import settings
from app.db.mongodb import init_db_indexes
from app.collection_seo import router as collection_seo_router
from app.api.v1.routes import router
from app.api.v1.agent_chat import router as agent_chat_router
from app.api.v1.connections import router as connections_router
from app.api.v1.shopify_oauth import router as shopify_oauth_router
from app.api.v1.report_routes import router as report_router
from app.contact.contact_router import router as contact_router



@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        init_db_indexes()
    except Exception:
        pass
    try:
        from app.agent.ai_providers.provider_manager import log_provider_startup_summary
        log_provider_startup_summary()
    except Exception:
        pass
    yield


app = FastAPI(
    title="Shopify AI Commerce Readiness Agent",
    description=(
        "Audits Shopify product catalog data, identifies missing "
        "information, and prepares AI-generated description "
        "improvements for merchant approval."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

# Pro plan: per-request merchant Gemini key (app/core/byo_gemini_key.py)
from app.core.byo_gemini_key import ByoGeminiKeyMiddleware, install_client_override
from app.key_usage.credit_limit import CreditLimitMiddleware
app.add_middleware(CreditLimitMiddleware)
app.add_middleware(ByoGeminiKeyMiddleware)
from app.key_usage.plan_context import PlanKeyMiddleware
app.add_middleware(PlanKeyMiddleware)
install_client_override()
from app.key_usage.context import ShopContextMiddleware
from app.key_usage.router import router as gemini_key_usage_router
from app.key_usage.token_router import router as ai_usage_router
app.add_middleware(ShopContextMiddleware)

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
    allow_origin_regex=r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|https://[a-z0-9-]+\.(trycloudflare\.com|ngrok-free\.app|ngrok\.io|ngrok\.app|myshopify\.com|shopify\.com))$",
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["*"],
)
# Merchant generated image preview API
app.include_router(
    merchant_image_router,
    prefix="/api/v1",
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

# Individual and Bulk All-Issues Report APIs
app.include_router(
    report_router,
    prefix="/api/v1",
)


# Live analytics dashboard (Python + GraphQL, SSE)
from app.dashboard.router import router as dashboard_router
app.include_router(dashboard_router)

# Gemini key usage dashboard API (Pro plan)
app.include_router(
    gemini_key_usage_router,
    prefix="/api/v1",
)

# AI token usage table (billing page)
app.include_router(
    ai_usage_router,
    prefix="/api/v1",
)
# Collections page: SEO proposals + audit/undo history
app.include_router(
    collection_seo_router,
    prefix="/api/v1",
)
# Metafield enrichment: category-aware product attributes (read-only analysis)
from app.metafield_enrichment.routes import router as metafield_enrichment_router
app.include_router(
    metafield_enrichment_router,
    prefix="/api/v1",
)
# Contact support form (sends emails through Gmail SMTP)
app.include_router(contact_router)

# Collections page: SEO proposals + audit/undo history
app.include_router(
    collection_seo_router,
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