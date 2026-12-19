"""
Helper functions and utilities for Agent Chat API.

Provides argument introspection, message persistence, dynamic symbol resolution
for test compatibility/monkeypatching, and catalog issue request handling.
"""

import inspect
import logging
import sys

from pymongo.errors import PyMongoError

from app.agent.catalog.issue_report import build_issue_report
from app.agent.task_manager import (
    create_task,
    save_message,
    update_task,
)
from app.agent.tools import audit_catalog_tool
from app.shopify.client import ShopifyClient, ShopifyProductScanError

logger = logging.getLogger(__name__)


def get_chat_symbol(name: str, fallback=None, local_globals=None):
    """
    Resolve a symbol dynamically to support test monkeypatching.

    Checks (in priority order):
    1. local_globals (if provided and symbol was modified from default)
    2. app.api.v1.agent_chat module attributes (where tests apply monkeypatches)
    3. fallback / default callable
    """
    if local_globals is not None:
        local_val = local_globals.get(name)
        if local_val is not None and local_val is not fallback:
            return local_val

    facade = sys.modules.get("app.api.v1.agent_chat")
    if facade is not None and hasattr(facade, name):
        return getattr(facade, name)

    return fallback


def _call(fn, *args, **kwargs):
    """Invoke callable passing only kwargs accepted by its signature."""
    try:
        sig = inspect.signature(fn)
        has_var = any(
            p.kind == inspect.Parameter.VAR_KEYWORD
            for p in sig.parameters.values()
        )
        if not has_var:
            kwargs = {k: v for k, v in kwargs.items() if k in sig.parameters}
    except (ValueError, TypeError):
        pass
    return fn(*args, **kwargs)


async def _call_async(fn, *args, **kwargs):
    """Invoke async callable passing only kwargs accepted by its signature."""
    try:
        sig = inspect.signature(fn)
        has_var = any(
            p.kind == inspect.Parameter.VAR_KEYWORD
            for p in sig.parameters.values()
        )
        if not has_var:
            kwargs = {k: v for k, v in kwargs.items() if k in sig.parameters}
    except (ValueError, TypeError):
        pass
    return await fn(*args, **kwargs)


def _save_simple_chat_message(
    conversation_id: str,
    role: str,
    message: str,
    application_id: str,
    shop_domain: str | None = None,
    data: dict | None = None,
):
    save_fn = get_chat_symbol("save_message", save_message, globals())
    _call(
        save_fn,
        task_id=None,
        role=role,
        content=message,
        conversation_id=conversation_id,
        application_id=application_id,
        shop_domain=shop_domain,
        data=data,
    )


