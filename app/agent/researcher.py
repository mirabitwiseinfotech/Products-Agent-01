
import asyncio
import ipaddress
import json
import socket

from html.parser import HTMLParser
from urllib.parse import urlparse

import httpx

from app.agent.ai_providers.provider_manager import get_provider_manager
from app.agent.ai_providers.provider_errors import ProviderGenerationError
from app.core.config import settings


# --------------------------------------------------
# WEBSITE SOURCE INSPECTION
# --------------------------------------------------

class PageTextParser(HTMLParser):
    """Extract readable text from HTML pages."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip_content = False

    def handle_starttag(self, tag, attrs):
        if tag.lower() in ("script", "style", "noscript", "svg"):
            self.skip_content = True

    def handle_endtag(self, tag):
        if tag.lower() in ("script", "style", "noscript", "svg"):
            self.skip_content = False

    def handle_data(self, data):
        if not self.skip_content:
            text = data.strip()

            if text:
                self.parts.append(text)


def _is_safe_public_url(url):
    """
    Reject local, private and non-standard destinations.

    Note: DNS validation alone does not fully prevent DNS
    rebinding. Production deployment should also enforce
    outbound network restrictions.
    """

    try:
        parsed = urlparse(url)

        if parsed.scheme not in ("http", "https"):
            return False

        if not parsed.hostname:
            return False

        if parsed.username or parsed.password:
            return False

        if parsed.port not in (None, 80, 443):
            return False

        hostname = parsed.hostname.lower()

        if (
            hostname == "localhost"
            or hostname.endswith(".localhost")
            or hostname.endswith(".local")
        ):
            return False

        addresses = socket.getaddrinfo(
            hostname,
            parsed.port or (
                443 if parsed.scheme == "https" else 80
            ),
            type=socket.SOCK_STREAM,
        )

        if not addresses:
            return False

        for address in addresses:
            ip = ipaddress.ip_address(address[4][0])

            if not ip.is_global:
                return False

        return True

    except (ValueError, OSError, socket.gaierror):
        return False


async def _inspect_source_page(source):
    """Fetch and extract text from one public research source."""

    url = source.get("url", "")

    result = {
        **source,
        "fetch_status": "unavailable",
        "page_content": "",
    }

    if not isinstance(url, str):
        result["fetch_status"] = "blocked"
        return result

    if not _is_safe_public_url(url):
        result["fetch_status"] = "blocked"
        return result

    try:
        async with httpx.AsyncClient(
            timeout=10.0,
            follow_redirects=False,
            trust_env=False,
            headers={
                "User-Agent": "ShopifyCommerceReadinessAgent/1.0"
            },
        ) as http_client:

            response = await http_client.get(url)

        if response.status_code != 200:
            return result

        content_type = response.headers.get(
            "content-type", ""
        ).lower()

        if "text/html" not in content_type:
            return result

        parser = PageTextParser()
        parser.feed(response.text)

        page_text = " ".join(parser.parts)

        result["page_content"] = page_text[:12000]

        result["fetch_status"] = (
            "inspected"
            if result["page_content"]
            else "empty"
        )

    except (httpx.HTTPError, ValueError):
        pass

    return result


async def inspect_research_sources(sources):
    """
    Inspect research source webpages.

    Returns source dictionaries containing:
    - title
    - url
    - fetch_status
    - page_content
    """

    if not isinstance(sources, list):
        return []

    results = await asyncio.gather(
        *[
            _inspect_source_page(source)
            for source in sources
            if isinstance(source, dict)
        ]
    )

    return results


# --------------------------------------------------
# EXTRACT GOOGLE SEARCH SOURCES
# --------------------------------------------------

def _extract_sources(response):
    sources = []

    candidates = getattr(response, "candidates", None) or []

    if not candidates:
        return sources

    metadata = getattr(
        candidates[0],
        "grounding_metadata",
        None,
    )

    if not metadata:
        return sources

    chunks = getattr(
        metadata,
        "grounding_chunks",
        None,
    ) or []

    for chunk in chunks:

        web_source = getattr(chunk, "web", None)

        if not web_source:
            continue

        url = getattr(web_source, "uri", None)
        title = getattr(web_source, "title", None)

        if url and url.startswith(("https://", "http://")):

            sources.append({
                "title": title or "Untitled source",
                "url": url,
            })

    unique_sources = []
    seen_urls = set()

    for source in sources:

        if source["url"] not in seen_urls:

            seen_urls.add(source["url"])
            unique_sources.append(source)

    return unique_sources


# --------------------------------------------------
# GEMINI REQUEST WITH TEMPORARY ERROR RETRIES
# --------------------------------------------------

def _generate_with_retry(prompt, use_google_search=False):
    return get_provider_manager().generate_gemini_research(
        prompt,
        use_google_search=use_google_search,
    )


# --------------------------------------------------
# PRODUCT RESEARCH
# --------------------------------------------------

def _research_product(product_facts):

    prompt = f"""
