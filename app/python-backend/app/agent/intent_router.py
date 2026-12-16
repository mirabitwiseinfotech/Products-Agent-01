
"""Deterministic routing for common merchant chat intents."""

from __future__ import annotations

import re


def normalize_message(message: str) -> str:
    val = re.sub(
        r"\s+",
        " ",
        (message or "").strip().casefold()
    )
    if not val:
        return ""

    # Contextual typo normalization for recognizable merchant issue patterns
    # 1. "miss description" / "description is miss" -> missing description
    val = re.sub(r"\bmiss\s+descriptions?\b", "missing description", val)
    val = re.sub(r"\bdescriptions?\s+(?:is|are)\s+miss\b", "description is missing", val)
    val = re.sub(r"\bdescriptions?\s+miss\b", "description missing", val)

    # 2. "weak descripton" / "missing descrption" -> weak/missing description
    val = re.sub(r"\bdescripton(s?)\b", r"description\1", val)
    val = re.sub(r"\bdescrption(s?)\b", r"description\1", val)

    # 3. "missing tage" / "miss tags" -> missing tags
    val = re.sub(r"\bmissing\s+tage\b", "missing tags", val)
    val = re.sub(r"\bmiss\s+tags?\b", "missing tags", val)
    val = re.sub(r"\btags?\s+(?:is|are)\s+miss\b", "tags are missing", val)

    # 4. Images / titles typo patterns
    val = re.sub(r"\bmiss\s+images?\b", "missing images", val)
    val = re.sub(r"\bimages?\s+(?:is|are)\s+miss\b", "images are missing", val)
    val = re.sub(r"\bmiss\s+titles?\b", "missing title", val)
    val = re.sub(r"\btitles?\s+(?:is|are)\s+miss\b", "title is missing", val)

    # merchant-typos: common spellings for missing category / alt text questions
    val = re.sub(r"\b(?:msising|mising|misssing|mssing|misisng)\b", "missing", val)
    val = re.sub(r"\bcatagory\b", "category", val)
    val = re.sub(r"\b(?:categori|categorie|categorys|catagories)\b", "categories", val)
    val = re.sub(r"\baltext\b", "alt text", val)
    val = re.sub(r"\b(missing|without|no)\s+alt\b(?![\s-]*te?xt)", r"\1 alt text", val)
    val = re.sub(r"\bwhich product(?=\s+(?:(?:is|are|have|has)\s+)?(?:missing|without|no)\b)", "which products", val)

    # 5. Alt text spelling variants (alttext, altext, alt-text) -> "alt text"
    val = re.sub(r"\bal+t[\s_-]*te?xt\b", "alt text", val)
    val = re.sub(r"\balt(?:e|i)?xt\b", "alt text", val)

    return val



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


CAPABILITIES_REPLY = (
    "I am your Shopify Product Growth Agent. I can:\n"
    "- Audit your catalog and report missing or weak product information\n"
    "- Inspect one product and list everything that needs improvement\n"
    "- Improve SEO (search title and meta description) and tags from your verified product facts plus keyword research\n"
    "- Improve product titles and descriptions\n"
    "- Create product image prompts, or generate an actual product image for your approval\n"
    "- Prepare proposals that you can approve or reject\n\n"
    "I never change anything in Shopify without your approval, and I do not change prices, SKUs, barcodes or inventory. "
    "Try: Improve SEO for [product name], or Audit my catalog."
)


_ISSUE_WORDS = {"missing", "miss", "weak", "poor", "empty", "brief", "short", "incomplete", "bad"}
_FIELD_WORDS = {"description", "descriptions", "seo", "tag", "tags", "title", "titles", "image", "images"}
_REQUEST_FILLER = {
    "can", "could", "would", "will", "you", "u", "please", "pls", "help", "me", "us", "to", "my", "our",
    "the", "a", "an", "all", "of", "in", "on", "store", "and", "or", "also", "now",
    "improve", "fix", "rewrite", "enhance", "optimize", "optimise", "generate", "write", "update", "correct",
    "low", "quality", "alt", "text", "meta", "shop", "shopify", "catalog",
}