async def _answer_catalog_issue_request(
    message: str,
    conversation_id: str,
    intent: str,
    application_id: str,
    shop_domain: str | None = None,
    shopify_client: ShopifyClient | None = None,
):
    """Answer catalog issue requests using a fresh, paginated Shopify scan."""
    create_task_fn = get_chat_symbol("create_task", create_task, globals())
    save_message_fn = get_chat_symbol("save_message", save_message, globals())
    update_task_fn = get_chat_symbol("update_task", update_task, globals())
    audit_catalog_tool_fn = get_chat_symbol("audit_catalog_tool", audit_catalog_tool, globals())
    build_issue_report_fn = get_chat_symbol("build_issue_report", build_issue_report, globals())

    plan = {
        "task_type": intent,
        "scope": "all_products",
        "product_id": None,
        "goals": ["Inspect live Shopify product readiness and issues"],
        "requires_research": False,
        "requires_merchant_approval": False,
    }

    task_id = _call(
        create_task_fn,
        merchant_message=message,
        plan=plan,
        conversation_id=conversation_id,
        application_id=application_id,
        shop_domain=shop_domain,
    )

    _call(
        save_message_fn,
        task_id,
        "merchant",
        message,
        conversation_id=conversation_id,
        application_id=application_id,
        shop_domain=shop_domain,
    )

    _call(
        update_task_fn,
        task_id,
        "auditing",
        application_id=application_id,
        shop_domain=shop_domain,
    )

    def save_scan_progress(progress):
        _call(
            update_task_fn,
            task_id,
            "auditing",
            {
                "task_type": intent,
                "message": "Scanning live Shopify products.",
                "scan_progress": progress,
                "shopify_updated": False,
            },
            application_id=application_id,
            shop_domain=shop_domain,
        )

    try:
        report = await _call_async(
            audit_catalog_tool_fn,
            progress_callback=save_scan_progress,
            shopify_client=shopify_client,
            shop_domain=shop_domain,
            application_id=application_id,
        )

        if not isinstance(report.get("results"), list):
            raise ValueError(
                "The live Shopify scan did not return product rows."
            )

        result = build_issue_report_fn(report, intent, message)
        result["audit_id"] = report.get("audit_id")
        reply = result["message"]

        _call(
            update_task_fn,
            task_id,
            "completed",
            result,
            application_id=application_id,
            shop_domain=shop_domain,
        )

        response_status = "completed" if result["scan_complete"] else "partial"

    except PyMongoError:
        logger.exception("Catalog audit report could not be saved to MongoDB")
        reply = (
            "The live Shopify scan could not be saved to MongoDB, so no "
            "complete count or product list is available."
        )
        result = {
            "task_type": intent,
            "message": reply,
            "error_code": "catalog_audit_persistence_failed",
            "shopify_updated": False,
        }
        _call(
            update_task_fn,
            task_id,
            "failed",
            result,
            application_id=application_id,
            shop_domain=shop_domain,
        )
        response_status = "failed"

    except (RuntimeError, ValueError, ShopifyProductScanError):
        logger.exception("Catalog issue request failed")
        reply = (
            "I couldn't complete the live Shopify catalog request. "
            "No complete count or product list is available; check the "
            "backend logs and try again."
        )
        result = {
            "task_type": intent,
            "message": reply,
            "error_code": "catalog_scan_unavailable",
            "shopify_updated": False,
        }
        _call(
            update_task_fn,
            task_id,
            "failed",
            result,
            application_id=application_id,
            shop_domain=shop_domain,
        )
        response_status = "failed"

    _call(
        save_message_fn,
        task_id,
        "agent",
        reply,
        conversation_id=conversation_id,
        data=result,
        application_id=application_id,
        shop_domain=shop_domain,
    )

    return {
        "task_id": task_id,
        "conversation_id": conversation_id,
        "status": response_status,
        "plan": plan,
        "result": result,
    }


# Products whose category suggestion failed recently; skipped so they cannot block later batches.
_CATEGORY_SKIP: dict = {}
_CATEGORY_SKIP_SECONDS = 1800


