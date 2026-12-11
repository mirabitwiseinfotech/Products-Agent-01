"""MongoDB-backed async job runner for Collection SEO (/propose-v2/start)."""
from __future__ import annotations

import asyncio
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from bson import ObjectId
from bson.errors import InvalidId

from app.db.mongodb import database
from app.schemas.shopify_connection import normalize_shop_domain

from .chat_pipeline import run_collection_pipeline
from .schemas_v2 import ProposeRequestV2

log = logging.getLogger("uvicorn.error")

JOB_TYPE = "collection_seo_propose"
JOB_TTL_SECONDS = 86400  # 24 hours
STALE_JOB_SECONDS = 60
CHUNK_SIZE = 200

_jobs_coll = database["bulk_jobs"]
_chunks_coll = database["collection_seo_proposals"]
_ACTIVE_TASKS: set[asyncio.Task] = set()
_INDEXES_READY = False
_STALE_CHECKED = False


def _ensure_indexes() -> None:
    global _INDEXES_READY
    if _INDEXES_READY:
        return
    try:
        # TTL on expires_at only affects docs that set expires_at (existing bulk_jobs docs are untouched).
        _jobs_coll.create_index("expires_at", expireAfterSeconds=0, name="collection_seo_job_ttl_idx")
        _jobs_coll.create_index([("store", 1), ("job_type", 1), ("client_request_id", 1)], name="collection_seo_idempotency_idx")
        _chunks_coll.create_index("expires_at", expireAfterSeconds=0, name="collection_seo_chunk_ttl_idx")
        _chunks_coll.create_index([("job_id", 1), ("kind", 1), ("chunk_index", 1)], name="collection_seo_chunk_lookup_idx")
        _INDEXES_READY = True
    except Exception as exc:
        log.warning("[collection-job] could not ensure indexes: %s", exc)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_oid(job_id: str) -> Optional[ObjectId]:
    try:
        return ObjectId(str(job_id or "").strip())
    except (InvalidId, TypeError):
        return None


def _norm_shop(shop: str) -> str:
    return normalize_shop_domain(shop) if shop else ""


def mark_stale_jobs_failed() -> None:
    """Mark interrupted queued/running jobs (>60s stale) as failed on startup or poll."""
    global _STALE_CHECKED
    _ensure_indexes()
    cutoff = _now() - timedelta(seconds=STALE_JOB_SECONDS)
    query: Dict[str, Any] = {
        "job_type": JOB_TYPE,
        "status": {"$in": ["queued", "running"]},
        "$or": [
            {"updated_at": {"$lt": cutoff}},
            *([] if _STALE_CHECKED else [{"updated_at": {"$exists": True}}]),
        ],
    }
    if not _STALE_CHECKED and _ACTIVE_TASKS:
        # On first poll, only mark jobs stale by time if active tasks already exist
        query = {
            "job_type": JOB_TYPE,
            "status": {"$in": ["queued", "running"]},
            "updated_at": {"$lt": cutoff},
        }
    try:
        _jobs_coll.update_many(
            query,
            {
                "$set": {
                    "status": "failed",
                    "error": "Server restarted, please run again",
                    "updated_at": _now(),
                }
            },
        )
        _STALE_CHECKED = True
    except Exception as exc:
        log.warning("[collection-job] stale job cleanup failed: %s", exc)


def _store_chunks(job_id: str, shop: str, kind: str, items: List[Dict[str, Any]], expires_at: datetime) -> int:
    if not items:
        return 0
    docs = []
    total_chunks = math.ceil(len(items) / CHUNK_SIZE)
    for idx in range(total_chunks):
        docs.append({
            "job_id": job_id,
            "store": shop,
            "kind": kind,
            "chunk_index": idx,
            "items": items[idx * CHUNK_SIZE : (idx + 1) * CHUNK_SIZE],
            "expires_at": expires_at,
        })
    if docs:
        _chunks_coll.insert_many(docs)
    return len(items)


