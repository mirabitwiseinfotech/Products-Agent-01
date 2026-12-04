"""Builds collection-level and product-level SEO proposals. Never writes to Shopify."""
from typing import Any, Dict, List, Tuple

from . import gemini_client
from .fallback_generator import collection_fallback, product_fallback
from .quality import assess
from .schemas import ProposeRequest
from .text_utils import clip, escape_html, html_to_text, same_text, slugify

COLLECTION_FIELDS = ["title", "descriptionHtml", "seoTitle", "seoDescription", "handle"]
PRODUCT_FIELDS = ["descriptionHtml", "seoTitle", "seoDescription", "altText", "tags"]
CHUNK = 8


def _chunks(items, size):
    for index in range(0, len(items), size):
        yield items[index:index + size]


def _clean(field, value):
    """Validate / normalise one AI value. Returns None when unusable."""
    if value is None:
        return None
    if field == "tags":
        if not isinstance(value, list):
            return None
        tags, seen = [], set()
        for tag in value:
            tag = html_to_text(tag)[:40]
            if tag and tag.lower() not in seen:
                seen.add(tag.lower())
                tags.append(tag)
        return tags[:8] or None
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if field == "seoTitle":
        return clip(html_to_text(value), 60)
    if field == "seoDescription":
        return clip(html_to_text(value), 155)
    if field == "altText":
        return clip(html_to_text(value), 125)
    if field == "title":
        return clip(html_to_text(value), 255)
    if field == "handle":
        return slugify(value)
    if field == "descriptionHtml":
        if "<script" in value.lower():
            return None
        return value if value.startswith("<") else "<p>%s</p>" % escape_html(value)
    return None


def _ask_ai(kind, items, fields, instructions) -> Dict[str, Dict[str, Any]]:
    if not items or not fields:
        return {}
    prompt = (
        "You are an e-commerce SEO copywriter. Write %s content for a Shopify store.\n"
        "Return ONLY JSON: {\"results\":[{\"id\":\"<same id>\", %s}]}.\n"
        "Rules: seoTitle <= 60 chars, seoDescription <= 155 chars, altText <= 125 chars, "
        "descriptionHtml uses simple <p> HTML, tags is an array of short strings, handle is lowercase-hyphenated. "
        "Do not invent facts, prices or claims. Keep the brand and product meaning unchanged.\n"
        "Only include these fields: %s.\n"
        "Extra instructions from the merchant: %s\n"
        "Items: %s"
    ) % (
        kind,
        ", ".join('"%s": ...' % f for f in fields),
        ", ".join(fields),
        instructions or "none",
        _json(items),
    )
    data = gemini_client.generate_json(prompt)
    results = {}
    if data and isinstance(data.get("results"), list):
        for row in data["results"]:
            if isinstance(row, dict) and row.get("id"):
                results[str(row["id"])] = row
    return results


def _json(value):
    import json
    return json.dumps(value, ensure_ascii=False)


def _differs(field, original, proposed):
    if field == "tags":
        return sorted(t.lower() for t in (original or [])) != sorted(t.lower() for t in (proposed or []))
    if field == "handle":
        return str(original or "").strip().lower() != str(proposed or "").strip().lower()
    if field == "descriptionHtml":
        return not same_text(original, proposed)
    return str(original or "").strip() != str(proposed or "").strip()


def _is_empty(value):
    return not (value if isinstance(value, list) else html_to_text(value))