async def _answer_missing_category_request(
    message: str,
    conversation_id: str,
    intent: str,
    application_id: str,
    shop_domain: str | None = None,
    shopify_client: ShopifyClient | None = None,
    product_ids: list[str] | None = None,
):
    """Find live uncategorized products and propose Shopify taxonomy categories for approval."""
    from app.core.config import settings
    from app.metafield_enrichment.category import is_uncategorized, suggest_category
    from app.metafield_enrichment.proposals import create_category_proposal, serialize
    from app.schemas.shopify_connection import normalize_shop_domain

    create_task_fn = get_chat_symbol("create_task", create_task, globals())
    save_message_fn = get_chat_symbol("save_message", save_message, globals())
    update_task_fn = get_chat_symbol("update_task", update_task, globals())

    plan = {
        "task_type": intent,
        "scope": "all_products",
        "product_id": None,
        "goals": [
            "Find products missing a Shopify product category or marked Uncategorized",
            "Generate Shopify standard taxonomy category proposals for merchant approval",
        ],
        "requires_research": False,
        "requires_merchant_approval": True,
    }

    task_id = _call(
        create_task_fn,
        merchant_message=message,
        plan=plan,
        conversation_id=conversation_id,
        application_id=application_id,
        shop_domain=shop_domain,
    )

    _call(
        save_message_fn,
        task_id,
        "merchant",
        message,
        conversation_id=conversation_id,
        application_id=application_id,
        shop_domain=shop_domain,
    )

    _call(
        update_task_fn,
        task_id,
        "auditing",
        application_id=application_id,
        shop_domain=shop_domain,
    )

    def save_scan_progress(progress):
        _call(
            update_task_fn,
            task_id,
            "auditing",
            {
                "task_type": intent,
                "message": "Scanning live Shopify products for missing categories.",
                "scan_progress": progress,
                "shopify_updated": False,
            },
            application_id=application_id,
            shop_domain=shop_domain,
        )

    try:
        if shopify_client is None:
            raise ValueError("No Shopify client is available for this store.")

        scan_result = await _call_async(
            shopify_client.scan_all_products,
            progress_callback=save_scan_progress,
        )
        products = scan_result.get("products") if isinstance(scan_result, dict) else None
        if not isinstance(products, list):
            raise ValueError("The live Shopify scan did not return product rows.")

        scan_metadata = scan_result.get("scan_metadata") or {}
        scanned_count = int(scan_metadata.get("scanned_count") or len(products))
        scan_complete = bool(scan_metadata.get("scan_complete", True))
        store = normalize_shop_domain(shop_domain) if shop_domain else settings.SHOPIFY_STORE_DOMAIN

        uncategorized_products = [
            product for product in products
            if isinstance(product, dict) and is_uncategorized(product.get("category"))
        ]

        if product_ids:
            _wanted = {str(p).split('/')[-1] for p in product_ids}
            uncategorized_products = [
                p for p in uncategorized_products
                if str(p.get('id') or '').split('/')[-1] in _wanted
            ]

        import asyncio

        _batch_limit = 10
        _gate = asyncio.Semaphore(4)
        existing_by_product = {}
        try:
            from app.metafield_enrichment.proposals import list_category_proposals
            for d in list_category_proposals(store=store, application_id=application_id, status="pending", limit=500):
                existing_by_product.setdefault(d.get("product_id"), d)
        except Exception:
            logger.exception("Could not load existing pending category proposals")

        async def _suggest(prod):
            async with _gate:
                try:
                    return await asyncio.wait_for(
                        suggest_category(shopify_client, prod, prod.get("category")), timeout=45
                    )
                except Exception:
                    logger.exception("Category suggestion failed for one product")
                    return {"status": "error", "reason": "Category suggestion failed for this product."}

        import time as _time

        _now = _time.time()
        _skip = _CATEGORY_SKIP.setdefault((store, application_id), {})
        for _stale in [k for k, v in _skip.items() if v < _now]:
            del _skip[_stale]
        rejected_ids = set()
        try:
            for d in list_category_proposals(store=store, application_id=application_id, status="rejected", limit=500):
                rejected_ids.add(d.get("product_id"))
        except Exception:
            logger.exception("Could not load rejected category proposals")

        # category-retry: an explicit retry reprocesses skipped and rejected products
        import re as _re
        if _re.search(r"\b(?:retry|try again)\b", message or "", _re.I):
            _skip.clear()
            rejected_ids = set()

        suggestions = {}
        candidates = []
        for prod in uncategorized_products:
            pid_ = prod.get("id")
            old = existing_by_product.get(pid_)
            if old and isinstance(old.get("proposed"), dict):
                suggestions[id(prod)] = {
                    "status": "suggested", "category": old["proposed"],
                    "confidence": old.get("confidence"), "reason": old.get("reason"),
                }
            elif pid_ in rejected_ids or pid_ in _skip:
                suggestions[id(prod)] = {
                    "status": "skipped",
                    "reason": ("Skipped: you rejected the earlier category suggestion. Type 'retry' to get a new one." if pid_ in rejected_ids else "Skipped: no reliable suggestion was found recently. Type 'retry' to try again now."),
                }
            else:
                candidates.append(prod)

        prepared = 0
        pos = 0
        attempts = 0
        while prepared < _batch_limit and pos < len(candidates) and attempts < 30:
            chunk = candidates[pos: pos + (_batch_limit - prepared)]
            pos += len(chunk)
            attempts += len(chunk)
            for prod, res in zip(chunk, await asyncio.gather(*[_suggest(p) for p in chunk])):
                suggestions[id(prod)] = res
                if res.get("status") == "suggested":
                    prepared += 1
                else:
                    _skip[prod.get("id")] = _now + _CATEGORY_SKIP_SECONDS

        items = []
        stored_proposals = []
        for product in uncategorized_products:
            current_category = product.get("category")
            suggestion = suggestions.get(id(product)) or {
                "status": "not_requested",
                "reason": "Not processed yet; ask again for the next batch.",
            }
            proposed_category = None
            proposal_id = None
            if suggestion.get("status") == "suggested":
                proposed_category = suggestion.get("category")
                doc = None
                try:
                    from app.metafield_enrichment.proposals import list_category_proposals as _list_cat
                    _num = str(product.get('id') or '').split('/')[-1]
                    doc = next((d for d in _list_cat(store=store, application_id=application_id, status='pending', limit=200) if str(d.get('product_id') or '').split('/')[-1] == _num), None)
                except Exception:
                    doc = None
                if doc is None:
                    doc = create_category_proposal(
                        store=store,
                        application_id=application_id,
                        product_id=product.get("id"),
                        product_title=product.get("title"),
                        current_category=current_category,
                        suggestion=suggestion,
                    )
                serialized = serialize(doc)
                proposal_id = serialized.get("proposal_id")
                proposed_category = serialized.get('proposed') or proposed_category
                stored_proposals.append(serialized)

            items.append({
                "product_id": product.get("id"),
                "title": product.get("title"),
                "current_category": current_category,
                "suggestion_status": suggestion.get("status"),
                "proposed_category": proposed_category,
                "confidence": suggestion.get("confidence"),
                "reason": suggestion.get("reason"),
                "proposal_id": proposal_id,
                "requires_approval": True,
            })

        if not uncategorized_products:
            reply = (
                f"I inspected {scanned_count} live Shopify products and found no products "
                "missing a Shopify product category or marked Uncategorized."
            )
        else:
            reply = (
                f"I found {len(uncategorized_products)} uncategorized or missing-category "
                f"product(s) out of {scanned_count} inspected, and prepared {len(stored_proposals)} "
                "Shopify category proposal(s) for your approval. No Shopify changes have been applied."
                + (
                    f" {sum(1 for i in items if i['suggestion_status'] == 'not_requested')} more are waiting; ask again to prepare the next batch."
                    if any(i["suggestion_status"] == "not_requested" for i in items) else ""
                )
            )

        if product_ids and not uncategorized_products:
            _wanted_one = {str(x).split("/")[-1] for x in product_ids}
            _match = next(
                (x for x in products
                 if isinstance(x, dict) and str(x.get("id") or "").split("/")[-1] in _wanted_one),
                None,
            )
            if _match:
                _cat = _match.get("category") if isinstance(_match.get("category"), dict) else {}
                _cat_name = _cat.get("fullName") or _cat.get("name") or "a Shopify category"
                reply = f"{_match.get('title')} already has a Shopify category ({_cat_name}). Nothing to fix."
            else:
                reply = "I could not find that product in the live Shopify scan."

        # natural-category-reply
        skipped_count = sum(
            1 for i in items if i["suggestion_status"] not in ("suggested", "not_requested")
        )
        if not uncategorized_products and scan_complete and scanned_count and not product_ids:
            reply = (
                "Good news: every product has a Shopify category. "
                f"I checked {scanned_count} products, so there is nothing to fix here."
            )
        elif skipped_count:
            reply += (
                f" {skipped_count} product(s) have no proposal "
                "(rejected before, or no suggestion was available). Type 'retry' to try them again."
            )
            _why = "; ".join(
                f"{i.get('title')}: {i.get('reason')}"
                for i in items
                if i["suggestion_status"] not in ("suggested", "not_requested") and i.get("reason")
            )[:400]
            if _why:
                reply += f" Details: {_why}"

        result = {
            "task_type": intent,
            "title": "Products Missing Shopify Category",
            "message": reply,
            "uncategorized_count": len(uncategorized_products),
            "proposed_count": len(stored_proposals),
            "total_inspected": scanned_count,
            "scanned_count": scanned_count,
            "total_count": scan_metadata.get("total_count"),
            "pages_fetched": scan_metadata.get("pages_fetched"),
            "progress_percent": scan_metadata.get("progress_percent"),
            "pagination_complete": scan_metadata.get("pagination_complete"),
            "scan_complete": scan_complete,
            "scan_error": scan_metadata.get("scan_error"),
            "scan_error_type": scan_metadata.get("scan_error_type"),
            "scan_warnings": scan_metadata.get("scan_warnings") or [],
            "products": items,
            "proposals": stored_proposals,
            "shopify_updated": False,
            "approval_required": bool(stored_proposals),
            "requires_approval": True,
        }

        _call(
            update_task_fn,
            task_id,
            "completed",
            result,
            application_id=application_id,
            shop_domain=shop_domain,
        )
        response_status = "completed" if scan_complete else "partial"

    except PyMongoError:
        logger.exception("Category proposals could not be saved to MongoDB")
        reply = (
            "The live Shopify scan completed, but category proposals could not be saved to MongoDB."
        )
        result = {
            "task_type": intent,
            "message": reply,
            "error_code": "category_proposal_persistence_failed",
            "shopify_updated": False,
        }
        _call(
            update_task_fn,
            task_id,
            "failed",
            result,
            application_id=application_id,
            shop_domain=shop_domain,
        )
        response_status = "failed"

    except (RuntimeError, ValueError, ShopifyProductScanError):
        logger.exception("Missing category request failed")
        reply = (
            "I couldn't complete the live Shopify missing-category request. "
            "Check the backend logs and try again."
        )
        result = {
            "task_type": intent,
            "message": reply,
            "error_code": "missing_category_scan_unavailable",
            "shopify_updated": False,
        }
        _call(
            update_task_fn,
            task_id,
            "failed",
            result,
            application_id=application_id,
            shop_domain=shop_domain,
        )
        response_status = "failed"

    _call(
        save_message_fn,
        task_id,
        "agent",
        reply,
        conversation_id=conversation_id,
        data=result,
        application_id=application_id,
        shop_domain=shop_domain,
    )

    return {
        "task_id": task_id,
        "conversation_id": conversation_id,
        "status": response_status,
        "plan": plan,
        "result": result,
    }


