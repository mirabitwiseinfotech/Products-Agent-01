"""Isolated unit tests for Issue A (image/proposal approval sync) and Issue B (keyword language validation)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

import app.db.mongodb as mongodb
from app.services import keyword_research_service as krs
from app.services import keyword_selection_service as kss
from app.services.merchant_image_generator import service as img_service


class _FakeCollection:
    """Minimal in-memory Mongo collection supporting find_one and update_many."""

    def __init__(self, docs: list[dict] | None = None):
        self.docs: list[dict] = [dict(d) for d in (docs or [])]

    @staticmethod
    def _get_nested(doc: dict, dotted: str):
        cur = doc
        for part in dotted.split("."):
            if isinstance(cur, list):
                vals = [item.get(part) for item in cur if isinstance(item, dict) and part in item]
                return vals if vals else None
            if not isinstance(cur, dict) or part not in cur:
                return None
            cur = cur[part]
        return cur

    @staticmethod
    def _set_nested(doc: dict, dotted: str, value) -> None:
        parts = dotted.split(".")
        cur = doc
        for part in parts[:-1]:
            if part not in cur or not isinstance(cur[part], dict):
                cur[part] = {}
            cur = cur[part]
        cur[parts[-1]] = value

    @classmethod
    def _matches(cls, doc: dict, filt: dict) -> bool:
        for key, cond in filt.items():
            val = cls._get_nested(doc, key)
            if isinstance(cond, dict):
                if "$in" in cond:
                    if val not in cond["$in"]:
                        return False
                if "$exists" in cond:
                    exists = val is not None
                    if exists != bool(cond["$exists"]):
                        return False
            else:
                if val != cond:
                    return False
        return True

    def update_many(self, filt: dict, update: dict):
        matched = 0
        modified = 0
        for doc in self.docs:
            if self._matches(doc, filt):
                matched += 1
                for k, v in (update.get("$set") or {}).items():
                    self._set_nested(doc, k, v)
                modified += 1
        return SimpleNamespace(matched_count=matched, modified_count=modified)


def test_standalone_image_only_approval_sync():
    proposals = _FakeCollection([
        {
            "_id": "prop_img_only",
            "store": "demo.myshopify.com",
            "proposed_updates": {},
            "category_proposal": None,
            "alt_text_proposals": [],
            "approval_status": "pending",
            "lifecycle_status": "pending",
            "status": "pending",
            "generated_image": {"image_id": "img1", "status": "generated_pending_merchant_approval", "shopify_uploaded": False},
        }
    ])
    messages = _FakeCollection([])

    with patch.object(mongodb, "proposal_collection", proposals), patch.object(img_service, "message_collection", messages):
        img_service._sync_chat_message_generated_image(
            "demo.myshopify.com",
            "img1",
            status="approved_applied",
            shopify_uploaded=True,
            media_id="gid://shopify/MediaImage/1",
            shopify_image_url="https://cdn.shopify.com/1.jpg",
            alt_text="Product – alt",
        )

    doc = proposals.docs[0]
    assert doc["approval_status"] == "approved"
    assert doc["lifecycle_status"] == "verified"
    assert doc["status"] == "verified"
    assert doc["generated_image"]["shopify_uploaded"] is True
    assert doc["generated_image"]["status"] == "approved_applied"


def test_combined_proposal_not_overwritten_by_standalone_image_approval():
    proposals = _FakeCollection([
        {
            "_id": "prop_combined",
            "store": "demo.myshopify.com",
            "proposed_updates": {"descriptionHtml": "<p>New</p>", "seo": {"title": "T"}},
            "category_proposal": {"proposal_id": "cat1"},
            "alt_text_proposals": [],
            "approval_status": "pending",
            "lifecycle_status": "pending",
            "status": "pending",
            "generated_image": {"image_id": "img1", "status": "generated_pending_merchant_approval", "shopify_uploaded": False},
        }
    ])
    messages = _FakeCollection([])

    with patch.object(mongodb, "proposal_collection", proposals), patch.object(img_service, "message_collection", messages):
        img_service._sync_chat_message_generated_image(
            "demo.myshopify.com",
            "img1",
            status="approved_applied",
            shopify_uploaded=True,
            media_id="gid://shopify/MediaImage/1",
            shopify_image_url="https://cdn.shopify.com/1.jpg",
            alt_text="Product – alt",
        )

    doc = proposals.docs[0]
    assert doc["approval_status"] == "pending"
    assert doc["lifecycle_status"] == "pending"
    assert doc["status"] == "pending"
    assert doc["generated_image"]["shopify_uploaded"] is True
    assert doc["generated_image"]["status"] == "approved_applied"


def test_verified_status_preserved_after_image_sync_and_category_only_preserved():
    proposals = _FakeCollection([
        {
            "_id": "prop_verified",
            "store": "demo.myshopify.com",
            "proposed_updates": {"descriptionHtml": "<p>New</p>"},
            "category_proposal": None,
            "alt_text_proposals": [],
            "approval_status": "approved",
            "lifecycle_status": "verified",
            "status": "verified",
            "generated_image": {"image_id": "img2", "status": "generated_pending_merchant_approval", "shopify_uploaded": False},
        },
        {
            "_id": "prop_cat_and_img",
            "store": "demo.myshopify.com",
            "proposed_updates": {},
            "category_proposal": {"proposal_id": "cat2"},
            "alt_text_proposals": [],
            "approval_status": "pending",
            "lifecycle_status": "pending",
            "status": "pending",
            "generated_image": {"image_id": "img2", "status": "generated_pending_merchant_approval", "shopify_uploaded": False},
        },
    ])
    messages = _FakeCollection([])

    with patch.object(mongodb, "proposal_collection", proposals), patch.object(img_service, "message_collection", messages):
        img_service._sync_chat_message_generated_image(
            "demo.myshopify.com",
            "img2",
            status="approved_applied",
            shopify_uploaded=True,
        )

    assert proposals.docs[0]["lifecycle_status"] == "verified"
    assert proposals.docs[0]["status"] == "verified"
    assert proposals.docs[1]["approval_status"] == "pending"
    assert proposals.docs[1]["lifecycle_status"] == "pending"


def test_failed_image_upload_does_not_mark_rejected_but_explicit_reject_does():
    proposals = _FakeCollection([
        {
            "_id": "prop_img_fail",
            "store": "demo.myshopify.com",
            "proposed_updates": {},
            "category_proposal": None,
            "alt_text_proposals": [],
            "approval_status": "pending",
            "lifecycle_status": "pending",
            "status": "pending",
            "generated_image": {"image_id": "img_fail", "status": "generated_pending_merchant_approval", "shopify_uploaded": False},
        },
        {
            "_id": "prop_img_reject",
            "store": "demo.myshopify.com",
            "proposed_updates": {},
            "category_proposal": None,
            "alt_text_proposals": [],
            "approval_status": "pending",
            "lifecycle_status": "pending",
            "status": "pending",
            "generated_image": {"image_id": "img_rej", "status": "generated_pending_merchant_approval", "shopify_uploaded": False},
        },
    ])
    messages = _FakeCollection([])

    with patch.object(mongodb, "proposal_collection", proposals), patch.object(img_service, "message_collection", messages):
        img_service._sync_chat_message_generated_image(
            "demo.myshopify.com",
            "img_fail",
            status="failed",
            shopify_uploaded=False,
        )
        img_service._sync_chat_message_generated_image(
            "demo.myshopify.com",
            "img_rej",
            status="rejected",
            shopify_uploaded=False,
        )

    assert proposals.docs[0]["approval_status"] == "pending"
    assert proposals.docs[0]["lifecycle_status"] == "pending"
    assert proposals.docs[0]["generated_image"]["status"] == "failed"

    assert proposals.docs[1]["approval_status"] == "rejected"
    assert proposals.docs[1]["lifecycle_status"] == "rejected"


def test_english_product_rejects_russian_provider_suggestions():
    class _FakeResp:
        def __init__(self, payload, status_code=200):
            self._payload = payload
            self.status_code = status_code
            self.text = json.dumps(payload)

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class _FakeClient:
        async def get(self, url, params=None):
            if "suggestqueries" in url:
                return _FakeResp([
                    params.get("q"),
                    ["glow symphony свеча", "glow symphony адвент", "azure symphony necklace"],
                ])
            return _FakeResp({})

        async def post(self, url, **kwargs):
            return _FakeResp({
                "relatedQueries": [
                    {"query": "адвент календарь glow symphony"},
                    {"query": "azure glow necklace"},
                ]
            })

        async def aclose(self):
            return None

    async def _run():
        auto = await krs.fetch_google_autocomplete_keywords(
            ["Azure Glow Symphony"],
            country="IN",
            language="en",
            http_client=_FakeClient(),
        )
        assert [k["keyword"] for k in auto["keywords"]] == ["azure symphony necklace"]

        cfg = SimpleNamespace(
            KEYWORD_RESEARCH_TIMEOUT_SECONDS=5.0,
            GOOGLE_TRENDS_API_ENABLED=True,
            GOOGLE_TRENDS_API_ACCESS_TOKEN="tok",
        )
        trends = await krs.fetch_google_trends_keywords(
            ["Azure Glow Symphony"],
            country="IN",
            language="en",
            cfg=cfg,
            http_client=_FakeClient(),
        )
        assert [k["keyword"] for k in trends["keywords"]] == ["azure glow necklace"]

    asyncio.run(_run())


def test_english_product_filters_stale_russian_cached_research():
    product = {
        "id": "gid://shopify/Product/15410494341484",
        "title": "Azure Glow Symphony",
        "vendor": "Aura Jewllery",
        "tags": ["Necklace"],
    }
    stale_cached = {
        "product_id": product["id"],
        "product_title": "Azure Glow Symphony",
        "country": "IN",
        "language": "en",
        "available": True,
        "providers_used": ["Google Autocomplete", "Shopify Product Record"],
        "keyword_ideas": [
            {"keyword": "glow symphony свеча", "provider": "Google Autocomplete", "source": "google_autocomplete"},
            {"keyword": "glow symphony адвент", "provider": "Google Autocomplete", "source": "google_autocomplete"},
            {"keyword": "azure symphony", "provider": "Google Autocomplete", "source": "google_autocomplete"},
        ],
    }

    with patch.object(krs, "_get_cached_research", return_value=stale_cached):
        res = asyncio.run(krs.research_product_keywords(product, country="IN", language="en"))

    assert [k["keyword"] for k in res["keyword_ideas"]] == ["azure symphony"]

    sel = kss.select_keywords_for_product(product, {
        **res,
        "keyword_ideas": [
            {"keyword": "glow symphony свеча", "provider": "Google Autocomplete"},
            {"keyword": "azure symphony", "provider": "Google Autocomplete"},
        ],
    })
    assert sel["primary_keyword"] == "azure symphony"
    assert all("свеча" not in kw for kw in sel["supporting_keywords"])
    assert {"keyword": "glow symphony свеча", "reason": "language_mismatch"} in sel["rejected_keywords"]


def test_non_english_and_mixed_script_support():
    product_mixed = {
        "id": "gid://shopify/Product/999",
        "title": "Azure Glow Symphony",
        "vendor": "Aura Jewllery",
        "tags": [],
    }
    research_ru = {
        "available": True,
        "language": "ru",
        "country": "RU",
        "providers_used": ["Google Autocomplete"],
        "keyword_ideas": [
            {"keyword": "glow symphony свеча", "provider": "Google Autocomplete"},
            {"keyword": "Azure Glow Symphony", "provider": "Google Autocomplete"},
            {"keyword": "unrelated english gadget", "provider": "Google Autocomplete"},
            {"keyword": "قلادة عربية", "provider": "Google Autocomplete"},
        ],
    }
    sel_ru = kss.select_keywords_for_product(product_mixed, research_ru)
    selected_all = [sel_ru["primary_keyword"], *sel_ru["supporting_keywords"]]
    assert "glow symphony свеча" in selected_all or "Azure Glow Symphony" in selected_all
    assert {"keyword": "unrelated english gadget", "reason": "language_mismatch"} in sel_ru["rejected_keywords"]
    assert {"keyword": "قلادة عربية", "reason": "language_mismatch"} in sel_ru["rejected_keywords"]

    # Non-ASCII tokenization is preserved (no silent stripping)
    assert "свеча" in kss._tokenize("glow symphony свеча")
    assert krs.is_keyword_language_valid("ネックレス Azure", language="ja") is True