_READ_ONLY_FILLER = {
    "find", "show", "list", "get", "which", "what", "are", "is", "there", "any",
    "with", "without", "have", "has", "products", "product", "items", "item", "please", "pls",
}


def _is_issue_only_request(value: str) -> bool:
    """True for 'improve my missing weak description' style requests that name no product."""
    tokens = re.findall(r"[a-z0-9]+", value or "")
    if not tokens:
        return False
    if not (set(tokens) & _ISSUE_WORDS and set(tokens) & _FIELD_WORDS):
        return False
    return all(tok in _ISSUE_WORDS or tok in _FIELD_WORDS or tok in _REQUEST_FILLER for tok in tokens)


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

    # Questions about what the agent can do (no product involved)
    if re.fullmatch(
        r"(?:(?:please|ok|okay|so|hey|hi|hello)[, ]+)*"
        r"(?:"
        r"what (?:work|job|tasks?|things?|stuff) (?:(?:do|can) )?(?:you|u) (?:can )?(?:do|perform|handle)"
        r"|what (?:can|do|will|would) (?:you|u) (?:do|help(?: me)? with|offer|handle)"
        r"|how (?:can|could|do) (?:you|u) help(?: me| us)?(?: with)?"
        r"|who are you|what are you"
        r"|what are (?:your|ur) (?:capabilities|features|abilities|skills|functions)"
        r"|(?:your|ur) (?:capabilities|features|abilities|skills)"
        r"|help(?: me)?"
        r")"
        r"(?: for (?:me|us|my store|the store))?(?: here| today)?[?!. ]*",
        value,
    ):
        return "capabilities"

    # Alt text requests (any spelling) are catalog-level: list products whose images lack alt text.
    asks_alt_text_catalog = bool(
        re.search(r"\balt text\b", value)
        and re.search(r"\b(?:missing|without|no|empty|lacking|improve|fix|add|find|show|list|which|what)\b", value)
        and not re.search(r"\bproduct\s*id\s*[:#]?\s*\d{6,}\b", value)
        and not re.search(
            r"\bfor\s+(?!(?:my|all|these|those|selected|this|that|same|first|second|third|next|remaining|above|products?|items?|catalog|every|each|our|the\s+(?:store|shop|catalog|products?))\b)[a-z0-9]",
            value,
        )
    )
    if asks_alt_text_catalog:
        if re.search(r"\b(?:improve|fix|add|generate|write|create|update|apply|fill)\b", value):
            return "missing_alt_text"
        return "catalog_issue_filter"

    # Read-only "find/show/list missing X in my store" names no product: list the catalog issue.
    _scope_tokens = re.findall(r"[a-z0-9]+", value)
    if (
        re.match(r"^(?:please\s+)?(?:find|show|list|get|which|what)\b", value)
        and set(_scope_tokens) & _ISSUE_WORDS
        and set(_scope_tokens) & _FIELD_WORDS
        and all(
            tok in _ISSUE_WORDS or tok in _FIELD_WORDS or tok in _REQUEST_FILLER or tok in _READ_ONLY_FILLER
            for tok in _scope_tokens
        )
        and not re.search(r"\bproduct\s*id\s*[:#]?\s*\d{6,}\b", value)
    ):
        return "catalog_issue_filter"

    if (
        _is_issue_only_request(value)
        and re.search(r"\b(?:improve|fix|rewrite|enhance|optimi[sz]e|generate|write|update|correct)\b", value)
        and not re.search(r"\bproduct\s*id\s*[:#]?\s*\d{6,}\b", value)
    ):
        return "catalog_improvement"

    # Deterministic read-only issue reports
    # 1. Bulk all-issues report request (read-only reporting)
    asks_for_bulk_report = bool(
        re.search(
            r"\b(?:generate\s+)?bulk\s+(?:all[- ]issues?\s+)?(?:issue\s+)?reports?\b|"
            r"\b(?:generate|create|show|give\s+me|run)\s+(?:an?\s+)?(?:all[- ]issues?\s+)?bulk\s+reports?\b|"
            r"\b(?:generate|run|show)\s+(?:an?\s+)?all[- ]issues?\s+report\s+for\s+(?:all\s+)?incomplete\s+products?\b|"
            r"\binspect\s+all\s+incomplete\s+products\b|"
            r"\binspect\s+all\s+issues\s+for\s+all\s+incomplete\s+products\b|"
            r"\baudit\s+all\s+incomplete\s+products\b",
            value,
        )
        and not re.search(r"\b(improve\s+all|fix\s+all|rewrite|optimi[sz]e)\b", value)
    )
    if asks_for_bulk_report:
        return "bulk_product_report"

    # 2. Individual product all-issues report request (read-only reporting)
    asks_for_individual_report = bool(
        re.search(
            r"\b(?:inspect|audit|check)\s+all\s+issues\s+for\s+(?!all\s+incomplete|all\s+products)[a-z0-9]|"
            r"\ball[- ]issues?\s+report\s+for\s+(?!all\s+incomplete|all\s+products)[a-z0-9]|"
            r"\binspect\s+(?:the\s+)?(?:selected\s+)?(?:shopify\s+)?product\s+across\s+all\s+supported\s+readiness\s+fields\b|"
            r"\binspect\s+all\s+issues\s+(?:on|of|in)\s+(?!all\s+incomplete|all\s+products)[a-z0-9]",
            value,
        )
        and not re.search(r"\b(improve\s+all|fix\s+all|rewrite|optimi[sz]e)\b", value)
    )
    if asks_for_individual_report:
        return "individual_product_report"

    from app.agent.workflows.product_matcher import (
        _has_explicit_product_target,
        extract_explicit_product_names,
    )

    mentions_category = bool(
        re.search(r"\b(?:shopify\s+)?(?:product\s+)?categor(?:y|ies)\b", value)
        or re.search(r"\buncategori[sz]ed\b", value)
    )
    mentions_catalog_scope = bool(
        re.search(r"\b(products|items|catalog)\b", value)
               or re.search(r"\b(?:store|shop)\b|\bwhich product\b|\bthe products?\s+(?:with|without|missing|lacking)\b", value)
        or re.search(r"\buncategori[sz]ed\b", value)
    )
    asks_missing_category = bool(
        mentions_category
        and mentions_catalog_scope
        and (
            re.search(r"\buncategori[sz]ed\b", value)
            or re.search(
                r"\b(?:missing|without|no|lacking|unset|unassigned|empty)\s+(?:a\s+|an\s+|any\s+|the\s+)?(?:shopify\s+)?(?:product\s+)?categor(?:y|ies)\b|\bcategor(?:y|ies)\s+(?:is\s+|are\s+)?(?:missing|empty|unset|unassigned)\b",
                value,
            )
        )
        and not re.search(r"\bproposals?\b", value)
        and not re.search(r"\bproduct\s*id\s*[:#]?\s*\d{6,}\b", value)
    )
    if asks_missing_category:
        return "missing_category"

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
    # Exclude explicit creation/improvement instructions like "Generate image suggestions for all products"
    asks_for_suggestions = bool(
     re.search(
          r"\b(suggestions?|suggetions?|suggetion|recommendations?|ideas)\b",
          value,
      )
      and not re.search(r"\b(generate|improve|create|make|build|optimize|enhance)\b", value)
   )
    mentions_multiple_products = bool(
        re.search(r"\b(products|items|catalog)\b", value)
    )
    names_product_after_for = bool(
        _has_explicit_product_target(value)
        or bool(extract_explicit_product_names(value))
        or re.search(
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
    asks_for_pending_proposals = bool(
        mentions_proposal
        and re.search(r"\bpending\b", value)
        and not re.search(r"\b(approve|reject|accept|decline|create|generate|make|draft)\b", value)
    )
    if asks_for_pending_proposals:
        return "pending_proposals_question"

    asks_to_create_proposal = bool(
        mentions_proposal
        and re.search(
            r"\b(create|generate|make|draft|prepare|build|write|setup|set up)\b|"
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

    asks_to_improve_catalog = bool(
        re.search(
            r"\b(improve|rewrite|optimi[sz]e|fix|enhance|generate|suggest)\b",
            value,
        )
        and (re.search(r"\b(products|catalog|all affected|all incomplete|bulk)\b", value) or _is_issue_only_request(value))
        and not names_product_after_for
        and not names_one_product_id
    )
    if asks_to_improve_catalog:
        return "catalog_improvement"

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
            r"missing|without|weak|poor|low[- ]quality|empty|no|incomplete|not ready|invalid|ready|"
            r"optimi[sz]ed|good|excellent|acceptable|updated|recent)\b",
            value,
        )
    )
    if (
        mentions_catalog_products
        and asks_for_issue_count
        and not mentions_issue_condition
    ):
        return "catalog_product_count"

    asks_for_issue_list = bool(
        re.search(
            r"\b(show|list|give me|find|search|which|what|need|needs|worst|top)\b",
            value,
        )
    )
    asks_direct_issue_filter = bool(
        re.search(
            r"^(?:show|find|list|get|which|what)?\s*(?:missing|without|weak|poor|low[- ]quality|empty|no)\s+(?:descriptions?|seo|tags?|images?|titles?)[.?!]*$",
            value,
        )
    )
    if (
        (mentions_catalog_products or asks_direct_issue_filter)
        and not mentions_proposal
        and (mentions_issue_condition or re.search(r"\bworst\b", value))
        and (asks_for_issue_count or asks_for_issue_list or asks_direct_issue_filter)
    ):
        if asks_for_issue_count:
            return "catalog_issue_count"
        specific_issue_filter = bool(
            re.search(
                r"\b(titles?|descriptions?|seo|images?|photos?|alt[\s-]*text|"
                r"tags?|weights?|incomplete|ready|attention|not ready|"
                r"optimi[sz]ed|good|excellent|acceptable|updated|recent)\b",
                value,
            )
        )
        return (
            "catalog_issue_filter"
            if specific_issue_filter
            else "catalog_issue_list"
        )

    from app.agent.approval_history import is_approval_history_question

    if (
        is_approval_history_question(value)
        or re.search(
            r"\b(what changed|what did you change|what did .* change|explain .* changes|"
            r"where can i find .* changes|where are .* changes|"
            r"where can i find (?:the )?(?:seo|title|description|tags?)|"
            r"shopify admin|updated in shopify)\b",
            value,
        )
        or re.search(
            r"\bwhere\b.*\b(?:appear|see|located|find)\b.*"
            r"\b(?:approved|changes?|updates?|seo|title|description)\b",
            value,
        )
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

    # Follow-up about existing research or proposal
    if not names_product_after_for and re.search(
        r"\b(verified facts?|facts? (?:(?:are|that are) )verified|"
        r"research sources|sources|evidence|unsupported claims?|"
        r"what did (?:you|the agent) find|what (?:facts|information) "
        r"(?:(?:that )?(?:are|is) )?(?:verified|missing)|what is missing|"
        r"original description|proposed description|"
        r"what(?:'s|\s+is)\s+the\s+proposal|show.*proposal|view.*proposals?|"
        r"review.*proposals?|proposal details|current and proposed|"
        r"proposed updates?)\b",
        value
    ):
        return "active_context_question"

    asks_product_action = bool(re.search(
        r"\b(show|find|search|audit|inspect|check|compare|improve|"
        r"optimi[sz]e|update|updated|change|changes|explain|missing|readiness|details?|suggestions?|"
        r"recommendations?|images?|photos?|description|seo|issues?|problems?)\b",
        value,
    ))
    # Product-ID-specific instructions are handled by the planner,
    # which resolves the requested product from the live Shopify store.
    if asks_product_action and not names_one_product_id:
        return "product_request"

    return None


def classify_product_intent(message: str) -> dict:
    """
    Classify merchant product instructions into distinct operational workflows:
    - image inspection and improvement
    - description improvement
    - SEO improvement
    - tags and product type improvement
    - general readiness suggestions
    - combined full improvement
    """
    value = normalize_message(message)
    if not value:
        return {
            "improvement_type": "general",
            "target_fields": [],
            "action_type": "inspect",
            "is_image_request": False,
        }

    # Specific Image Intent: image, photo, picture, media, alt text, photography, image prompt
    mentions_image = bool(re.search(
        r"\b(images?|photos?|pictures?|media|alt[\s-]*text|featured[\s-]*image|photography|photographs?|picture\s+is\s+not\s+good|suitable\s+image|image[\s-]*prompts?|photo[\s-]*prompts?|prompts?)\b",
        value,
    ))
    mentions_missing_info = bool(re.search(
        r"\b(missing\s+(?:information|fields?|data|details?)|incomplete\s+(?:information|fields?|data|details?|product)|what(?:\s+information)?\s+is\s+missing|find\s+missing|check\s+missing|fields?\s+need(?:ing)?\s+attention|needs?\s+attention)\b",
        value,
    ))
    mentions_description = bool(re.search(
        r"\b(descriptions?|copy|body text|writeup|product copy)\b",
        value,
    ))
    mentions_seo = bool(re.search(
        r"\b(seo|meta[\s-]*title|meta[\s-]*description|meta[\s-]*tags?|search engine|seo title|seo description)\b",
        value,
    ))
    mentions_title = bool(re.search(
        r"\b(titles?|headline|product\s+name|product\s+title)\b",
        value,
    ) and not re.search(r"\b(?:meta|seo)\s+titles?\b", value))
    mentions_tags_only = bool(re.search(
        r"\btags?\b",
        value,
    ) and not re.search(r"\bmeta[\s-]*tags?\b", value)
      and not re.search(r"\b(product[\s-]*type|category|type)\b", value))
    mentions_tags_type = bool(re.search(
        r"\b(tags?|product[\s-]*type|category|type)\b",
        value,
    ) and not re.search(r"\bmeta[\s-]*tags?\b", value))
    is_report_only = bool(
        re.search(r"\b(?:reports?|report\s+ui|all[- ]issues?\s+report|bulk\s+(?:issue\s+)?report)\b", value)
        and not re.search(r"\b(improve|fix|rewrite|update|change|draft|modify)\b", value)
    )
    is_mutation = bool(re.search(
        r"\b(change|update|improve|optimize|optimi[sz]e|replace|fix|new|upload|add|modify|set|rewrite|draft|create|prepare|generate|suggest|suggest a better image|suggest better image)\b",
        value,
    )) and not is_report_only
    is_inspection = bool(re.search(
        r"\b(inspect|check|view|show|audit|review|examine|what is|how is|look at|details?|issues?|problems?|what should i improve|what can i improve)\b",
        value,
    ))
    is_suggestion = bool(re.search(
        r"\b(suggestions?|suggetions?|recommendations?|ideas?|readiness)\b",
        value,
    ))

    # Combined / full revamp intent takes precedence when "all issues" or "all fields" or "all incomplete" is asked
    is_combined = bool(re.search(
        r"\b(all\s+catalog\s+fields|all\s+fields|all\s+issues|every\s+issue|everything|complete|full\s+revamp|total|entire|both|all\s+incomplete\s+products?|all\s+incomplete)\b",
        value,
    ) and re.search(
        r"\b(improve|update|fix|change|optimize|overhaul|revamp|resolve)\b",
        value,
    ))
    if is_combined:
        return {
            "improvement_type": "combined",
            "target_fields": ["descriptionHtml", "seo", "tags", "title", "media", "category", "alt_text"],
            "action_type": "improve",
            "is_image_request": True,
        }

    # Explicit single or paired field checks
    if mentions_title and not mentions_description and not mentions_seo and not mentions_image and not mentions_tags_type:
        return {
            "improvement_type": "title",
            "target_fields": ["title"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": False,
        }

    if mentions_tags_only and not mentions_description and not mentions_seo and not mentions_image and not mentions_title:
        return {
            "improvement_type": "tags",
            "target_fields": ["tags"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": False,
        }

    if mentions_description and mentions_seo and not mentions_image and not mentions_title:
        return {
            "improvement_type": "description_and_seo",
            "target_fields": ["descriptionHtml", "seo"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": False,
        }

    if mentions_description and not mentions_seo and not mentions_image and not mentions_tags_type and not mentions_title:
        return {
            "improvement_type": "description",
            "target_fields": ["descriptionHtml"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": False,
        }

    if mentions_seo and not mentions_description and not mentions_image and not mentions_tags_type and not mentions_title:
        return {
            "improvement_type": "seo",
            "target_fields": ["seo"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": False,
        }

    if mentions_image and not mentions_description and not mentions_seo and not mentions_tags_type and not mentions_title:
        return {
            "improvement_type": "image",
            "target_fields": ["media"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": True,
        }

    if mentions_image and mentions_description and not mentions_seo and not mentions_title:
        return {
            "improvement_type": "image_and_description",
            "target_fields": ["descriptionHtml", "media"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": True,
        }

    if mentions_tags_type and not mentions_image and not mentions_description and not mentions_seo and not mentions_title:
        return {
            "improvement_type": "tags_and_type",
            "target_fields": ["tags", "productType"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": False,
        }

    if mentions_missing_info and not mentions_description and not mentions_seo and not mentions_image and not mentions_title:
        return {
            "improvement_type": "missing_information",
            "target_fields": ["missing_information"],
            "action_type": "inspect",
            "is_image_request": False,
        }

    # Product issues discovery / inspection intent
    is_asking_what_to_improve = bool(re.search(
        r"\b(what should i improve|what can i improve|what to improve|how can i improve|how to improve|what needs improvement)\b",
        value,
    ))
    is_issue_discovery = (bool(re.search(
        r"\b(issues?|problems?|check|inspect|review|audit|examine)\b",
        value,
    )) and not is_mutation) or is_asking_what_to_improve

    if mentions_image and mentions_description and not mentions_seo:
        return {
            "improvement_type": "image_and_description",
            "target_fields": ["descriptionHtml", "media"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": True,
        }

    if mentions_image and not mentions_description and not mentions_seo:
        return {
            "improvement_type": "image",
            "target_fields": ["media"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": True,
        }

    if mentions_seo and not mentions_image and not mentions_description:
        return {
            "improvement_type": "seo",
            "target_fields": ["seo"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": False,
        }

    if mentions_tags_type and not mentions_image and not mentions_description and not mentions_seo:
        return {
            "improvement_type": "tags_and_type",
            "target_fields": ["tags", "productType"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": False,
        }

    if mentions_missing_info and not mentions_description and not mentions_seo and not mentions_image:
        return {
            "improvement_type": "missing_information",
            "target_fields": ["missing_information"],
            "action_type": "inspect",
            "is_image_request": False,
        }

    if mentions_description and mentions_seo and not mentions_image:
        return {
            "improvement_type": "description_and_seo",
            "target_fields": ["descriptionHtml", "seo"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": False,
        }

    if mentions_description and not mentions_image and not mentions_seo:
        return {
            "improvement_type": "description",
            "target_fields": ["descriptionHtml"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": False,
        }

    if mentions_title and not mentions_description and not mentions_seo and not mentions_image:
        return {
            "improvement_type": "title",
            "target_fields": ["title"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": False,
        }

    if mentions_tags_only and not mentions_description and not mentions_seo and not mentions_image:
        return {
            "improvement_type": "tags",
            "target_fields": ["tags"],
            "action_type": "improve" if is_mutation else "inspect",
            "is_image_request": False,
        }

    if is_issue_discovery:
        return {
            "improvement_type": "product_issues",
            "target_fields": [],
            "action_type": "inspect",
            "is_image_request": False,
        }

    if is_suggestion and not is_mutation:
        return {
            "improvement_type": "general_suggestions",
            "target_fields": [],
            "action_type": "suggest",
            "is_image_request": False,
        }

    return {
        "improvement_type": "general",
        "target_fields": ["descriptionHtml", "seo"],
        "action_type": "improve" if is_mutation else "inspect",
        "is_image_request": False,
    }

