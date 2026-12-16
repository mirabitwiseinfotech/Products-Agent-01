"""Alt text proposals for existing Shopify product images.

Additive and approval-gated:
- nothing is written to Shopify until the merchant approves a proposal;
- only images whose alt text is still empty are written (existing alt text is never overwritten);
- every write is read back from Shopify, and a failed write is never reported as applied.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId

from app.db.mongodb import database

logger = logging.getLogger(__name__)

alt_text_collection = database["alt_text_proposals"]

PENDING = "pending"
APPLYING = "applying"
VERIFIED = "verified"
FAILED = "failed"
REJECTED = "rejected"

_PRODUCTS_QUERY = """
query ProductsForAltText($first: Int!, $after: String) {
  products(first: $first, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes {
      id
      title
      productType
      vendor
      media(first: 10) {
        nodes {
          id
          alt
          mediaContentType
          status
          ... on MediaImage { image { url altText } }
        }
      }
    }
  }
}
"""

_PRODUCT_QUERY = """
query ProductMediaForAltText($id: ID!) {
  product(id: $id) {
    id
    title
    media(first: 50) {
      nodes {
        id
        alt
        mediaContentType
        status
        ... on MediaImage { image { url altText } }
      }
    }
  }
}
"""

_FILE_UPDATE = """
mutation UpdateImageAltText($files: [FileUpdateInput!]!) {
  fileUpdate(files: $files) {
    files { id alt }
    userErrors { field message code }
  }
}
"""


def _now():
    return datetime.now(timezone.utc)


def _clean(value) -> str:
    return " ".join(str(value or "").split())


def _node_alt(node) -> str:
    node = node or {}
    return _clean(node.get("alt") or (node.get("image") or {}).get("altText"))


def build_alt_text(title, product_type=None, vendor=None, index: int = 1) -> str:
    """Neutral alt text from verified product facts only: 5 to 20 words, names the product."""
    title = _clean(title) or "Product"
    ptype = _clean(product_type)
    brand = _clean(vendor)
    suffix = f", image {index}" if index and index > 1 else ""
    base = f"Product photo of {title}"
    full = base
    if ptype and ptype.lower() not in title.lower():
        full += f" ({ptype})"
    if brand and brand.lower() not in full.lower():
        full += f" by {brand}"
    for candidate in (full + suffix, base + suffix):
        if len(candidate.split()) <= 20:
            return candidate[:500]
    short_title = " ".join(title.split()[:14])
    return f"Product photo of {short_title}{suffix}"[:500]


def _missing_images(media_nodes):
    found = []
    position = 0
    for node in media_nodes or []:
        if not isinstance(node, dict) or node.get("mediaContentType") != "IMAGE":
            continue
        position += 1
        if str(node.get("status") or "READY").upper() != "READY":
            continue
        if _node_alt(node):
            continue
        found.append({
            "media_id": node.get("id"),
            "image_url": (node.get("image") or {}).get("url") or "",
            "position": position,
        })
    return found


async def scan_products_missing_alt(client, *, page_size: int = 20, max_pages: int = 60):
    """Return (products_scanned, scan_complete, products_with_alt_less_images)."""
    products = []
    scanned = 0
    after = None
    complete = False
    for _ in range(max_pages):
        data = await client.graphql(_PRODUCTS_QUERY, {"first": page_size, "after": after})
        block = (data or {}).get("products") or {}
        for node in block.get("nodes") or []:
            if not isinstance(node, dict) or not node.get("id"):
                continue
            scanned += 1
            missing = _missing_images((node.get("media") or {}).get("nodes"))
            if missing:
                products.append({
                    "product_id": node.get("id"),
                    "title": node.get("title"),
                    "product_type": node.get("productType"),
                    "vendor": node.get("vendor"),
                    "images": missing,
                })
        page = block.get("pageInfo") or {}
        if not page.get("hasNextPage"):
            complete = True
            break
        after = page.get("endCursor")
    return scanned, complete, products


def serialize(doc) -> dict:
    images = [
        {
            "media_id": i.get("media_id"),
            "image_url": i.get("image_url") or "",
            "current_alt": i.get("current_alt") or "",
            "proposed_alt": i.get("proposed_alt") or "",
        }
        for i in (doc.get("images") or [])
    ]
    created = doc.get("created_at")
    return {
        "proposal_id": str(doc["_id"]),
        "product_id": doc.get("product_id"),
        "title": doc.get("product_title"),
        "status": doc.get("status"),
        "message": doc.get("message"),
        "images": images,
        "image_count": len(images),
        "created_at": created.isoformat() if hasattr(created, "isoformat") else created,
    }


def create_alt_text_proposal(*, store, application_id, product_id, product_title, images) -> dict:
    query = {"store": store, "product_id": product_id, "status": PENDING}
    if application_id:
        query["application_id"] = {"$in": [application_id, None]}
    existing = alt_text_collection.find_one(query)
    if existing:
        return existing
    now = _now()
    doc = {
        "store": store,
        "application_id": application_id,
        "product_id": product_id,
        "product_title": product_title,
        "images": images,
        "status": PENDING,
        "message": None,
        "created_at": now,
        "updated_at": now,
    }
    doc["_id"] = alt_text_collection.insert_one(doc).inserted_id
    return doc


def _blocked_state(store, application_id) -> dict:
    query = {"store": store, "status": {"$in": [REJECTED, FAILED]}}
    if application_id:
        query["application_id"] = {"$in": [application_id, None]}
    state = {}
    for d in alt_text_collection.find(query, {"product_id": 1, "status": 1}).sort("updated_at", 1):
        state[d.get("product_id")] = d.get("status")
    return state


async def prepare_alt_text_batch(client, *, store, application_id, batch_limit: int = 10) -> dict:
    """Scan live products, then create (or reuse) pending proposals for up to batch_limit of them."""
    scanned, complete, products = await scan_products_missing_alt(client)
    blocked = _blocked_state(store, application_id)

    open_products = []
    failed_products = []
    rejected_count = 0
    for p in products:
        state = blocked.get(p["product_id"])
        if state == REJECTED:
            rejected_count += 1
        elif state == FAILED:
            failed_products.append(p)
        else:
            open_products.append(p)

    batch = open_products[:batch_limit]
    items = []
    for p in batch:
        images = [
            {
                "media_id": i["media_id"],
                "image_url": i["image_url"],
                "current_alt": "",
                "proposed_alt": build_alt_text(p["title"], p["product_type"], p["vendor"], i["position"]),
            }
            for i in p["images"]
        ]
        doc = create_alt_text_proposal(
            store=store,
            application_id=application_id,
            product_id=p["product_id"],
            product_title=p["title"],
            images=images,
        )
        items.append(serialize(doc))

    failed_items = []
    for p in failed_products:
        query = {"store": store, "product_id": p["product_id"], "status": FAILED}
        if application_id:
            query["application_id"] = {"$in": [application_id, None]}
        doc = alt_text_collection.find_one(query, sort=[("updated_at", -1)])
        if doc:
            failed_items.append(serialize(doc))

    return {
        "total_inspected": scanned,
        "scan_complete": complete,
        "missing_products": len(products),
        "waiting": max(0, len(open_products) - len(batch)),
        "rejected_count": rejected_count,
        "failed_count": len(failed_items),
        "proposals": items + failed_items,
    }


def _load(store, application_id, proposal_id) -> dict:
    try:
        oid = ObjectId(str(proposal_id))
    except (InvalidId, TypeError):
        raise ValueError("Invalid proposal ID.")
    query = {"_id": oid, "store": store}
    if application_id:
        query["application_id"] = {"$in": [application_id, None]}
    doc = alt_text_collection.find_one(query)
    if not doc:
        raise ValueError("Proposal not found.")
    return doc


async def _fetch_product(client, product_gid):
    data = await client.graphql(_PRODUCT_QUERY, {"id": product_gid})
    product = (data or {}).get("product")
    if not product or product.get("id") != product_gid:
        return None
    return product


def _fail(message, results) -> dict:
    return {"status": FAILED, "verified": False, "message": message, "image_results": results}


def _live_media(product) -> dict:
    nodes = ((product or {}).get("media") or {}).get("nodes") or []
    return {n.get("id"): n for n in nodes if isinstance(n, dict)}


async def _apply(client, doc) -> dict:
    product_gid = doc.get("product_id")
    product = await _fetch_product(client, product_gid)
    if product is None:
        return _fail("Shopify could not find this product. It may have been deleted.", [])

    live = _live_media(product)
    to_write = {}
    results = []
    for image in doc.get("images") or []:
        media_id = image.get("media_id")
        proposed = _clean(image.get("proposed_alt"))
        node = live.get(media_id)
        if not media_id or not proposed:
            results.append({"media_id": media_id, "status": "skipped", "message": "No alt text proposed."})
        elif node is None:
            results.append({"media_id": media_id, "status": "missing", "message": "This image no longer exists on the product."})
        elif _node_alt(node):
            results.append({"media_id": media_id, "status": "already_has_alt", "message": "Image already has alt text; it was not changed."})
        else:
            to_write[media_id] = proposed

    if not to_write:
        if any(r["status"] == "missing" for r in results):
            return _fail("None of the images in this proposal exist on the product any more.", results)
        return {
            "status": VERIFIED,
            "verified": True,
            "message": "These images already have alt text. Nothing needed to change.",
            "image_results": results,
            "applied_count": 0,
        }

    data = await client.graphql(_FILE_UPDATE, {"files": [{"id": m, "alt": a} for m, a in to_write.items()]})
    errors = ((data or {}).get("fileUpdate") or {}).get("userErrors") or []
    if errors:
        detail = "; ".join(_clean(e.get("message")) for e in errors if isinstance(e, dict))
        return _fail("Shopify rejected the alt text update: " + (detail or "unknown error"), results)

    bad = list(to_write)
    for _ in range(4):
        fresh = await _fetch_product(client, product_gid)
        live = _live_media(fresh) if fresh else {}
        bad = [m for m, a in to_write.items() if _node_alt(live.get(m)) != a]
        if not bad:
            break
        await asyncio.sleep(1.0)

    for media_id in to_write:
        results.append({
            "media_id": media_id,
            "status": "unverified" if media_id in bad else "verified",
        })
    if bad:
        return _fail(
            f"Shopify did not confirm the alt text for {len(bad)} of {len(to_write)} image(s). "
            "Nothing was marked as applied.",
            results,
        )
    return {
        "status": VERIFIED,
        "verified": True,
        "message": f"Alt text applied and verified in Shopify for {len(to_write)} image(s).",
        "image_results": results,
        "applied_count": len(to_write),
    }


async def apply_alt_text_proposal(client, *, store, application_id, proposal_id) -> dict:
    doc = _load(store, application_id, proposal_id)
    status = doc.get("status")
    if status == VERIFIED:
        return {"status": VERIFIED, "verified": True, "idempotent": True,
                "message": "Alt text was already applied and verified."}
    if status == REJECTED:
        raise ValueError("This proposal was rejected and cannot be applied.")
    if status == APPLYING:
        raise ValueError("This proposal is already being applied.")

    claim = alt_text_collection.update_one(
        {"_id": doc["_id"], "status": {"$in": [PENDING, FAILED]}},
        {"$set": {"status": APPLYING, "updated_at": _now()}},
    )
    if claim.modified_count != 1:
        raise ValueError("This proposal is no longer pending.")

    try:
        result = await _apply(client, doc)
    except Exception as exc:
        logger.exception("Alt text apply failed for proposal %s", proposal_id)
        result = _fail(str(exc) or "Could not apply alt text to Shopify.", [])

    update = {
        "status": result["status"],
        "message": result.get("message"),
        "image_results": result.get("image_results") or [],
        "updated_at": _now(),
    }
    if result["status"] == VERIFIED:
        update["verified_at"] = _now()
    alt_text_collection.update_one({"_id": doc["_id"]}, {"$set": update})
    return {**result, "proposal_id": str(doc["_id"])}


def reject_alt_text_proposal(*, store, application_id, proposal_id) -> dict:
    doc = _load(store, application_id, proposal_id)
    if doc.get("status") == VERIFIED:
        raise ValueError("This proposal was already applied and cannot be rejected.")
    alt_text_collection.update_one(
        {"_id": doc["_id"], "status": {"$in": [PENDING, FAILED]}},
        {"$set": {"status": REJECTED, "updated_at": _now()}},
    )
    return {"status": REJECTED, "verified": None,
            "message": "Alt text proposal rejected. Nothing changed in Shopify.",
            "proposal_id": str(doc["_id"])}