async def _answer_missing_alt_text_request(
    message: str,
    conversation_id: str,
    intent: str,
    application_id: str,
    shop_domain: str | None = None,
    shopify_client: ShopifyClient | None = None,
    product_ids: list[str] | None = None,
):
    """Find live product images without alt text and propose alt text for merchant approval."""
    from app.core.config import settings
    from app.metafield_enrichment.alt_text import prepare_alt_text_batch
    from app.schemas.shopify_connection import normalize_shop_domain

    create_task_fn = get_chat_symbol("create_task", create_task, globals())
    save_message_fn = get_chat_symbol("save_message", save_message, globals())
    update_task_fn = get_chat_symbol("update_task", update_task, globals())

    plan = {
        "task_type": intent,
        "scope": "all_products",
        "product_id": None,
        "goals": [
            "Find product images that have no alt text",
            "Propose alt text for merchant approval and apply it to the existing images only after approval",
        ],
        "requires_research": False,
        "requires_merchant_approval": True,
    }

    task_id = _call(
        create_task_fn,
        merchant_message=message,
        plan=plan,
        conversation_id=conversation_id,
        application_id=application_id,
        shop_domain=shop_domain,
    )
    _call(
        save_message_fn,
        task_id,
        "merchant",
        message,
        conversation_id=conversation_id,
        application_id=application_id,
        shop_domain=shop_domain,
    )
    _call(
        update_task_fn,
        task_id,
        "auditing",
        application_id=application_id,
        shop_domain=shop_domain,
    )

    response_status = "completed"
    try:
        if shopify_client is None:
            raise ValueError("No Shopify client is available for this store.")
        store = normalize_shop_domain(shop_domain) if shop_domain else settings.SHOPIFY_STORE_DOMAIN
        if product_ids:
            from app.metafield_enrichment.alt_text_single import prepare_alt_text_for_product
            _single_proposals = []
            _single_missing = 0
            for _pid in product_ids:
                _one = await prepare_alt_text_for_product(
                    shopify_client, store=store, application_id=application_id, product_id=_pid
                )
                _single_proposals.extend(_one.get('proposals') or [])
                if _one.get('missing_images'):
                    _single_missing += 1
            batch = {
                'total_inspected': len(product_ids), 'scan_complete': True,
                'missing_products': _single_missing, 'waiting': 0,
                'failed_count': 0, 'rejected_count': 0, 'proposals': _single_proposals,
            }
        else:
            batch = await prepare_alt_text_batch(
                shopify_client,
                store=store,
                application_id=application_id,
                batch_limit=10,
            )
        alt_proposals = batch.get("proposals") or []
        pending = [p for p in alt_proposals if p.get("status") == "pending"]
        missing_products = int(batch.get("missing_products") or 0)
        scanned = int(batch.get("total_inspected") or 0)
        waiting = int(batch.get("waiting") or 0)
        failed_count = int(batch.get("failed_count") or 0)
        rejected_count = int(batch.get("rejected_count") or 0)

        if missing_products == 0:
            reply = (
                f"I inspected {scanned} live Shopify products and every product image "
                "already has alt text."
            )
        else:
            reply = (
                f"I found {missing_products} product(s) with images that have no alt text, out of "
                f"{scanned} inspected, and prepared {len(pending)} alt text proposal(s) for your approval. "
                "Alt text is added to the existing images only. No new images are generated and "
                "nothing has been changed in Shopify."
            )
            if waiting:
                reply += f" {waiting} more are waiting for the next batch."
            if failed_count:
                reply += f" {failed_count} earlier update(s) failed and can be retried."
            if rejected_count:
                reply += f" {rejected_count} product(s) rejected before are skipped."

        result = {
            "task_type": intent,
            "title": "Products With Images Missing Alt Text",
            "message": reply,
            "missing_products": missing_products,
            "total_inspected": scanned,
            "scan_complete": bool(batch.get("scan_complete")),
            "waiting": waiting,
            "failed_count": failed_count,
            "rejected_count": rejected_count,
            "alt_proposals": alt_proposals,
            "shopify_updated": False,
            "requires_approval": True,
        }
        _call(
            update_task_fn,
            task_id,
            "completed",
            result,
            application_id=application_id,
            shop_domain=shop_domain,
        )
        response_status = "completed" if batch.get("scan_complete") else "partial"

    except PyMongoError:
        logger.exception("Alt text proposals could not be saved to MongoDB")
        reply = "The live Shopify scan completed, but alt text proposals could not be saved to MongoDB."
        result = {
            "task_type": intent,
            "message": reply,
            "error_code": "alt_text_proposal_persistence_failed",
            "shopify_updated": False,
        }
        _call(update_task_fn, task_id, "failed", result, application_id=application_id, shop_domain=shop_domain)
        response_status = "failed"

    except Exception:
        logger.exception("Missing alt text request failed")
        reply = (
            "I couldn't complete the live Shopify alt text request. "
            "Check the backend logs and try again."
        )
        result = {
            "task_type": intent,
            "message": reply,
            "error_code": "alt_text_scan_unavailable",
            "shopify_updated": False,
        }
        _call(update_task_fn, task_id, "failed", result, application_id=application_id, shop_domain=shop_domain)
        response_status = "failed"

    _call(
        save_message_fn,
        task_id,
        "agent",
        reply,
        conversation_id=conversation_id,
        data=result,
        application_id=application_id,
        shop_domain=shop_domain,
    )

    return {
        "task_id": task_id,
        "conversation_id": conversation_id,
        "status": response_status,
        "plan": plan,
        "result": result,
    }


__all__ = [
    "_answer_missing_alt_text_request",
    "get_chat_symbol",
    "_call",
    "_call_async",
    "_save_simple_chat_message",
    "_answer_catalog_issue_request",
    "_answer_missing_category_request",
]
