"""Per-product alt text proposal. Reuses alt_text.py; nothing here writes to Shopify."""
from __future__ import annotations

from app.metafield_enrichment import alt_text as base

_PRODUCT_FOR_PROPOSAL = """
query ProductForAltProposal($id: ID!) {
  product(id: $id) {
    id
    title
    productType
    vendor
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


def _to_gid(product_id) -> str:
    value = str(product_id or "").strip()
    return value if value.startswith("gid://") else f"gid://shopify/Product/{value}"


async def prepare_alt_text_for_product(client, *, store, application_id, product_id) -> dict:
    gid = _to_gid(product_id)
    data = await client.graphql(_PRODUCT_FOR_PROPOSAL, {"id": gid})
    product = (data or {}).get("product")
    if not product or product.get("id") != gid:
        return {"found": False, "missing_images": 0, "proposals": []}

    missing = base._missing_images((product.get("media") or {}).get("nodes"))
    if not missing:
        return {"found": True, "missing_images": 0, "proposals": []}

    images = [
        {
            "media_id": i["media_id"],
            "image_url": i["image_url"],
            "current_alt": "",
            "proposed_alt": base.build_alt_text(
                product.get("title"), product.get("productType"), product.get("vendor"), i["position"]
            ),
        }
        for i in missing
    ]
    doc = base.create_alt_text_proposal(
        store=store,
        application_id=application_id,
        product_id=gid,
        product_title=product.get("title"),
        images=images,
    )
    return {"found": True, "missing_images": len(missing), "proposals": [base.serialize(doc)]}