def _load_chunks(job_id: str, shop: str, kind: str, offset: int = 0, limit: Optional[int] = None) -> List[Dict[str, Any]]:
    cursor = _chunks_coll.find(
        {"job_id": job_id, "store": shop, "kind": kind},
        {"items": 1, "_id": 0},
    ).sort("chunk_index", 1)
    items: List[Dict[str, Any]] = []
    for doc in cursor:
        items.extend(doc.get("items") or [])
    if offset > 0:
        items = items[offset:]
    if limit is not None and limit >= 0:
        items = items[:limit]
    return items


async def _run_job(job_id: str, shop: str, request: ProposeRequestV2) -> None:
    oid = _parse_oid(job_id)
    if oid is None:
        return
    last_flush = 0.0
    latest_progress: Dict[str, Any] = {
        "totalCollections": len(request.collections),
        "completedCollections": 0,
        "totalProducts": len(request.products),
        "completedProducts": 0,
        "currentCollection": request.collections[0].title if request.collections else "",
    }

    def _write_progress(progress: Dict[str, Any]) -> None:
        _jobs_coll.update_one(
            {"_id": oid, "store": shop},
            {"$set": {"status": "running", "progress": progress, "updated_at": _now()}},
        )

    async def on_progress(progress: Dict[str, Any], force: bool = False) -> None:
        nonlocal last_flush, latest_progress
        latest_progress = progress
        now_mono = asyncio.get_running_loop().time()
        if not force and (now_mono - last_flush) < 1.0:
            return
        last_flush = now_mono
        try:
            await asyncio.to_thread(_write_progress, progress)
        except Exception as exc:
            log.warning("[collection-job] progress update failed job=%s: %s", job_id, exc)

    async def _heartbeat_loop() -> None:
        while True:
            await asyncio.sleep(15)
            try:
                await asyncio.to_thread(_write_progress, latest_progress)
            except Exception:
                pass

    heartbeat = asyncio.create_task(_heartbeat_loop())
    try:
        await on_progress(latest_progress, force=True)
        result = await run_collection_pipeline(request, progress_cb=on_progress)
        expires_at = _now() + timedelta(seconds=JOB_TTL_SECONDS)
        proposals = result.get("proposals") or []
        statuses = result.get("statuses") or []
        warnings = result.get("warnings") or []

        # If every collection failed with a collection-level error, mark the job failed
        failed_col_warnings = [w for w in warnings if isinstance(w, str) and w.startswith("Collection '") and " failed (" in w]
        if request.collections and len(failed_col_warnings) >= len(request.collections) and not proposals:
            def _mark_all_failed() -> None:
                _jobs_coll.update_one(
                    {"_id": oid, "store": shop},
                    {
                        "$set": {
                            "status": "failed",
                            "error": "; ".join(failed_col_warnings[:3]),
                            "updated_at": _now(),
                        }
                    },
                )
            await asyncio.to_thread(_mark_all_failed)
            return

        def _persist_completion() -> None:
            _store_chunks(job_id, shop, "proposals", proposals, expires_at)
            _store_chunks(job_id, shop, "statuses", statuses, expires_at)
            _jobs_coll.update_one(
                {"_id": oid, "store": shop},
                {
                    "$set": {
                        "status": "completed",
                        "progress": {
                            "totalCollections": len(request.collections),
                            "completedCollections": len(request.collections),
                            "totalProducts": len(request.products),
                            "completedProducts": len(request.products),
                            "currentCollection": "",
                        },
                        "summary_result": {
                            "warnings": warnings,
                            "aiUsed": bool(result.get("aiUsed")),
                            "keywordResearch": result.get("keywordResearch") or [],
                            "auditSummary": result.get("auditSummary") or {},
                            "collectionStats": result.get("collectionStats") or [],
                            "pipeline": result.get("pipeline") or "chat-v1",
                            "elapsedSeconds": result.get("elapsedSeconds") or 0.0,
                            "totalProposals": len(proposals),
                            "totalStatuses": len(statuses),
                        },
                        "error": None,
                        "updated_at": _now(),
                        "expires_at": expires_at,
                    }
                },
            )

        await asyncio.to_thread(_persist_completion)
    except Exception as exc:
        log.exception("[collection-job] failed job=%s", job_id)
        err_msg = str(exc) or type(exc).__name__
        try:
            await asyncio.to_thread(
                lambda: _jobs_coll.update_one(
                    {"_id": oid, "store": shop},
                    {"$set": {"status": "failed", "error": err_msg, "updated_at": _now()}},
                )
            )
        except Exception:
            pass
    finally:
        heartbeat.cancel()