def build_proposals(req: ProposeRequest) -> Tuple[List[Dict[str, Any]], List[str], bool]:
    proposals: List[Dict[str, Any]] = []
    warnings: List[str] = []
    ai_used = False

    # ---- collections ---------------------------------------------------
    c_fields = [f for f in req.collectionFields if f in COLLECTION_FIELDS]
    for group in _chunks(req.collections, CHUNK):
        ai_rows = _ask_ai(
            "collection",
            [
                {
                    "id": c.id,
                    "title": c.title,
                    "handle": c.handle,
                    "currentDescription": html_to_text(c.descriptionHtml),
                    "currentSeoTitle": c.seoTitle,
                    "currentSeoDescription": c.seoDescription,
                    "sampleProducts": c.productTitles[:10],
                }
                for c in group
            ],
            c_fields,
            req.instructions,
        )
        ai_used = ai_used or bool(ai_rows)
        for c in group:
            fallback = collection_fallback(c)
            originals = {
                "title": c.title, "descriptionHtml": c.descriptionHtml, "seoTitle": c.seoTitle,
                "seoDescription": c.seoDescription, "handle": c.handle,
            }
            for field in c_fields:
                reason = "Rewrite (all fields selected)"
                if req.onlyMissing:
                    reason = assess(field, originals[field], "collection", c.title, req.fillWeak)
                    if not reason:      # existing text is good: keep it
                        continue
                proposed = _clean(field, ai_rows.get(c.id, {}).get(field)) or fallback[field]
                if _differs(field, originals[field], proposed):
                    proposals.append({
                        "id": "%s::%s" % (c.id, field), "scope": "collection", "resourceId": c.id,
                        "resourceTitle": c.title, "collectionId": c.id, "collectionTitle": c.title,
                        "field": field, "original": originals[field], "proposed": proposed, "mediaId": None,
                        "reason": reason,
                    })

    # ---- products ------------------------------------------------------
    p_fields = [f for f in req.productFields if f in PRODUCT_FIELDS]
    work = []
    skipped_alt = 0
    for p in req.products:
        originals = {
            "descriptionHtml": p.descriptionHtml, "seoTitle": p.seoTitle, "seoDescription": p.seoDescription,
            "altText": p.imageAlt, "tags": p.tags,
        }
        wanted = []
        issues = {}
        for field in p_fields:
            if field == "altText" and not p.imageMediaId:
                skipped_alt += 1
                continue
            if req.onlyMissing:
                issue = assess(field, originals[field], "product", p.title, req.fillWeak)
                if not issue:           # existing value is good: keep it
                    continue
                issues[field] = issue
            wanted.append(field)
        if wanted:
            work.append((p, originals, wanted, issues))
    if skipped_alt:
        warnings.append("%d product(s) have no featured image, so image alt text was skipped for them." % skipped_alt)

    for group in _chunks(work, CHUNK):
        all_fields = sorted({f for _, _, wanted, _ in group for f in wanted})
        ai_rows = _ask_ai(
            "product",
            [
                {
                    "id": p.id, "title": p.title, "vendor": p.vendor, "productType": p.productType,
                    "collections": p.collectionTitles, "currentTags": p.tags,
                    "currentDescription": html_to_text(p.descriptionHtml)[:400],
                    "currentSeoTitle": p.seoTitle, "currentSeoDescription": p.seoDescription,
                    "currentAltText": p.imageAlt,
                    "weakOrMissing": issues,   # improve these, keep the true facts of the current text
                }
                for p, _, _, issues in group
            ],
            all_fields,
            req.instructions,
        )
        ai_used = ai_used or bool(ai_rows)
        for p, originals, wanted, issues in group:
            fallback = product_fallback(p, p.collectionTitles)
            for field in wanted:
                proposed = _clean(field, ai_rows.get(p.id, {}).get(field)) or fallback[field]
                if field == "tags":  # tags are only ever added, never removed
                    merged = list(p.tags)
                    have = {t.lower() for t in merged}
                    merged += [t for t in proposed if t.lower() not in have]
                    proposed = merged
                if _differs(field, originals[field], proposed):
                    collection_id = p.collectionIds[0] if p.collectionIds else ""
                    collection_title = p.collectionTitles[0] if p.collectionTitles else ""
                    proposals.append({
                        "id": "%s::%s" % (p.id, field), "scope": "product", "resourceId": p.id,
                        "resourceTitle": p.title, "collectionId": collection_id,
                        "collectionTitle": collection_title, "field": field,
                        "original": originals[field], "proposed": proposed,
                        "mediaId": p.imageMediaId if field == "altText" else None,
                        "reason": issues.get(field) or "Rewrite (all fields selected)",
                    })

    if not ai_used:
        warnings.append("Gemini was not used (no key, quota or network issue) - rule-based text was generated instead.")
    return proposals, warnings, ai_used
