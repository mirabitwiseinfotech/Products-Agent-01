"""MongoDB-backed async job runner for Collection SEO (/propose-v2/start)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from bson import ObjectId
from bson.errors import InvalidId
from pymongo.errors import DuplicateKeyError, OperationFailure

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


def _count_duplicate_client_requests() -> int:
    try:
        pipeline = [
            {"$match": {"job_type": JOB_TYPE, "client_request_id": {"$type": "string"}}},
            {
                "$group": {
                    "_id": {
                        "store": "$store",
                        "job_type": "$job_type",
                        "client_request_id": "$client_request_id",
                    },
                    "count": {"$sum": 1},
                }
            },
            {"$match": {"count": {"$gt": 1}}},
            {"$group": {"_id": None, "extra": {"$sum": {"$subtract": ["$count", 1]}}}},
        ]
        res = list(_jobs_coll.aggregate(pipeline))
        return int(res[0]["extra"]) if res else 0
    except Exception:
        return -1


def _ensure_idempotency_index() -> None:
    idx_name = "collection_seo_idempotency_idx"
    keys = [("store", 1), ("job_type", 1), ("client_request_id", 1)]
    partial = {"client_request_id": {"$type": "string"}}

    existing_indexes = _jobs_coll.index_information()
    existing = existing_indexes.get(idx_name)
    if existing is not None:
        if (
            existing.get("unique") is True
            and existing.get("partialFilterExpression") == partial
            and list(existing.get("key") or []) == keys
        ):
            return
        _jobs_coll.drop_index(idx_name)

    def _create() -> None:
        _jobs_coll.create_index(
            keys,
            name=idx_name,
            unique=True,
            partialFilterExpression=partial,
        )

    try:
        _create()
    except DuplicateKeyError:
        dup_count = _count_duplicate_client_requests()
        log.warning(
            "[collection-job] unique index %s skipped: %s duplicate job document(s) exist",
            idx_name,
            dup_count if dup_count >= 0 else "unknown",
        )
    except OperationFailure as exc:
        if exc.code in (85, 86) or "different options" in str(exc).lower():
            _jobs_coll.drop_index(idx_name)
            try:
                _create()
            except DuplicateKeyError:
                dup_count = _count_duplicate_client_requests()
                log.warning(
                    "[collection-job] unique index %s skipped: %s duplicate job document(s) exist",
                    idx_name,
                    dup_count if dup_count >= 0 else "unknown",
                )
            except OperationFailure as retry_exc:
                if retry_exc.code == 11000 or "duplicate key" in str(retry_exc).lower():
                    dup_count = _count_duplicate_client_requests()
                    log.warning(
                        "[collection-job] unique index %s skipped: %s duplicate job document(s) exist",
                        idx_name,
                        dup_count if dup_count >= 0 else "unknown",
                    )
                else:
                    raise
        elif exc.code == 11000 or "duplicate key" in str(exc).lower():
            dup_count = _count_duplicate_client_requests()
            log.warning(
                "[collection-job] unique index %s skipped: %s duplicate job document(s) exist",
                idx_name,
                dup_count if dup_count >= 0 else "unknown",
            )
        else:
            raise


def _ensure_indexes() -> None:
    global _INDEXES_READY
    if _INDEXES_READY:
        return
    try:
        # TTL on expires_at only affects docs that set expires_at (existing bulk_jobs docs are untouched).
        _jobs_coll.create_index("expires_at", expireAfterSeconds=0, name="collection_seo_job_ttl_idx")
        _ensure_idempotency_index()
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

        # If every collection failed with a collection-level error, or no proposals were produced due to failures, mark failed
        audit_summary = result.get("auditSummary") or {}
        unresolved_failures = int(audit_summary.get("unresolvedFailureCount") or audit_summary.get("failedCount") or 0)
        failed_col_warnings = [w for w in warnings if isinstance(w, str) and w.startswith("Collection '") and " failed (" in w]
        terminal_status = result.get("terminalStatus") or "completed"
        if request.collections and len(failed_col_warnings) >= len(request.collections) and not proposals:
            terminal_status = "failed"
        elif not proposals and unresolved_failures > 0:
            terminal_status = "failed"
        elif proposals and (unresolved_failures > 0 or len(failed_col_warnings) > 0):
            terminal_status = "partial_success"

        if terminal_status == "failed" and not proposals:
            err_summary = "; ".join(failed_col_warnings[:3]) if failed_col_warnings else (warnings[0] if warnings else "Generation failed for all requested items.")
            def _mark_all_failed() -> None:
                _jobs_coll.update_one(
                    {"_id": oid, "store": shop},
                    {
                        "$set": {
                            "status": "failed",
                            "error": err_summary,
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
                        "status": terminal_status,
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


def _fallback_request_key(shop: str, request: ProposeRequestV2, now: datetime) -> str:
    payload = {
        "shop": shop,
        "collections": sorted(str(c.id) for c in (request.collections or [])),
        "collectionFields": sorted(str(f) for f in (request.collectionFields or [])),
        "productFields": sorted(str(f) for f in (request.productFields or [])),
        "products": sorted(str(p.id) for p in (request.products or [])),
        "minuteBucket": int(now.timestamp() // 60),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _insert_or_get_job_doc(shop: str, request: ProposeRequestV2) -> tuple[str, str, bool]:
    _ensure_indexes()
    now = _now()
    req_id = str(getattr(request, "clientRequestId", None) or "").strip() or _fallback_request_key(shop, request, now)
    existing = _jobs_coll.find_one(
        {"store": shop, "job_type": JOB_TYPE, "client_request_id": req_id},
        {"status": 1},
    )
    if existing:
        existing_id = str(existing["_id"])
        log.info("[collection-pipeline] reusing existing job %s", existing_id)
        return existing_id, str(existing.get("status") or "queued"), True

    expires_at = now + timedelta(seconds=JOB_TTL_SECONDS)
    doc = {
        "job_type": JOB_TYPE,
        "store": shop,
        "client_request_id": req_id,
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
    try:
        res = _jobs_coll.insert_one(doc)
        return str(res.inserted_id), "queued", False
    except DuplicateKeyError:
        existing = _jobs_coll.find_one(
            {"store": shop, "job_type": JOB_TYPE, "client_request_id": req_id},
            {"status": 1},
        )
        if existing:
            existing_id = str(existing["_id"])
            log.info("[collection-pipeline] reusing existing job %s", existing_id)
            return existing_id, str(existing.get("status") or "queued"), True
        raise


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
    if status not in ("completed", "partial_success"):
        return {"jobId": job_id, "status": status, "error": doc.get("error")}
    meta = doc.get("summary_result") or {}
    proposals = _load_chunks(job_id, norm_shop, "proposals", offset=offset, limit=limit)
    statuses = _load_chunks(job_id, norm_shop, "statuses") if offset == 0 else []
    total_proposals = meta.get("totalProposals", len(proposals))
    next_offset = offset + len(proposals)
    return {
        "status": status,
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
