
"""Deterministic routing for common merchant chat intents."""

from __future__ import annotations

import re


def normalize_message(message: str) -> str:
    return re.sub(
        r"\s+",
        " ",
        (message or "").strip().casefold()
    )



def extract_product_limit(message: str, default: int = 5, maximum: int = 20) -> int:
    """Extract an explicit small product limit from merchant wording.

    Product IDs are deliberately excluded: only one- or two-digit counts
    followed by a product/item noun are accepted.
    """
    value = normalize_message(message)
    match = re.search(r"\b(\d{1,2})\s+(?:products?|items?)\b", value)
    if not match:
        return default
    try:
        requested = int(match.group(1))
    except (TypeError, ValueError):
        return default
    return max(1, min(requested, maximum))


def classify_message(message: str) -> str | None:

    value = normalize_message(message)

    if not value:
        return "empty"

    # Greetings
    if re.fullmatch(
        r"(?:hi|hii+|hie|hello|helo|hey|heyy+|howdy|"
        r"good morning|good afternoon|good evening)"
        r"(?: there| agent)?[!. ]*",
        value,
    ):
        return "greeting"

    # A complete catalog audit is a deterministic catalog-level request.
    # Route it directly instead of letting an old pending task or an LLM
    # reinterpret the merchant's clear instruction.
    asks_for_catalog_audit = bool(
        re.search(r"\b(audit|scan|review|check)\b", value)
        and re.search(r"\b(catalog|all products|complete products|entire catalog|whole catalog)\b", value)
    )
    if asks_for_catalog_audit:
        return "catalog_audit"

    # Suggestions for a limited set of catalog products.
    # Product-ID-specific requests are left to the planner.
    asks_for_suggestions = bool(
     re.search(
          r"\b(suggestions?|suggetions?|suggetion|recommendations?|ideas)\b",
          value,
      )
   )
    mentions_multiple_products = bool(
        re.search(r"\b(products|items|catalog)\b", value)
    )
    names_product_after_for = bool(
        re.search(
            r"\bfor\s+(?!my\b|all\b|these\b|those\b|selected\b|"
            r"this\b|that\b|same\b|first\b|second\b|third\b|next\b|"
            r"remaining\b|above\b|products?\b|items?\b|catalog\b)[a-z0-9]",
            value,
        )
    )
    names_one_product_id = bool(
        re.search(r"\bproduct\s*id\s*[:#]?\s*\d{6,}\b", value)
    )
    if (
        asks_for_suggestions
        and mentions_multiple_products
        and not names_one_product_id
        and not names_product_after_for
    ):
        return "catalog_suggestions"

    mentions_proposal = bool(re.search(r"\bproposals?\b", value))
    asks_to_create_proposal = bool(
        mentions_proposal
        and re.search(
            r"\b(create|generate|make|draft)\b|"
            r"\bnew\s+(?:seo\s+)?(?:title\s+)?proposal\b",
            value,
        )
    )
    if asks_to_create_proposal:
        return "new_proposal_request"

    asks_about_proposal_details = bool(
        mentions_proposal
        and re.search(
            r"\b(detail|details|included|include|improvements?|fields?|"
            r"reasons?|values?|history|contents?)\b",
            value,
        )
    )
    if asks_about_proposal_details:
        return "proposal_detail_question"

    asks_to_approve_proposal = bool(
        mentions_proposal
        and re.match(r"^(?:approve|accept|apply)\b", value)
    )
    if asks_to_approve_proposal:
        return "proposal_approval"

    asks_to_reject_proposal = bool(
        mentions_proposal
        and re.match(r"^(?:reject|decline)\b", value)
    )
    if asks_to_reject_proposal:
        return "proposal_rejection"

    asks_about_proposal_status = bool(
        mentions_proposal
        and re.search(
            r"\b(status|reject(?:ed|ion)?|approv(?:ed|al)?|"
            r"chang(?:e|ed|es)?|applied|updated|shopify|happen)\b",
            value,
        )
    )
    if asks_about_proposal_status:
        return "proposal_status_question"

    mentions_catalog_products = bool(
        re.search(r"\b(products|items?|catalog)\b", value)
    )
    asks_for_issue_count = bool(
        re.search(
            r"\b(how many|number of|count of|count|total)\b",
            value,
        )
    )
    mentions_issue_condition = bool(
        re.search(
            r"\b(issues?|problems?|need(?:s|ed)? attention|attention|"
            r"missing|without|weak|incomplete|not ready|invalid|ready)\b",
            value,
        )
    )
    asks_for_issue_list = bool(
        re.search(
            r"\b(show|list|give me|find|search|which|what|need|needs|worst|top)\b",
            value,
        )
    )
    if (
        mentions_catalog_products
        and not mentions_proposal
        and (mentions_issue_condition or re.search(r"\bworst\b", value))
        and (asks_for_issue_count or asks_for_issue_list)
    ):
        if asks_for_issue_count:
            return "catalog_issue_count"
        specific_issue_filter = bool(
            re.search(
                r"\b(descriptions?|seo|images?|photos?|alt[\s-]*text|"
                r"tags?|weights?|incomplete|ready|attention|not ready)\b",
                value,
            )
        )
        return (
            "catalog_issue_filter"
            if specific_issue_filter
            else "catalog_issue_list"
        )

    if re.search(
        r"\b(what changed|what did you change|what did .* change|explain .* changes|"
        r"where can i find .* changes|where are .* changes|"
        r"where can i find (?:the )?(?:seo|title|description|tags?)|"
        r"shopify admin|updated in shopify)\b",
        value,
    ) or re.search(
        r"\bwhere\b.*\b(?:appear|see|located|find)\b.*"
        r"\b(?:approved|changes?|updates?|seo|title|description)\b",
        value,
    ):
        return "proposal_status_question"

    

    # Unsupported mutations: protected commercial fields
    if (
        re.search(
            r"\b(price|pricing|sku|barcodes?|inventory|stock quantity|stock levels?)\b",
            value
        )
        and re.search(
            r"\b(change|update|set|edit|modify|overwrite|"
            r"increase|decrease|adjust|raise|lower|reduce)\b",
            value
        )
    ):
        return "unsupported_mutation"


    # Task status
    if re.search(
        r"\b(status|progress|what are you doing|current task|where are we)\b",
        value
    ):
        return "status"

    # Stop
    if re.search(
        r"\b(stop|cancel|pause|abort)\b",
        value
    ):
        return "stop"

    # Follow-up about existing research
    if re.search(
        r"\b(verified facts?|facts? (?:(?:are|that are) )verified|"
        r"research sources|sources|evidence|unsupported claims?|"
        r"what did (?:you|the agent) find|what (?:facts|information) "
        r"(?:(?:that )?(?:are|is) )?(?:verified|missing)|what is missing|"
        r"original description|proposed description|"
        r"show.*proposal|review.*proposals?|proposal details)\b",
        value
    ):
        return "active_context_question"

    asks_product_action = bool(re.search(
        r"\b(show|find|search|audit|inspect|check|compare|improve|"
        r"optimi[sz]e|update|updated|change|changes|explain|missing|readiness|details?|suggestions?|"
        r"recommendations?|images?|photos?|description|seo)\b",
        value,
    ))
    # Product-ID-specific instructions are handled by the planner,
    # which resolves the requested product from the live Shopify store.
    if asks_product_action and not names_one_product_id:
        return "product_request"

    return None
