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