You are a product research assistant for a Shopify merchant.

Research this exact product using Google Search.

PRODUCT DATA FROM SHOPIFY:
{json.dumps(product_facts, ensure_ascii=False, default=str)}

RESEARCH RULES:

1. Identify whether search results refer to the same product.
2. Prefer manufacturer websites, official product pages,
   recognized suppliers, and reliable reference sources.
3. Do not assume two products with similar names are identical.
4. Do not invent product specifications.
5. Do not treat general category knowledge as a verified
   fact about this specific product.
6. Do not invent dimensions, materials, ingredients,
   certifications, compatibility, benefits, or instructions.
7. Separate product-specific facts from general information.
8. Clearly identify facts that cannot be confirmed.
9. Do not recommend changing price, SKU, barcode,
   inventory, or variant information.

Return a useful research report containing:
- Product identity assessment
- Product-specific facts found
- General category information
- Uncertain or conflicting information
- Missing information to ask the merchant
- Research summary

Only state facts that have support from the search results.
"""

    try:

        # FIRST: Google Search grounded research.
        response = _generate_with_retry(
            prompt,
            use_google_search=True,
        )

        return {
            "research_summary": response.text,
            "sources": _extract_sources(response),
            "research_model": (
                getattr(response, "model_version", None)
                or settings.GEMINI_MODEL
            ),
            "research_status": "completed",
        }

    except Exception as exc:

        error_message = str(exc).upper()

        quota_error = (
            isinstance(exc, ProviderGenerationError)
            and exc.quota_exhausted
        ) or (
            "429" in error_message
            or "RESOURCE_EXHAUSTED" in error_message
        )

        # Only fall back when Google Search quota is exhausted.
        if not quota_error:
            raise

        print(
            "Google Search grounding quota exceeded. "
            "Trying normal Gemini generation without web research."
        )

        # SECOND: Normal Gemini generation using Shopify data.
        fallback_prompt = prompt.replace(
            "Research this exact product using Google Search.",
            (
                "Analyze the Shopify product data provided below. "
                "You do not have external web search access."
            ),
        ).replace(
            "Only state facts that have support from the search results.",
            (
                "Only state facts directly supported by the supplied "
                "Shopify product data. Clearly label missing information "
                "as unverified. Do not invent specifications or sources."
            ),
        )

        fallback_response = _generate_with_retry(
            fallback_prompt,
            use_google_search=False,
        )

        return {
            "research_summary": fallback_response.text,
            "sources": [],
            "research_model": (
                getattr(fallback_response, "model_version", None)
                or settings.GEMINI_MODEL
            ),
            "research_status": "fallback_no_external_research",
            "research_note": (
                "Google Search grounding was unavailable because "
                "of a Gemini quota limit. This report uses Shopify "
                "product data only and has no external web sources."
            ),
        }


# --------------------------------------------------
# ASYNC RESEARCH FUNCTION
# --------------------------------------------------
async def research_product(product_facts):
    research = await asyncio.to_thread(
        _research_product,
        product_facts,
    )

    if (
        research.get("research_status") == "completed"
        and research.get("sources")
    ):
        research["sources"] = await inspect_research_sources(
            research["sources"]
        )

    return research 
