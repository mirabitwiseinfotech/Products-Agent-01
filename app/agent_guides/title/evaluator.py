"""
Product title evaluator.

Classifies Shopify product titles as:
- MISSING: completely empty or whitespace
- WEAK: all-caps, all-lowercase, too short (<5 chars), contains internal SKU artifacts, or excessive length
- GOOD: clear, properly capitalized, retail-ready title
"""

from __future__ import annotations

import re
from typing import Any

from app.agent_guides.rules import FieldQualityStatus, ProductGuidanceRule


class TitleEvaluator:
    """Evaluates the quality, readability, and formatting of product titles."""

    @classmethod
    def evaluate(cls, product: dict[str, Any]) -> dict[str, Any]:
        title = (product.get("title") or "").strip()
        length = len(title)

        if not title:
            return {
                "status": FieldQualityStatus.MISSING.value,
                "current_value": "",
                "issues": ["Product title is missing."],
                "strengths": [],
                "needs_improvement": True,
            }

        issues = []
        strengths = []

        # Check extreme length
        if length < ProductGuidanceRule.MIN_TITLE_LENGTH:
            issues.append(f"Title is too short ({length} characters).")
        elif length > ProductGuidanceRule.MAX_TITLE_LENGTH:
            issues.append(f"Title is excessively long ({length} characters; recommended max 80-100 characters).")

        # Check casing anomalies
        alpha_chars = [c for c in title if c.isalpha()]
        if len(alpha_chars) >= 4:
            if title.isupper():
                issues.append("Title is in ALL CAPS. Title Case is recommended for retail listings.")
            elif title.islower():
                issues.append("Title is in all lowercase. Title Case is recommended.")

        # Check SKU or internal code leakage
        if re.search(r"\b(?:sku|item|prod|id)\s*[-_:#]?\s*\d{3,}\b", title, re.IGNORECASE):
            issues.append("Title contains internal inventory/SKU codes.")

        if issues:
            return {
                "status": FieldQualityStatus.WEAK.value,
                "current_value": title,
                "length": length,
                "issues": issues,
                "strengths": strengths,
                "needs_improvement": True,
            }

        strengths.append(f"Clean, well-formatted title ({length} characters).")
        return {
            "status": FieldQualityStatus.GOOD.value,
            "current_value": title,
            "length": length,
            "issues": [],
            "strengths": strengths,
            "needs_improvement": False,
        }
