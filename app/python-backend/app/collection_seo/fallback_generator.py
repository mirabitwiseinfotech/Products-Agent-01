"""Rule-based proposals, used when Gemini is unavailable or returns a bad value for a field."""
from .text_utils import clip, escape_html, html_to_text, slugify


def collection_fallback(collection):
    title = html_to_text(collection.title) or "Collection"
    return {
        "title": title,
        "descriptionHtml": "<p>Explore our curated %s collection, featuring quality selections crafted for everyday needs.</p>"
        % escape_html(title),
        "seoTitle": clip("%s | Shop Online" % title, 60),
        "seoDescription": clip(
            "Browse %s products selected for quality and value. Discover the full collection and find your favourites today."
            % title,
            155,
        ),
        "handle": slugify(title),
    }


def product_fallback(product, collection_titles):
    title = html_to_text(product.title) or "Product"
    context = collection_titles[0] if collection_titles else (product.productType or "")
    brand = (product.vendor or "").strip()

    seo_title = "%s | %s" % (title, brand) if brand and brand.lower() not in title.lower() else title
    description = "Shop %s" % title
    if context:
        description += " from our %s range" % context
    description += ". Quality you can trust, ready to order online today."

    alt = title if not context else "%s (%s) - product view" % (title, context)

    tags, seen = [], set()
    for candidate in [product.productType, brand] + list(collection_titles):
        candidate = html_to_text(candidate)
        if candidate and candidate.lower() not in seen:
            seen.add(candidate.lower())
            tags.append(candidate)

    return {
        "descriptionHtml": "<p>%s is part of our %s collection. A great choice for everyday enjoyment.</p>"
        % (escape_html(title), escape_html(context or "curated")),
        "seoTitle": clip(seo_title, 60),
        "seoDescription": clip(description, 155),
        "altText": clip(alt, 125),
        "tags": tags[:6],
    }
