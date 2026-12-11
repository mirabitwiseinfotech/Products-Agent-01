"""FastAPI routes: /collection-seo/*  (include with prefix /api/v1 -> /api/v1/collection-seo/...)

Shopify reads/writes are done by the Shopify app (it already owns the session/token).
This backend generates proposals and stores the audit/undo history."""
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from . import audit_repository, config
from .proposal_service import build_proposals
from .schemas import AuditCreate, ProposeRequest, RestorationUpdate


def _check_key(x_api_key: Optional[str] = Header(default=None)):
    expected = config.service_api_key()
    if expected and x_api_key != expected:
        raise HTTPException(status_code=401, detail="Invalid API key")


router = APIRouter(prefix="/collection-seo", tags=["collection-seo"], dependencies=[Depends(_check_key)])


def _db_error(error):
    return HTTPException(status_code=503, detail="Audit storage unavailable: %s" % error)


@router.get("/health")
def health():
    return {"ok": True, "gemini_configured": bool(config.gemini_api_key())}


@router.post("/propose")
def propose(request: ProposeRequest):
    proposals, warnings, ai_used = build_proposals(request)
    return {"proposals": proposals, "warnings": warnings, "aiUsed": ai_used}


@router.post("/audit")
def create_audit(payload: AuditCreate):
    try:
        return audit_repository.create_audit(payload)
    except Exception as error:
        raise _db_error(error)


@router.get("/history")
def history(shop: str, collection_ids: Optional[str] = Query(default=None), limit: int = 50):
    ids = [value for value in (collection_ids or "").split(",") if value]
    try:
        return {"items": audit_repository.list_history(shop, ids or None, limit)}
    except Exception as error:
        raise _db_error(error)


@router.get("/audit/{audit_id}")
def get_audit(audit_id: str, shop: str):
    try:
        doc = audit_repository.get_audit(shop, audit_id)
    except Exception as error:
        raise _db_error(error)
    if not doc:
        raise HTTPException(status_code=404, detail="Audit record not found for this shop")
    return doc


@router.post("/audit/{audit_id}/restoration")
def save_restoration(audit_id: str, payload: RestorationUpdate):
    try:
        ok = audit_repository.update_restoration(payload.shop, audit_id, payload.status, payload.results)
    except Exception as error:
        raise _db_error(error)
    if not ok:
        raise HTTPException(status_code=404, detail="Audit record not found for this shop")
    return {"ok": True}


# ---- chat-pipeline endpoint (additive; /propose above is unchanged) ----
from fastapi import Body as _Body  # noqa: E402


@router.post("/propose-v2")
async def propose_v2(payload: dict = _Body(...)):
    from .chat_pipeline import run_collection_pipeline
    from .schemas_v2 import ProposeRequestV2

    try:
        request = ProposeRequestV2(**payload)
    except Exception as error:
        raise HTTPException(status_code=422, detail=str(error))
    return await run_collection_pipeline(request)


@router.on_event("startup")
async def _cleanup_stale_jobs_on_startup():
    import asyncio
    from .job_service import mark_stale_jobs_failed

    await asyncio.to_thread(mark_stale_jobs_failed)


@router.post("/propose-v2/start")
async def propose_v2_start(payload: dict = _Body(...)):
    from .job_service import start_job
    from .schemas_v2 import ProposeRequestV2

    try:
        request = ProposeRequestV2(**payload)
    except Exception as error:
        raise HTTPException(status_code=422, detail=str(error))
    return await start_job(request)


@router.get("/propose-v2/jobs/{job_id}")
async def propose_v2_job_status(job_id: str, shop: str):
    import asyncio
    from .job_service import get_job_status

    doc = await asyncio.to_thread(get_job_status, job_id, shop)
    if not doc:
        raise HTTPException(status_code=404, detail="Job not found for this shop")
    return doc


@router.get("/propose-v2/jobs/{job_id}/result")
async def propose_v2_job_result(
    job_id: str,
    shop: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=2000),
):
    import asyncio
    from .job_service import get_job_result

    doc = await asyncio.to_thread(get_job_result, job_id, shop, offset=offset, limit=limit)
    if not doc:
        raise HTTPException(status_code=404, detail="Job not found for this shop")
    if doc.get("status") in ("queued", "running"):
        raise HTTPException(status_code=409, detail="Job is still %s" % doc["status"])
    if doc.get("status") == "failed":
        raise HTTPException(status_code=500, detail=doc.get("error") or "Job failed")
    return doc


@router.post("/category-search-phrases")
async def category_search_phrases_route(payload: dict = _Body(...)):
    from app.metafield_enrichment.category import category_search_phrases

    product = payload.get("product")
    if not isinstance(product, dict):
        raise HTTPException(status_code=422, detail="A product record is required.")
    phrases = await category_search_phrases(product, broad=bool(payload.get("broad")))
    return {"phrases": phrases}


@router.post("/category-search-phrases/batch")
async def category_search_phrases_batch_route(payload: dict = _Body(...)):
    from app.metafield_enrichment.category import category_search_phrases_batch

    products = payload.get("products")
    if not isinstance(products, list):
        raise HTTPException(status_code=422, detail="A products list is required.")
    results = await category_search_phrases_batch(products, broad=bool(payload.get("broad")))
    return {"results": results}