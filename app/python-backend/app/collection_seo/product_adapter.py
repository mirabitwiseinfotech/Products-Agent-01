"""Turns the flat collection-page product payload into the Shopify-shaped dict the Product Agent expects."""
from typing import Any, Dict, List


def media_list(p) -> List[Dict[str, Any]]:
    items = [
        {"mediaId": m.mediaId, "url": m.url, "alt": m.alt or "", "position": m.position or (i + 1)}
        for i, m in enumerate(getattr(p, "media", None) or [])
    ]
    if not items and p.imageMediaId:
        items = [{"mediaId": p.imageMediaId, "url": "", "alt": p.imageAlt or "", "position": 1}]
    return items


def to_shopify_product(p) -> Dict[str, Any]:
    media = media_list(p)
    product: Dict[str, Any] = {
        "id": p.id,
        "title": p.title,
        "handle": p.handle,
        "descriptionHtml": p.descriptionHtml,
        "tags": list(p.tags),
        "productType": p.productType,
        "vendor": p.vendor,
        "seo": {"title": p.seoTitle, "description": p.seoDescription},
        "images": {"nodes": [{"id": m["mediaId"], "url": m["url"], "altText": m["alt"]} for m in media]},
        "media": {"nodes": [{"id": m["mediaId"], "alt": m["alt"], "image": {"url": m["url"]}} for m in media]},
        "variants": {"nodes": []},
        "metafields": {"nodes": []},
        "collections": {"nodes": [{"id": cid, "title": t} for cid, t in zip(p.collectionIds, p.collectionTitles)]},
    }
    if media and media[0]["url"]:
        product["featuredImage"] = {"url": media[0]["url"]}
    category = getattr(p, "category", None)
    if category is not None:  # key only present when the caller sent it: the audit skips category otherwise
        product["category"] = {"id": category.id, "name": category.name, "fullName": category.fullName}
    return product