def _insert_or_get_job_doc(shop: str, request: ProposeRequestV2) -> tuple[str, str, bool]:
    req_id = str(getattr(request, "clientRequestId", None) or "").strip()
    if req_id:
        existing = _jobs_coll.find_one(
            {"store": shop, "job_type": JOB_TYPE, "client_request_id": req_id},
            {"status": 1},
        )
        if existing:
            return str(existing["_id"]), str(existing.get("status") or "queued"), True

    now = _now()
    expires_at = now + timedelta(seconds=JOB_TTL_SECONDS)
    doc = {
        "job_type": JOB_TYPE,
        "store": shop,
        "client_request_id": req_id or None,
        "status": "queued",
        "progress": {
            "totalCollections": len(request.collections),
            "completedCollections": 0,
            "totalProducts": len(request.products),
            "completedProducts": 0,
            "currentCollection": "",
        },
        "error": None,
        "created_at": now,
        "updated_at": now,
        "expires_at": expires_at,
    }
    res = _jobs_coll.insert_one(doc)
    return str(res.inserted_id), "queued", False


async def start_job(request: ProposeRequestV2) -> Dict[str, Any]:
    shop = _norm_shop(request.shop)
    job_id, status, deduplicated = await asyncio.to_thread(_insert_or_get_job_doc, shop, request)
    if not deduplicated:
        task = asyncio.create_task(_run_job(job_id, shop, request))
        _ACTIVE_TASKS.add(task)
        task.add_done_callback(_ACTIVE_TASKS.discard)
    return {"jobId": job_id, "status": status, "deduplicated": deduplicated}


def get_job_status(job_id: str, shop: str) -> Optional[Dict[str, Any]]:
    mark_stale_jobs_failed()
    oid = _parse_oid(job_id)
    norm_shop = _norm_shop(shop)
    if oid is None or not norm_shop:
        return None
    doc = _jobs_coll.find_one(
        {"_id": oid, "store": norm_shop, "job_type": JOB_TYPE},
        {"status": 1, "progress": 1, "error": 1, "updated_at": 1},
    )
    if not doc:
        return None
    return {
        "jobId": job_id,
        "status": doc.get("status") or "failed",
        "progress": doc.get("progress") or {},
        "error": doc.get("error"),
    }


def get_job_result(
    job_id: str,
    shop: str,
    *,
    offset: int = 0,
    limit: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    mark_stale_jobs_failed()
    oid = _parse_oid(job_id)
    norm_shop = _norm_shop(shop)
    if oid is None or not norm_shop:
        return None
    doc = _jobs_coll.find_one({"_id": oid, "store": norm_shop, "job_type": JOB_TYPE})
    if not doc:
        return None
    status = doc.get("status") or "failed"
    if status != "completed":
        return {"jobId": job_id, "status": status, "error": doc.get("error")}
    meta = doc.get("summary_result") or {}
    proposals = _load_chunks(job_id, norm_shop, "proposals", offset=offset, limit=limit)
    statuses = _load_chunks(job_id, norm_shop, "statuses") if offset == 0 else []
    total_proposals = meta.get("totalProposals", len(proposals))
    next_offset = offset + len(proposals)
    return {
        "proposals": proposals,
        "warnings": meta.get("warnings") or [],
        "aiUsed": bool(meta.get("aiUsed")),
        "statuses": statuses,
        "keywordResearch": meta.get("keywordResearch") or [],
        "auditSummary": meta.get("auditSummary") or {},
        "collectionStats": meta.get("collectionStats") or [],
        "pipeline": meta.get("pipeline") or "chat-v1",
        "elapsedSeconds": meta.get("elapsedSeconds") or 0.0,
        "totalProposals": total_proposals,
        "offset": offset,
        "limit": limit,
        "hasMore": next_offset < total_proposals,
        "nextOffset": next_offset,
    }
