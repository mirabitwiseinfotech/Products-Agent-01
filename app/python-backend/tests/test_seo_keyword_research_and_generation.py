"""
Tests for Google Trends & Autocomplete Keyword Research, Relevance Selection,
Central System Instructions, SEO Validation + Retry, Single & Bulk SEO Workflows,
and Approval + Read-Back Verification.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from bson import ObjectId

from app.agent.proposals.builder import create_shopify_facts_proposal
from app.agent.proposals.executor import (
    approve_description_proposal,
    reject_description_proposal,
)
from app.agent.recommender import (
    prepare_description_proposal,
    validate_seo_and_title_fields,
)
from app.agent.system_instructions import build_seo_instructions
from app.agent_guides.seo.generator import SeoGenerator, validate_seo_proposal
from app.services import keyword_research_service as krs
from app.services.bulk_job_service import BulkJobService
from app.services.keyword_selection_service import select_keywords_for_product


def _cfg(**overrides):
    defaults = dict(
        KEYWORD_COUNTRY="IN",
        KEYWORD_LANGUAGE="en",
        KEYWORD_RESEARCH_CACHE_TTL_SECONDS=21600,
        KEYWORD_RESEARCH_TIMEOUT_SECONDS=5.0,
        KEYWORD_RESEARCH_ENABLED=True,
        GOOGLE_TRENDS_API_ENABLED=False,
        GOOGLE_TRENDS_API_ACCESS_TOKEN="",
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _hibiscus_product():
    return {
        "id": "gid://shopify/Product/501",
        "title": "Hibiscus Plant",
        "handle": "hibiscus-plant",
        "vendor": "GreenRoot",
        "productType": "Flowering Plant",
        "tags": ["hibiscus", "outdoor", "flowering"],
        "collections": {"nodes": [{"title": "Flowering Plants"}]},
        "category": {"id": "gid://shopify/TaxonomyCategory/1", "fullName": "Home & Garden > Plants > Flowering Plants"},
        "descriptionHtml": "<p>Live Hibiscus flowering plant in a nursery pot for sunny balconies and home gardens.</p>",
        "seo": {"title": "", "description": ""},
        "variants": {"nodes": [{"title": "Default Title", "requiresShipping": True}]},
        "images": {"nodes": []},
    }


def _make_fake_collection(initial_docs=None):
    docs = list(initial_docs or [])

    class FakeCursor:
        def __init__(self, items):
            self._items = list(items)

        def sort(self, field, direction):
            reverse = direction == -1
            self._items.sort(key=lambda d: d.get(field) or "", reverse=reverse)
            return self

        def limit(self, n):
            self._items = self._items[:n]
            return self

        def __iter__(self):
            return iter(self._items)

    def _matches(doc, filt):
        for k, v in (filt or {}).items():
            if isinstance(v, dict):
                if "$in" in v and doc.get(k) not in v["$in"]:
                    return False
                if "$ne" in v and doc.get(k) == v["$ne"]:
                    return False
            elif doc.get(k) != v:
                return False
        return True

    class FakeCollection:
        def find_one(self, filt=None):
            for d in docs:
                if _matches(d, filt):
                    return d
            return None

        def find(self, filt=None):
            return FakeCursor([d for d in docs if _matches(d, filt)])

        def insert_one(self, doc):
            new_doc = dict(doc)
            if "_id" not in new_doc:
                new_doc["_id"] = ObjectId()
            docs.append(new_doc)
            return SimpleNamespace(inserted_id=new_doc["_id"])

        def update_one(self, filt, update, upsert=False):
            target = self.find_one(filt)
            if target is None:
                if not upsert:
                    return SimpleNamespace(matched_count=0, modified_count=0)
                target = dict(filt)
                target["_id"] = ObjectId()
                docs.append(target)
            for k, v in (update.get("$set") or {}).items():
                target[k] = v
            for k, v in (update.get("$inc") or {}).items():
                target[k] = (target.get(k) or 0) + v
            return SimpleNamespace(matched_count=1, modified_count=1)

        def find_one_and_update(self, filt, update, return_document=None):
            target = self.find_one(filt)
            if target is None:
                return None
            for k, v in (update.get("$set") or {}).items():
                target[k] = v
            return target

        def count_documents(self, filt=None):
            return len([d for d in docs if _matches(d, filt)])

    return FakeCollection()


# 1. Google Trends successful response + 7. Country-specific research
@pytest.mark.asyncio
async def test_google_trends_successful_response_and_country_targeting(monkeypatch):
    krs._MEMORY_CACHE.clear()
    monkeypatch.setattr(krs, "_TRENDS_COOLDOWN_UNTIL", None)
    monkeypatch.setattr(
        "app.services.keyword_research_service._get_cached_research",
        lambda key, ttl: ({**krs._MEMORY_CACHE[key][1], "cache_hit": True} if key in krs._MEMORY_CACHE else None),
    )
    monkeypatch.setattr("app.services.keyword_research_service._save_cached_research", lambda key, payload, ttl: krs._MEMORY_CACHE.__setitem__(key, (None, payload)))

    seen_reqs = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_reqs.append(str(request.url))
        url_str = str(request.url)
        if "trends/api/explore" in url_str:
            assert "geo%22%3A+%22IN%22" in url_str or "IN" in url_str
            assert "hl=en" in url_str
            body = ")]}'\n" + json.dumps({
                "widgets": [
                    {"id": "TIMESERIES", "token": "ts-tok", "request": {"time": "today 12-m"}},
                    {"id": "RELATED_QUERIES", "token": "rel-tok", "request": {"geo": "IN"}},
                ]
            })
            return httpx.Response(200, text=body)
        if "widgetdata/multiline" in url_str:
            body = ")]}',\n" + json.dumps({
                "default": {
                    "timelineData": [
                        {"value": [40]}, {"value": [45]}, {"value": [50]}, {"value": [55]},
                        {"value": [70]}, {"value": [75]}, {"value": [80]}, {"value": [85]},
                    ]
                }
            })
            return httpx.Response(200, text=body)
        if "widgetdata/relatedsearches" in url_str:
            body = ")]}',\n" + json.dumps({
                "default": {
                    "rankedList": [
                        {"rankedKeyword": [{"query": "hibiscus plant care", "value": 100}]},
                        {"rankedKeyword": [{"query": "hibiscus plant online india", "value": 250, "formattedValue": "+250%"}]},
                    ]
                }
            })
            return httpx.Response(200, text=body)
        if "suggestqueries.google.com" in url_str:
            assert "gl=IN" in url_str
            return httpx.Response(200, json=["hibiscus plant", ["hibiscus plant buy online"]])
        raise AssertionError(f"Unexpected URL: {url_str}")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        res = await krs.research_product_keywords(
            _hibiscus_product(),
            store_domain="greenroot.myshopify.com",
            country="IN",
            language="en",
            cfg=_cfg(),
            http_client=client,
        )

    assert res["available"] is True
    assert res["research_status"] == krs.STATUS_TRENDS_COMPLETED
    assert res["country"] == "IN"
    assert res["language"] == "en"
    assert "Google Trends" in res["providers_used"]
    assert res["interest_summary"]["recent_interest"] > res["interest_summary"]["earlier_interest"]
    kws = {k["keyword"]: k for k in res["keyword_ideas"]}
    assert "hibiscus plant online india" in kws
    assert kws["hibiscus plant online india"]["is_rising"] is True
    assert kws["hibiscus plant online india"]["rising_value"] == "+250%"

    # Cache hit skips network
    before_calls = len(seen_reqs)
    cached = await krs.research_product_keywords(
        _hibiscus_product(),
        store_domain="greenroot.myshopify.com",
        country="IN",
        language="en",
        cfg=_cfg(),
    )
    assert cached["cache_hit"] is True
    assert len(seen_reqs) == before_calls


# 2. Trends unavailable or timeout
@pytest.mark.asyncio
async def test_trends_unavailable_and_timeout_never_fabricate_metrics(monkeypatch):
    krs._MEMORY_CACHE.clear()
    monkeypatch.setattr("app.services.keyword_research_service._get_cached_research", lambda key, ttl: None)
    monkeypatch.setattr("app.services.keyword_research_service._save_cached_research", lambda key, payload, ttl: None)

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler)) as client:
        res = await krs.research_product_keywords(_hibiscus_product(), cfg=_cfg(), http_client=client)

    assert res["available"] is False
    assert res["research_status"] == krs.STATUS_UNAVAILABLE
    assert res["keyword_ideas"] == []
    assert res["interest_summary"] is None

    disabled_res = await krs.research_product_keywords(_hibiscus_product(), cfg=_cfg(KEYWORD_RESEARCH_ENABLED=False))
    assert disabled_res["available"] is False
    assert disabled_res["research_status"] == krs.STATUS_UNAVAILABLE


# 3. Autocomplete successful response (clearly labeled as Autocomplete, not Trends)
@pytest.mark.asyncio
async def test_autocomplete_successful_response_when_trends_unavailable(monkeypatch):
    krs._MEMORY_CACHE.clear()
    monkeypatch.setattr("app.services.keyword_research_service._get_cached_research", lambda key, ttl: None)
    monkeypatch.setattr("app.services.keyword_research_service._save_cached_research", lambda key, payload, ttl: None)

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        if "trends/api/explore" in url_str:
            return httpx.Response(429, text="Too Many Requests")
        if "suggestqueries.google.com" in url_str:
            return httpx.Response(200, json=["hibiscus plant", ["hibiscus plant online", "buy hibiscus plant"]])
        raise AssertionError(f"Unexpected URL: {url_str}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await krs.research_product_keywords(_hibiscus_product(), cfg=_cfg(), http_client=client)

    assert res["available"] is True
    assert res["research_status"] == krs.STATUS_AUTOCOMPLETE_COMPLETED
    assert "Google Trends" not in res["providers_used"]
    assert "Google Autocomplete" in res["providers_used"]
    for item in res["keyword_ideas"]:
        assert item["source"] == "google_autocomplete"
        assert item["provider"] == "Google Autocomplete"
        assert item["trend_interest"] is None
        assert item["is_rising"] is False


# 4. Autocomplete timeout (Trends succeeds -> Partial Research)
@pytest.mark.asyncio
async def test_autocomplete_timeout_reports_partial_research(monkeypatch):
    krs._MEMORY_CACHE.clear()
    monkeypatch.setattr(krs, "_TRENDS_COOLDOWN_UNTIL", None)
    monkeypatch.setattr("app.services.keyword_research_service._get_cached_research", lambda key, ttl: None)
    monkeypatch.setattr("app.services.keyword_research_service._save_cached_research", lambda key, payload, ttl: None)

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        if "trends/api/explore" in url_str:
            return httpx.Response(200, text=")]}'\n" + json.dumps({
                "widgets": [{"id": "RELATED_QUERIES", "token": "rel-tok", "request": {}}]
            }))
        if "widgetdata/relatedsearches" in url_str:
            return httpx.Response(200, text=")]}'\n" + json.dumps({
                "default": {"rankedList": [{"rankedKeyword": [{"query": "hibiscus flowering plant", "value": 80}]}]}
            }))
        if "suggestqueries.google.com" in url_str:
            raise httpx.ReadTimeout("autocomplete timed out", request=request)
        raise AssertionError(f"Unexpected URL: {url_str}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await krs.research_product_keywords(_hibiscus_product(), cfg=_cfg(), http_client=client)

    assert res["available"] is True
    assert res["research_status"] == krs.STATUS_PARTIAL
    assert res["provider_statuses"]["google_autocomplete"] == "timeout"


# 5. Duplicate keyword removal & 6. Product relevance filtering
@pytest.mark.asyncio
async def test_duplicate_removal_and_product_relevance_filtering(monkeypatch):
    krs._MEMORY_CACHE.clear()
    monkeypatch.setattr(krs, "_TRENDS_COOLDOWN_UNTIL", None)
    monkeypatch.setattr("app.services.keyword_research_service._get_cached_research", lambda key, ttl: None)
    monkeypatch.setattr("app.services.keyword_research_service._save_cached_research", lambda key, payload, ttl: None)

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        if "trends/api/explore" in url_str:
            return httpx.Response(200, text=")]}'\n" + json.dumps({
                "widgets": [{"id": "RELATED_QUERIES", "token": "rel-tok", "request": {}}]
            }))
        if "widgetdata/relatedsearches" in url_str:
            return httpx.Response(200, text=")]}'\n" + json.dumps({
                "default": {
                    "rankedList": [
                        {
                            "rankedKeyword": [
                                {"query": "Cricket Live Score", "value": 100},
                                {"query": "iPhone 16 Price India", "value": 95},
                                {"query": "Hibiscus Plant Online", "value": 75},
                            ]
                        }
                    ]
                }
            }))
        if "suggestqueries.google.com" in url_str:
            return httpx.Response(200, json=["hibiscus", ["hibiscus plant online", "buy hibiscus plant", "hibiscus flowering plant"]])
        raise AssertionError(f"Unexpected URL: {url_str}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        research = await krs.research_product_keywords(_hibiscus_product(), cfg=_cfg(), http_client=client)

    # Deduplicated across Trends & Autocomplete
    norm_kws = [item["keyword"].casefold() for item in research["keyword_ideas"]]
    assert len(norm_kws) == len(set(norm_kws))
    online_entry = next(i for i in research["keyword_ideas"] if i["keyword"].casefold() == "hibiscus plant online")
    assert "Google Trends" in online_entry["providers"]
    assert "Google Autocomplete" in online_entry["providers"]

    # Relevance filtering drops unrelated trending terms
    selection = select_keywords_for_product(_hibiscus_product(), research)
    selected_kws = [selection["primary_keyword"], *selection["supporting_keywords"], *selection["long_tail_keywords"]]
    assert all("cricket" not in kw.lower() and "iphone" not in kw.lower() for kw in selected_kws if kw)
    assert selection["primary_keyword"] is not None


# 8. Gemini selects only supplied keywords & 9. Cannot fabricate volume/trend claims & 10. SEO validation + retry
@pytest.mark.asyncio
async def test_gemini_uses_supplied_keywords_strips_claims_and_retries_validation(monkeypatch):
    async def fake_research(*args, **kwargs):
        return {
            "available": True,
            "status": krs.STATUS_TRENDS_COMPLETED,
            "research_status": krs.STATUS_TRENDS_COMPLETED,
            "providers_used": ["Google Trends", "Google Autocomplete", "Shopify Product Record"],
            "source": "Google Trends, Google Autocomplete, Shopify Product Record",
            "country": "IN",
            "language": "en",
            "retrieved_at": "2026-11-27T12:00:00Z",
            "collections": ["Flowering Plants"],
            "keyword_ideas": [
                {"keyword": "hibiscus plant", "source": "google_trends", "providers": ["Google Trends"], "trend_interest": 78, "is_rising": False},
                {"keyword": "buy hibiscus plant online", "source": "google_trends", "providers": ["Google Trends", "Google Autocomplete"], "trend_interest": None, "is_rising": True, "rising_value": "+180%"},
                {"keyword": "hibiscus flowering plant", "source": "google_autocomplete", "providers": ["Google Autocomplete"], "trend_interest": None, "is_rising": False},
            ],
        }

    calls = {"n": 0}

    async def fake_gemini(prompt: str) -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            # First attempt fails validation (too short title + too short description)
            return json.dumps({
                "seo_title_suggestion": "Hibiscus",
                "seo_description_suggestion": "Short desc...",
                "primary_keyword": "unresearched random keyword",
                "related_keywords": ["fake keyword"],
            })
        # Second attempt succeeds within 30-60 / 120-155 bounds
        return json.dumps({
            "seo_title_suggestion": "Buy Hibiscus Plant Online | GreenRoot Nursery",
            "seo_description_suggestion": "Shop live Hibiscus Plant online from GreenRoot for sunny balconies and home gardens. Delivered in a nursery pot with healthy foliage.",
            "primary_keyword": "unresearched random keyword",
            "related_keywords": ["fake keyword", "hibiscus flowering plant"],
            "suggested_handle": "hibiscus-plant",
            "keyword_selection_explanation": "Matches product identity and trend evidence.",
            "product_evidence_summary": "Verified Shopify title, tags, and description.",
        })

    monkeypatch.setattr("app.services.keyword_research_service.research_product_keywords", fake_research)
    monkeypatch.setattr("app.agent_guides.seo.generator.generate_gemini_text", fake_gemini)

    res = await SeoGenerator.generate_proposal(_hibiscus_product(), shop_domain="greenroot.myshopify.com")
    assert calls["n"] == 2  # Retried once after validation failure
    assert res["is_updated"] is True
    assert 30 <= len(res["proposed_updates"]["seo"]["title"]) <= 60
    assert 120 <= len(res["proposed_updates"]["seo"]["description"]) <= 155
    # Must NOT accept unresearched Gemini keywords
    assert res["seo_metadata"]["primary_keyword"] in {"hibiscus plant", "buy hibiscus plant online", "hibiscus flowering plant"}
    assert "unresearched random keyword" not in res["seo_metadata"]["supporting_keywords"]
    assert "fake keyword" not in res["seo_metadata"]["supporting_keywords"]

    # Claim stripping check
    cleaned = validate_seo_and_title_fields(
        _hibiscus_product(),
        seo_title="Hibiscus Plant Rank #1 | Guaranteed Ranking",
        seo_description="Buy Hibiscus Plant with high search volume and 100% trending monthly searches for your sunny garden bed.",
    )
    for forbidden in ("rank #1", "guaranteed ranking", "high search volume", "monthly searches", "100% trending"):
        assert forbidden not in (cleaned["seo_title"] or "").lower()
        assert forbidden not in (cleaned["seo_description"] or "").lower()

    # Central instructions enforce supplied-keyword-only rule
    instr = build_seo_instructions({"product_title": "Hibiscus Plant", "researched_keywords": []})
    assert "researched_keywords" in instr
    assert "Google Trends" in instr

    # Validation helper rejects invalid/empty/incomplete SEO
    ok, errs = validate_seo_proposal(
        seo_title="TBD",
        seo_description="Too short...",
        current_title="",
        current_description="",
        needs_title=True,
        needs_description=True,
        primary_keyword="hibiscus plant",
    )
    assert ok is False
    assert len(errs) >= 2


# 11. Existing single-product SEO workflow
@pytest.mark.asyncio
async def test_single_product_seo_proposal_workflow(monkeypatch):
    proposals_db = _make_fake_collection()
    mock_client = MagicMock()
    mock_client.get_product_by_id = AsyncMock(return_value=_hibiscus_product())

    async def fake_research(*args, **kwargs):
        return {
            "available": True,
            "status": krs.STATUS_TRENDS_COMPLETED,
            "research_status": krs.STATUS_TRENDS_COMPLETED,
            "providers_used": ["Google Trends", "Shopify Product Record"],
            "source": "Google Trends, Shopify Product Record",
            "country": "IN",
            "language": "en",
            "retrieved_at": "2026-11-27T12:00:00Z",
            "collections": ["Flowering Plants"],
            "keyword_ideas": [
                {"keyword": "hibiscus plant", "source": "google_trends", "providers": ["Google Trends"], "trend_interest": 72, "is_rising": False},
                {"keyword": "hibiscus flowering plant", "source": "google_trends", "providers": ["Google Trends"], "trend_interest": 55, "is_rising": True, "rising_value": "+120%"},
            ],
        }

    async def fake_gemini(prompt: str) -> str:
        return json.dumps({
            "seo_title_suggestion": "Buy Hibiscus Plant Online India | GreenRoot",
            "seo_description_suggestion": "Shop live Hibiscus Plant from GreenRoot for sunny balconies and home gardens. Delivered in a nursery pot with healthy foliage.",
            "primary_keyword": "hibiscus plant",
            "related_keywords": ["hibiscus flowering plant"],
            "suggested_handle": "hibiscus-plant",
        })

    monkeypatch.setattr("app.services.keyword_research_service.research_product_keywords", fake_research)
    monkeypatch.setattr("app.agent_guides.seo.generator.generate_gemini_text", fake_gemini)

    proposal = await create_shopify_facts_proposal(
        "gid://shopify/Product/501",
        shopify_client=mock_client,
        proposal_collection=proposals_db,
        settings=SimpleNamespace(SHOPIFY_STORE_DOMAIN="greenroot.myshopify.com"),
        prepare_description_proposal=prepare_description_proposal,
        shop_domain="greenroot.myshopify.com",
        improvement_type="seo",
        target_fields=["seo"],
    )

    assert proposal["proposed_updates"]["seo"]["title"]
    assert proposal["seo_metadata"]["primary_keyword"] == "hibiscus plant"
    assert proposal["keyword_research"]["research_status"] == krs.STATUS_TRENDS_COMPLETED
    assert proposal["keyword_research"]["country"] == "IN"


# 12. Existing bulk SEO workflow (partial failure + retry)
@pytest.mark.asyncio
async def test_bulk_seo_workflow_and_retry_failed_items(monkeypatch):
    jobs_db = _make_fake_collection()
    proposals_db = _make_fake_collection()
    monkeypatch.setattr("app.services.bulk_job_service.bulk_job_collection", jobs_db)
    monkeypatch.setattr("app.services.bulk_job_service.proposal_collection", proposals_db)

    products = [
        _hibiscus_product(),
        {**_hibiscus_product(), "id": "gid://shopify/Product/502", "title": "Aloe Vera Plant", "handle": "aloe-vera-plant", "tags": ["aloe", "succulent"]},
        {**_hibiscus_product(), "id": "gid://shopify/Product/503", "title": "Rosemary Herb", "handle": "rosemary-herb", "tags": ["rosemary", "herb"]},
    ]
    by_id = {p["id"]: p for p in products}
    mock_client = MagicMock()
    mock_client.get_product_by_id = AsyncMock(side_effect=lambda pid: by_id[pid])

    async def fake_research(prod, **kwargs):
        t = prod["title"].lower()
        return {
            "available": True,
            "status": krs.STATUS_AUTOCOMPLETE_COMPLETED,
            "research_status": krs.STATUS_AUTOCOMPLETE_COMPLETED,
            "providers_used": ["Google Autocomplete", "Shopify Product Record"],
            "source": "Google Autocomplete, Shopify Product Record",
            "country": "IN",
            "language": "en",
            "retrieved_at": "2026-11-27T12:00:00Z",
            "keyword_ideas": [
                {"keyword": t, "source": "google_autocomplete", "providers": ["Google Autocomplete"], "trend_interest": None, "is_rising": False},
                {"keyword": f"buy {t} online", "source": "google_autocomplete", "providers": ["Google Autocomplete"], "trend_interest": None, "is_rising": False},
            ],
        }

    fail_502 = {"fail": True}

    async def fake_gemini(prompt: str) -> str:
        if "Aloe Vera Plant" in prompt and fail_502["fail"]:
            raise RuntimeError("Transient Gemini timeout")
        if "Hibiscus Plant" in prompt:
            title_s = "Hibiscus Plant | GreenRoot Flowering Nursery"
            desc_s = "Shop live Hibiscus Plant from GreenRoot for sunny balconies and home gardens. Delivered in a nursery pot with healthy foliage."
            pk = "hibiscus plant"
        elif "Aloe Vera Plant" in prompt:
            title_s = "Aloe Vera Plant | GreenRoot Indoor Succulent"
            desc_s = "Shop live Aloe Vera Plant from GreenRoot for sunny windowsills and indoor spaces. Delivered in a nursery pot for your home."
            pk = "aloe vera plant"
        else:
            title_s = "Rosemary Herb | GreenRoot Culinary Garden Plant"
            desc_s = "Shop live Rosemary Herb from GreenRoot for sunny patios and kitchen gardens. Delivered in a nursery pot with fresh foliage."
            pk = "rosemary herb"
        return json.dumps({
            "seo_title_suggestion": title_s,
            "seo_description_suggestion": desc_s,
            "primary_keyword": pk,
            "related_keywords": [f"buy {pk} online"],
        })

    monkeypatch.setattr("app.services.keyword_research_service.research_product_keywords", fake_research)
    monkeypatch.setattr("app.agent_guides.seo.generator.generate_gemini_text", fake_gemini)

    async def fake_create_proposal(pid, **kwargs):
        return await create_shopify_facts_proposal(
            pid,
            shopify_client=mock_client,
            proposal_collection=proposals_db,
            settings=SimpleNamespace(SHOPIFY_STORE_DOMAIN="greenroot.myshopify.com"),
            prepare_description_proposal=prepare_description_proposal,
            shop_domain="greenroot.myshopify.com",
            improvement_type="seo",
            target_fields=["seo"],
        )

    job = BulkJobService.create_or_resume_bulk_job(
        task_id="task-bulk-seo-trends",
        conversation_id="conv-bulk-seo-trends",
        store="greenroot.myshopify.com",
        improvement_type="seo",
        target_fields=["seo"],
        candidates=[
            {"product_id": p["id"], "product_title": p["title"], "product": p}
            for p in products
        ],
    )

    after_first = await BulkJobService.process_next_batch(
        job["job_id"],
        create_proposal_fn=fake_create_proposal,
        batch_size=5,
    )
    assert len(after_first["completed_product_ids"]) == 2
    assert len(after_first["failed_product_ids"]) == 1

    fail_502["fail"] = False
    after_retry = await BulkJobService.retry_failed_items(
        job["job_id"],
        create_proposal_fn=fake_create_proposal,
    )
    assert len(after_retry["job"]["completed_product_ids"]) == 3
    assert len(after_retry["job"]["failed_product_ids"]) == 0
    assert proposals_db.count_documents({}) == 3


# 13. Approval and Shopify read-back verification remain unchanged
@pytest.mark.asyncio
async def test_seo_approval_rejection_and_readback_verification(monkeypatch):
    prop_oid = ObjectId()
    proposal_doc = {
        "_id": prop_oid,
        "product_id": "gid://shopify/Product/501",
        "product_title": "Hibiscus Plant",
        "store": "greenroot.myshopify.com",
        "approval_status": "pending",
        "lifecycle_status": "pending",
        "proposed_updates": {
            "seo": {
                "title": "Hibiscus Plant | GreenRoot Flowering Nursery",
                "description": "Shop live Hibiscus Plant from GreenRoot for sunny balconies and home gardens. Delivered in a nursery pot with healthy foliage.",
            }
        },
        "current_values": {"seo_title": "", "seo_description": ""},
    }
    coll = _make_fake_collection([proposal_doc])
    mock_client = AsyncMock()
    mock_settings = MagicMock(SHOPIFY_STORE_DOMAIN="greenroot.myshopify.com")

    rej = reject_description_proposal(
        str(prop_oid),
        proposal_collection=coll,
        settings=mock_settings,
        shop_domain="greenroot.myshopify.com",
    )
    assert rej["approval_status"] == "rejected"
    mock_client.update_product_fields.assert_not_called()

    proposal_doc["approval_status"] = "pending"
    proposal_doc["lifecycle_status"] = "pending"
    updated_product = {
        **_hibiscus_product(),
        "seo": proposal_doc["proposed_updates"]["seo"],
    }
    mock_client.normalize_product_id = lambda pid: pid
    mock_client.get_product_by_id = AsyncMock(side_effect=[_hibiscus_product(), updated_product])
    mock_client.update_product_fields = AsyncMock(return_value={"product": updated_product})

    invalidate_spy = MagicMock()
    monkeypatch.setattr("app.agent.proposals.executor.invalidate_audit_cache_for_product", invalidate_spy)

    approved = await approve_description_proposal(
        str(prop_oid),
        shopify_client=mock_client,
        proposal_collection=coll,
        settings=mock_settings,
        shop_domain="greenroot.myshopify.com",
    )
    assert approved["approval_status"] == "approved"
    assert approved["verified"] is True
    call_args = mock_client.update_product_fields.await_args
    sent_fields = call_args.kwargs.get("updates") or {}
    assert "seo" in sent_fields
    invalidate_spy.assert_called_once()


# 14. Regression Group 1: Multi-word title Autocomplete fallback + off-topic relevance filtering
@pytest.mark.asyncio
async def test_multiword_title_autocomplete_fallback_and_relevance_filtering(monkeypatch):
    krs._MEMORY_CACHE.clear()
    monkeypatch.setattr(krs, "_TRENDS_COOLDOWN_UNTIL", None)
    monkeypatch.setattr("app.services.keyword_research_service._get_cached_research", lambda key, ttl: None)
    monkeypatch.setattr("app.services.keyword_research_service._save_cached_research", lambda key, payload, ttl: None)

    golden_rose = {
        "id": "gid://shopify/Product/901",
        "title": "Golden Orange Rose Plant",
        "handle": "golden-orange-rose-plant",
        "vendor": "GreenRoot",
        "productType": "Flowering Plant",
        "tags": ["rose", "outdoor", "flowering"],
        "collections": {"nodes": [{"title": "Garden Roses"}]},
        "descriptionHtml": "<p>Live Golden Orange Rose flowering plant in a nursery pot for home gardens.</p>",
        "seo": {"title": "", "description": ""},
    }

    queried_terms: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        if "trends/api/explore" in url_str:
            return httpx.Response(429, text="Too Many Requests")
        if "suggestqueries.google.com" in url_str:
            q = request.url.params.get("q", "")
            queried_terms.append(q)
            if q in {"Golden Orange Rose Plant", "buy Golden Orange Rose Plant", "Golden Orange Rose Plant online"}:
                return httpx.Response(200, json=[q, []])
            if q == "Rose Plant":
                return httpx.Response(200, json=[q, ["rose plant", "rose plant online", "rose plant drawing"]])
            if q == "Golden Orange Rose":
                return httpx.Response(200, json=[q, ["golden orange rose", "golden rose orange lipstick", "golden rose orange county"]])
            if q == "Flowering Plant":
                return httpx.Response(200, json=[q, ["flowering plants for home", "flowering plants online"]])
            return httpx.Response(200, json=[q, []])
        raise AssertionError(f"Unexpected URL: {url_str}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        research = await krs.research_product_keywords(golden_rose, cfg=_cfg(), http_client=client)

    assert "Rose Plant" in queried_terms
    assert "Flowering Plant" in queried_terms
    assert research["available"] is True
    assert research["research_status"] == krs.STATUS_AUTOCOMPLETE_COMPLETED
    assert research["provider_statuses"]["google_trends"] == "rate_limited"
    assert research["provider_statuses"]["google_autocomplete"] == "ok"

    selection = select_keywords_for_product(golden_rose, research)
    all_selected = [selection["primary_keyword"], *selection["supporting_keywords"], *selection["long_tail_keywords"]]
    assert selection["primary_keyword"] is not None
    for off_topic in ("lipstick", "county", "drawing"):
        assert all(off_topic not in kw.lower() for kw in all_selected if kw)


# 15. Regression Group 2: Google Trends HTTP 429 cooldown & short failure caching
@pytest.mark.asyncio
async def test_google_trends_429_cooldown_and_short_failure_cache(monkeypatch):
    krs._MEMORY_CACHE.clear()
    monkeypatch.setattr(krs, "_TRENDS_COOLDOWN_UNTIL", None)
    monkeypatch.setattr(
        "app.services.keyword_research_service._get_cached_research",
        lambda key, ttl: ({**krs._MEMORY_CACHE[key][1], "cache_hit": True} if key in krs._MEMORY_CACHE else None),
    )
    saved_ttls: list[int] = []

    def fake_save(key, payload, ttl):
        saved_ttls.append(ttl)
        krs._MEMORY_CACHE[key] = (None, payload)

    monkeypatch.setattr("app.services.keyword_research_service._save_cached_research", fake_save)

    trends_calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        if "trends/api/explore" in url_str:
            trends_calls["count"] += 1
            return httpx.Response(429, text="Too Many Requests")
        if "suggestqueries.google.com" in url_str:
            return httpx.Response(200, json=[request.url.params.get("q", ""), []])
        raise AssertionError(f"Unexpected URL: {url_str}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        first = await krs.research_product_keywords(_hibiscus_product(), cfg=_cfg(), http_client=client)
        # Immediate second call for a different product must NOT hit Trends due to 429 cooldown
        second_trends = await krs.fetch_google_trends_keywords(["rose plant"], cfg=_cfg(), http_client=client)
        # Immediate repeat call for same product hits short failure cache
        repeat = await krs.research_product_keywords(_hibiscus_product(), cfg=_cfg(), http_client=client)

    assert trends_calls["count"] == 1
    assert first["research_status"] == krs.STATUS_SHOPIFY_ONLY
    assert first["provider_statuses"]["google_trends"] == "rate_limited"
    assert second_trends["status"] == "rate_limited"
    assert "cooldown" in second_trends["reason"].lower()
    assert repeat["cache_hit"] is True
    assert saved_ttls and saved_ttls[0] <= krs._FAILURE_CACHE_TTL_SECONDS


# 16. Regression Group 3: Google Trends cookie warm-up & parsing
@pytest.mark.asyncio
async def test_google_trends_cookie_warmup_and_parsing(monkeypatch):
    monkeypatch.setattr(krs, "_TRENDS_COOLDOWN_UNTIL", None)
    visited: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        visited.append(url_str)
        if "trends.google.com/trends/?" in url_str:
            return httpx.Response(200, text="<html>ok</html>", headers={"set-cookie": "NID=abc; Path=/"})
        if "trends/api/explore" in url_str:
            return httpx.Response(200, text=")]}'\n" + json.dumps({
                "widgets": [
                    {"id": "TIMESERIES", "token": "ts1", "request": {}},
                    {"id": "RELATED_QUERIES", "token": "rq1", "request": {}},
                ]
            }))
        if "widgetdata/multiline" in url_str:
            return httpx.Response(200, text=")]}',\n" + json.dumps({
                "default": {"timelineData": [{"value": [50]}, {"value": [60]}, {"value": [70]}, {"value": [80]}]}
            }))
        if "widgetdata/relatedsearches" in url_str:
            return httpx.Response(200, text=")]}',\n" + json.dumps({
                "default": {"rankedList": [{"rankedKeyword": [{"query": "rose plant care", "value": 90}]}]}
            }))
        raise AssertionError(f"Unexpected URL: {url_str}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await krs.fetch_google_trends_keywords(
            ["rose plant"],
            country="IN",
            language="en",
            cfg=_cfg(),
            http_client=client,
            warm_up_session=True,
        )

    assert any("trends.google.com/trends/?" in u for u in visited)
    assert res["available"] is True
    assert res["status"] == "ok"
    assert any(k["keyword"] == "rose plant care" for k in res["keywords"])


# 17. Regression: Broken existing meta description ("known for its .") triggers SEO improvement & is rejected by validator
def test_incomplete_existing_description_triggers_evaluation_and_fails_validation():
    from app.agent_guides.seo.evaluator import SeoEvaluator

    broken_product = {
        **_hibiscus_product(),
        "title": "Red Rose Plant",
        "seo": {
            "title": "",
            "description": "Buy the vibrant Red Rose Plant from Mira Nursery. A classic flowering garden plant known for its . Order yours today!",
        },
    }
    ev = SeoEvaluator.evaluate(broken_product)
    assert ev["description_needs_improvement"] is True
    assert ev["description_evaluation"]["status"] == "weak"

    ok, errs = validate_seo_proposal(
        seo_title="Red Rose Plant | Mira Nursery Flowering Garden",
        seo_description="Buy the vibrant Red Rose Plant from Mira Nursery. A classic flowering garden plant known for its . Order yours today!",
        current_title="",
        current_description="",
        needs_title=True,
        needs_description=True,
        primary_keyword="red rose plant",
    )
    assert ok is False
    assert any("incomplete" in e.lower() for e in errs)


# 18. Regression: Unrelated pending general proposal is not overwritten, and DB values match returned SEO proposal
@pytest.mark.asyncio
async def test_seo_proposal_preserves_unrelated_pending_and_persists_exact_research(monkeypatch):
    old_general_oid = ObjectId()
    old_general_doc = {
        "_id": old_general_oid,
        "product_id": "gid://shopify/Product/501",
        "product_title": "Hibiscus Plant",
        "store": "greenroot.myshopify.com",
        "improvement_type": None,
        "approval_status": "pending",
        "lifecycle_status": "pending",
        "proposed_updates": {"title": "Old General Title", "seo": {"title": "Old", "description": "Old"}},
    }
    proposals_db = _make_fake_collection([old_general_doc])
    mock_client = MagicMock()
    mock_client.get_product_by_id = AsyncMock(return_value=_hibiscus_product())

    async def fake_research(*args, **kwargs):
        return {
            "available": True,
            "status": krs.STATUS_TRENDS_COMPLETED,
            "research_status": krs.STATUS_TRENDS_COMPLETED,
            "providers_used": ["Google Trends", "Google Autocomplete", "Shopify Product Record"],
            "source": "Google Trends, Google Autocomplete, Shopify Product Record",
            "country": "IN",
            "language": "en",
            "retrieved_at": "2026-11-27T12:00:00Z",
            "collections": ["Flowering Plants"],
            "keyword_ideas": [
                {"keyword": "hibiscus plant", "source": "google_trends", "providers": ["Google Trends"], "trend_interest": 72, "is_rising": False},
                {"keyword": "hibiscus plant online", "source": "google_autocomplete", "providers": ["Google Autocomplete"], "trend_interest": None, "is_rising": False},
            ],
        }

    async def fake_gemini(prompt: str) -> str:
        return json.dumps({
            "seo_title_suggestion": "Buy Hibiscus Plant Online India | GreenRoot",
            "seo_description_suggestion": "Shop live Hibiscus Plant from GreenRoot for sunny balconies and home gardens. Delivered in a nursery pot with healthy foliage.",
            "primary_keyword": "hibiscus plant",
            "related_keywords": ["hibiscus plant online"],
            "suggested_handle": "hibiscus-plant",
        })

    monkeypatch.setattr("app.services.keyword_research_service.research_product_keywords", fake_research)
    monkeypatch.setattr("app.agent_guides.seo.generator.generate_gemini_text", fake_gemini)

    returned = await create_shopify_facts_proposal(
        "gid://shopify/Product/501",
        shopify_client=mock_client,
        proposal_collection=proposals_db,
        settings=SimpleNamespace(SHOPIFY_STORE_DOMAIN="greenroot.myshopify.com"),
        prepare_description_proposal=prepare_description_proposal,
        shop_domain="greenroot.myshopify.com",
        improvement_type="seo",
        target_fields=["seo"],
    )

    # Unrelated pending general proposal must remain untouched
    unchanged_old = proposals_db.find_one({"_id": old_general_oid})
    assert unchanged_old["proposed_updates"]["title"] == "Old General Title"

    # New SEO proposal is persisted separately and matches returned payload exactly
    assert returned["proposal_id"] != str(old_general_oid)
    persisted = proposals_db.find_one({"_id": ObjectId(returned["proposal_id"])})
    assert persisted is not None
    assert persisted["proposed_updates"] == returned["proposed_updates"]
    assert persisted["keyword_research"]["research_status"] == krs.STATUS_TRENDS_COMPLETED
    assert persisted["seo_metadata"]["primary_keyword"] == "hibiscus plant"


# 19. Regression: Single-product SEO merchant response follows structured 5-part format
@pytest.mark.asyncio
async def test_single_seo_task_execution_formats_structured_merchant_response(monkeypatch):
    from app.agent.workflows.task_execution import execute_planned_task

    async def fake_create_seo(pid, **kwargs):
        return {
            "proposal_id": str(ObjectId()),
            "product_id": pid,
            "product_title": "Red Rose Plant",
            "improvement_type": "seo",
            "target_fields": ["seo"],
            "approval_status": "pending",
            "lifecycle_status": "pending",
            "current_values": {
                "seo_title": "",
                "seo_description": "Buy the vibrant Red Rose Plant from Mira Nursery.",
            },
            "proposed_updates": {
                "seo": {
                    "title": "Red Rose Plant | Mira Nursery Flowering Plant",
                    "description": "Shop live Red Rose Plant from Mira Nursery for sunny balconies, patios, and home gardens. Delivered in a nursery pot for outdoor spaces.",
                }
            },
            "field_reasons": {
                "seo_title": "Optimized SEO title (45 characters) within 30–60 character target.",
                "seo_description": "Formatted search engine meta description (138 characters) within 120–155 character target.",
            },
            "keyword_research": {
                "research_status": "Trends Research Completed",
                "primary_keyword": "red rose plant",
                "supporting_keywords": ["red rose plant online", "rose plant price"],
                "providers_used": ["Google Trends", "Google Autocomplete", "Shopify Product Record"],
                "country": "IN",
                "language": "en",
                "trend_interest": 56,
            },
            "seo_metadata": {},
        }

    saved_msgs = []
    result = await execute_planned_task(
        "Improve SEO for Red Rose Plant",
        "conv-seo-msg",
        {
            "task_type": "improve_catalog",
            "scope": "specific_product",
            "improvement_type": "seo",
            "target_fields": ["seo"],
            "resolved_products": [
                {"product_id": "gid://shopify/Product/15392971260009", "product_title": "Red Rose Plant"}
            ],
        },
        "task-seo-msg",
        update_task_fn=lambda *args, **kwargs: None,
        audit_catalog_tool_fn=AsyncMock(return_value={}),
        prioritize_description_products_fn=lambda *args, **kwargs: [],
        extract_product_limit_fn=lambda *args, **kwargs: None,
        inspect_product_tool_fn=AsyncMock(return_value={}),
        get_suggestions_tool_fn=AsyncMock(return_value={}),
        save_message_fn=lambda conv_id, role, content, **kwargs: saved_msgs.append(content),
        create_shopify_facts_proposal_fn=fake_create_seo,
    )

    msg = saved_msgs[-1]
    assert "Trends Research Completed" in msg
    assert "red rose plant" in msg
    assert "Google Trends, Google Autocomplete, Shopify Product Record" in msg
    assert "IN (en)" in msg
    assert "56/100" in msg
    assert "45 chars" in msg
    assert "136 chars" in msg
    assert "Nothing has been changed in Shopify yet." in msg


# 20. Regression: Complete commercial SEO package (descriptionHtml, highlights, tags, image_seo, FAQs, seasonal/local, freshness/intent, protected field safety)
@pytest.mark.asyncio
async def test_complete_commercial_seo_package_freshness_intent_and_protected_fields(monkeypatch):
    from app.shopify.mutations import validate_and_build_product_input

    krs._MEMORY_CACHE.clear()
    monkeypatch.setattr(krs, "_TRENDS_COOLDOWN_UNTIL", None)
    monkeypatch.setattr(
        "app.services.keyword_research_service._get_cached_research",
        lambda key, ttl: ({**krs._MEMORY_CACHE[key][1], "cache_hit": True} if key in krs._MEMORY_CACHE else None),
    )
    monkeypatch.setattr("app.services.keyword_research_service._save_cached_research", lambda key, payload, ttl: krs._MEMORY_CACHE.__setitem__(key, (None, payload)))

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        if "trends/api/explore" in url_str:
            return httpx.Response(200, text=")]}'\n" + json.dumps({
                "widgets": [{"id": "RELATED_QUERIES", "token": "rq", "request": {}}]
            }))
        if "widgetdata/relatedsearches" in url_str:
            return httpx.Response(200, text=")]}',\n" + json.dumps({
                "default": {
                    "rankedList": [
                        {"rankedKeyword": [{"query": "hibiscus plant", "value": 85}]},
                        {"rankedKeyword": [{"query": "buy hibiscus plant online india", "value": 200, "formattedValue": "+200%"}]},
                    ]
                }
            }))
        if "suggestqueries.google.com" in url_str:
            return httpx.Response(200, json=[request.url.params.get("q", ""), ["hibiscus plant diwali gift"]])
        raise AssertionError(f"Unexpected URL: {url_str}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        live_res = await krs.research_product_keywords(_hibiscus_product(), cfg=_cfg(), http_client=client)
        cached_res = await krs.research_product_keywords(_hibiscus_product(), cfg=_cfg(), http_client=client)

    assert live_res["is_cached"] is False
    assert live_res["research_freshness"] == "Live"
    assert cached_res["is_cached"] is True
    assert cached_res["research_freshness"] == "Cached"

    intents = {item["keyword"]: item["intents"] for item in live_res["keyword_ideas"]}
    assert "commercial" in intents["buy hibiscus plant online india"]
    assert "local" in intents["buy hibiscus plant online india"]
    assert "seasonal" in intents["hibiscus plant diwali gift"]

    async def fake_research(*args, **kwargs):
        return live_res

    async def fake_gemini(prompt: str) -> str:
        return json.dumps({
            "seo_title_suggestion": "Buy Hibiscus Plant Online India | GreenRoot",
            "seo_description_suggestion": "Shop live Hibiscus Plant from GreenRoot for sunny balconies and home gardens. Delivered in a nursery pot with healthy foliage.",
            "product_description_suggestion": (
                "<h3>Live Hibiscus Plant for Sunny Gardens</h3>"
                "<p>Bring vibrant outdoor color to your balcony or patio with this live Hibiscus Plant from GreenRoot. "
                "Supplied in a nursery pot, this flowering plant fits naturally into sunny home gardens and outdoor spaces.</p>"
            ),
            "product_highlights": [
                "Live Hibiscus flowering plant from GreenRoot",
                "Supplied in a nursery pot for outdoor gardens and balconies",
            ],
            "suggested_tags": ["hibiscus plant", "flowering plant", "garden gift"],
            "image_seo": {
                "alt_text": "Live Hibiscus Plant in a nursery pot by GreenRoot",
                "filename": "hibiscus-plant-greenroot.jpg",
                "keywords": ["hibiscus plant", "flowering plant"],
            },
            "faqs": [
                {
                    "question": "Where is this Hibiscus Plant suited to grow?",
                    "answer": "According to the product listing, it is suited for sunny balconies and home gardens.",
                }
            ],
            "seasonal_local_opportunities": [
                {
                    "opportunity": "Festive gifting in India",
                    "keywords": ["hibiscus plant diwali gift"],
                    "note": "Optional seasonal opportunity based on autocomplete search interest.",
                }
            ],
            "primary_keyword": "hibiscus plant",
            "related_keywords": ["buy hibiscus plant online india", "hibiscus plant diwali gift"],
            "suggested_handle": "hibiscus-plant",
        })

    monkeypatch.setattr("app.services.keyword_research_service.research_product_keywords", fake_research)
    monkeypatch.setattr("app.agent_guides.seo.generator.generate_gemini_text", fake_gemini)

    res = await SeoGenerator.generate_proposal(_hibiscus_product(), shop_domain="greenroot.myshopify.com")
    assert res["is_updated"] is True
    assert "seo" in res["proposed_updates"]
    assert "descriptionHtml" in res["proposed_updates"]
    assert "tags" in res["proposed_updates"]
    assert len(res["seo_metadata"]["product_highlights"]) == 2
    assert res["seo_metadata"]["image_seo"]["filename"] == "hibiscus-plant-greenroot.jpg"
    assert len(res["seo_metadata"]["faqs"]) == 1
    assert res["seo_metadata"]["faq_schema_installed"] is False
    assert len(res["seo_metadata"]["seasonal_local_opportunities"]) == 1
    assert res["keyword_research"]["research_freshness"] == "Live"

    # Protected fields (price, sku, barcode, inventory) are never allowed in Shopify mutations
    with pytest.raises(ValueError):
        validate_and_build_product_input("gid://shopify/Product/501", {"price": "9.99", "sku": "X"})


# 21. Regression: Multi-intent classification, cache backfill, and weak long-tail filtering ("red rose plant name")
@pytest.mark.asyncio
async def test_multi_intent_cache_backfill_and_weak_long_tail_filtering(monkeypatch):
    legacy_cached_payload = {
        "product_id": "gid://shopify/Product/15392971260009",
        "product_title": "Red Rose Plant",
        "country": "IN",
        "language": "en",
        "retrieved_at": "2026-11-27T11:31:25Z",
        "available": True,
        "research_status": "Trends Research Completed",
        "providers_used": ["Google Trends", "Google Autocomplete", "Shopify Product Record"],
        "source": "Google Trends, Google Autocomplete, Shopify Product Record",
        "keyword_ideas": [
            {"keyword": "Red Rose Plant", "source": "google_trends", "provider": "Google Trends", "trend_interest": 56, "is_rising": True},
            {"keyword": "buy red rose plant", "source": "google_autocomplete", "provider": "Google Autocomplete"},
            {"keyword": "red rose plant online", "source": "google_autocomplete", "provider": "Google Autocomplete"},
            {"keyword": "red rose plants for sale near me", "source": "google_autocomplete", "provider": "Google Autocomplete"},
            {"keyword": "red rose plant name", "source": "google_autocomplete", "provider": "Google Autocomplete"},
            {"keyword": "red rose plant direction as per vastu", "source": "google_autocomplete", "provider": "Google Autocomplete"},
        ],
    }
    monkeypatch.setattr("app.services.keyword_research_service._get_cached_research", lambda key, ttl: dict(legacy_cached_payload))

    red_rose = {
        "id": "gid://shopify/Product/15392971260009",
        "title": "Red Rose Plant",
        "productType": "Flowering Plant",
        "tags": ["flowering plant", "garden plant", "red rose", "rose plant"],
        "descriptionHtml": "<p>Expertly supplied in a convenient nursery pot for balconies, patios, and sunny gardens.</p>",
    }
    res = await krs.research_product_keywords(red_rose, cfg=_cfg())
    assert res["is_cached"] is True
    assert res["research_freshness"] == "Cached"

    sel = select_keywords_for_product(red_rose, res)
    assert "commercial" in sel["intent_summary"]
    assert "local" in sel["intent_summary"]
    all_kws = [sel["primary_keyword"], *sel["supporting_keywords"], *sel["long_tail_keywords"]]
    assert "red rose plant name" not in all_kws
    assert "red rose plant direction as per vastu" not in all_kws


# 22. Regression: Permanent SEO rules work dynamically across non-plant categories (pots, tools)
@pytest.mark.asyncio
async def test_permanent_seo_rules_work_across_multiple_product_categories(monkeypatch):
    pot_product = {
        "id": "gid://shopify/Product/701",
        "title": "Terracotta Planter Pot",
        "handle": "terracotta-planter-pot",
        "vendor": "EarthCraft",
        "productType": "Planter Pot",
        "tags": ["terracotta", "planter", "pot"],
        "descriptionHtml": "<p>Handcrafted terracotta planter pot with drainage hole for indoor and patio plants.</p>",
        "seo": {"title": "", "description": ""},
    }
    tool_product = {
        "id": "gid://shopify/Product/702",
        "title": "Carbon Steel Pruning Shears",
        "handle": "carbon-steel-pruning-shears",
        "vendor": "GardenPro",
        "productType": "Garden Tool",
        "tags": ["pruning shears", "garden tool"],
        "descriptionHtml": "<p>Durable carbon steel pruning shears for clean garden trimming.</p>",
        "seo": {"title": "", "description": ""},
    }

    captured_prompts: list[str] = []

    async def fake_research(prod, **kwargs):
        t = prod["title"].lower()
        return {
            "available": True,
            "status": krs.STATUS_AUTOCOMPLETE_COMPLETED,
            "research_status": krs.STATUS_AUTOCOMPLETE_COMPLETED,
            "research_freshness": "Live",
            "is_cached": False,
            "providers_used": ["Google Autocomplete", "Shopify Product Record"],
            "source": "Google Autocomplete, Shopify Product Record",
            "country": "IN",
            "language": "en",
            "retrieved_at": "2026-11-27T12:00:00Z",
            "keyword_ideas": [
                {"keyword": t, "intents": ["informational"], "intent": "informational", "source": "google_autocomplete", "providers": ["Google Autocomplete"]},
                {"keyword": f"buy {t} online", "intents": ["commercial"], "intent": "commercial", "source": "google_autocomplete", "providers": ["Google Autocomplete"]},
                {"keyword": f"{t} price india", "intents": ["commercial", "local"], "intent": "commercial", "source": "google_autocomplete", "providers": ["Google Autocomplete"]},
                {"keyword": f"{t} for home garden", "intents": ["informational"], "intent": "informational", "source": "google_autocomplete", "providers": ["Google Autocomplete"]},
            ],
        }

    async def fake_gemini(prompt: str) -> str:
        captured_prompts.append(prompt)
        if "Terracotta Planter Pot" in prompt:
            return json.dumps({
                "seo_title_suggestion": "Buy Terracotta Planter Pot Online | EarthCraft",
                "seo_description_suggestion": "Shop handcrafted Terracotta Planter Pot from EarthCraft with a drainage hole for indoor and patio plants. Explore sizes and order online today.",
                "product_description_suggestion": "<h2>Terracotta Planter Pot</h2><p>Handcrafted Terracotta Planter Pot by EarthCraft featuring a built-in drainage hole for indoor and patio plants.</p>",
                "product_highlights": ["Handcrafted terracotta construction", "Built-in drainage hole"],
                "suggested_tags": ["terracotta pot", "planter pot"],
                "image_seo": {"alt_text": "EarthCraft Terracotta Planter Pot", "filename": "terracotta-planter-pot.jpg", "keywords": ["terracotta planter pot"]},
                "faqs": [{"question": "Does this pot have a drainage hole?", "answer": "Yes, it includes a drainage hole."}],
                "primary_keyword": "buy terracotta planter pot online",
                "related_keywords": ["terracotta planter pot", "terracotta planter pot price india"],
                "suggested_handle": "terracotta-planter-pot",
            })
        return json.dumps({
            "seo_title_suggestion": "Buy Carbon Steel Pruning Shears Online | GardenPro",
            "seo_description_suggestion": "Shop Carbon Steel Pruning Shears from GardenPro for clean garden trimming. Built for reliable home gardening tasks. Order yours online today.",
            "product_description_suggestion": "<h2>Carbon Steel Pruning Shears</h2><p>Carbon Steel Pruning Shears by GardenPro designed for clean garden trimming.</p>",
            "product_highlights": ["Carbon steel blades", "Clean garden trimming"],
            "suggested_tags": ["pruning shears", "garden tool"],
            "image_seo": {"alt_text": "GardenPro Carbon Steel Pruning Shears", "filename": "carbon-steel-pruning-shears.jpg", "keywords": ["carbon steel pruning shears"]},
            "faqs": [{"question": "What are these shears used for?", "answer": "They are designed for clean garden trimming."}],
            "primary_keyword": "buy carbon steel pruning shears online",
            "related_keywords": ["carbon steel pruning shears", "carbon steel pruning shears price india"],
            "suggested_handle": "carbon-steel-pruning-shears",
        })

    monkeypatch.setattr("app.services.keyword_research_service.research_product_keywords", fake_research)
    monkeypatch.setattr("app.agent_guides.seo.generator.generate_gemini_text", fake_gemini)

    proposals_db = _make_fake_collection()
    for prod in (pot_product, tool_product):
        mock_client = MagicMock()
        mock_client.get_product_by_id = AsyncMock(return_value=prod)
        saved = await create_shopify_facts_proposal(
            prod["id"],
            shopify_client=mock_client,
            proposal_collection=proposals_db,
            settings=SimpleNamespace(SHOPIFY_STORE_DOMAIN="greenroot.myshopify.com"),
            prepare_description_proposal=prepare_description_proposal,
            shop_domain="greenroot.myshopify.com",
            improvement_type="seo",
            target_fields=["seo"],
        )
        assert saved["proposed_updates"]["seo"]["title"]
        assert saved["seo_metadata"]["suggested_handle"] == prod["handle"]
        assert len(saved["seo_metadata"]["product_highlights"]) >= 2
        assert len(saved["seo_metadata"]["faqs"]) >= 1

    # Verify Gemini received all Phase 3 context fields
    for p_text in captured_prompts:
        for required_key in (
            "verified_product_facts",
            "recommended_primary_keyword",
            "recommended_supporting_keywords",
            "recommended_long_tail_keywords",
            "intent_summary",
            "keyword_research_status",
            "seasonal_local_evidence",
        ):
            assert required_key in p_text


# 23. Regression: Commercial/transactional prioritization, informational separation, quality gate, and tag filtering
@pytest.mark.asyncio
async def test_carrot_commercial_intent_prioritization_quality_gate_and_tag_filtering(monkeypatch):
    from app.agent.recommender import suggest_store_aligned_tags

    krs._MEMORY_CACHE.clear()
    monkeypatch.setattr(krs, "_TRENDS_COOLDOWN_UNTIL", None)
    monkeypatch.setattr("app.services.keyword_research_service._get_cached_research", lambda key, ttl: None)
    monkeypatch.setattr("app.services.keyword_research_service._save_cached_research", lambda key, payload, ttl: None)

    carrot_product = {
        "id": "gid://shopify/Product/15393412939881",
        "title": "Carrot Vegetable Seeds",
        "vendor": "GreenRoot",
        "productType": "Vegetable Seeds",
        "category": {"fullName": "Uncategorized"},
        "tags": ["carrot", "home gardening", "kitchen garden", "vegetable seeds"],
        "descriptionHtml": "<p>Quality carrot seeds for growing fresh carrots in containers, raised beds, or home gardens.</p>",
    }

    # 1. Intent classification checks
    assert "transactional" in krs.classify_keyword_intents("buy carrot seeds online")
    assert "commercial" in krs.classify_keyword_intents("carrot vegetable seeds price")
    assert krs.classify_keyword_intents("can you eat carrot seeds") == ["informational"]

    # 2. Autocomplete triggers fallback when primary returns only trivia questions
    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        if "trends/api/explore" in url_str:
            return httpx.Response(429, text="rate limited")
        if "suggestqueries.google.com" in url_str:
            q = request.url.params.get("q", "")
            if q == "Carrot Vegetable Seeds":
                return httpx.Response(200, json=[q, ["are there carrot seeds", "can you eat carrot seeds", "how many carrots does one carrot seed produce"]])
            if q == "buy Carrot Seeds":
                return httpx.Response(200, json=[q, ["buy carrot seeds online", "buy carrot seeds india"]])
            if q == "Carrot Seeds price":
                return httpx.Response(200, json=[q, ["carrot seeds price", "carrot vegetable seeds price"]])
            return httpx.Response(200, json=[q, []])
        raise AssertionError(f"Unexpected URL: {url_str}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await krs.research_product_keywords(carrot_product, cfg=_cfg(), http_client=client)

    sel = select_keywords_for_product(carrot_product, res)
    assert sel["commercial_keywords_available"] is True
    assert sel["commercial_relevance_status"] == "Commercial Keywords Available"
    assert any(k in sel["supporting_keywords"] for k in ("buy carrot seeds online", "carrot seeds price", "carrot vegetable seeds price"))
    # Trivia questions must NOT be in commercial supporting_keywords
    for q in ("are there carrot seeds", "can you eat carrot seeds", "how many carrots does one carrot seed produce"):
        assert q not in sel["supporting_keywords"]
        assert q in sel["informational_keywords"]

    # 3. Quality gate when no commercial keywords exist (honest limitation, no fabrication)
    info_only_research = {
        "available": True,
        "research_status": krs.STATUS_AUTOCOMPLETE_COMPLETED,
        "providers_used": ["Google Autocomplete", "Shopify Product Record"],
        "country": "IN",
        "language": "en",
        "keyword_ideas": [
            {"keyword": "can you eat carrot seeds", "intents": ["informational"], "source": "google_autocomplete", "providers": ["Google Autocomplete"]},
            {"keyword": "are there carrot seeds", "intents": ["informational"], "source": "google_autocomplete", "providers": ["Google Autocomplete"]},
        ],
    }
    info_sel = select_keywords_for_product(carrot_product, info_only_research)
    assert info_sel["commercial_keywords_available"] is False
    assert info_sel["commercial_relevance_status"] == "Limited Commercial Evidence (Informational Only)"
    assert info_sel["commercial_supporting_keywords"] == []

    # 4. Generic & duplicate tag filtering
    tags_out = suggest_store_aligned_tags(
        carrot_product,
        raw_suggested_tags=["Uncategorized", "Carrot", "carrot seeds online", "GREENROOT"],
    )
    assert "Uncategorized" not in tags_out
    assert sum(1 for t in tags_out if t.lower() == "carrot") == 1
    assert sum(1 for t in tags_out if t.lower() == "greenroot") == 1


# 24. Regression: Dynamic attribute extraction, non-truncating rewrite retry, and unsupported-claim/stuffing rejection
@pytest.mark.asyncio
async def test_attribute_extraction_non_truncating_retry_and_unsupported_claim_rejection(monkeypatch):
    from app.agent.recommender import extract_verified_product_attributes

    # 1. Product WITH verified pack quantity & differentiator
    rich_seeds = {
        "id": "gid://shopify/Product/801",
        "title": "Organic Red Carrot Seeds (230 Seeds)",
        "vendor": "GreenRoot",
        "productType": "Vegetable Seeds",
        "tags": ["organic", "carrot seeds"],
        "descriptionHtml": "<p>Organic carrot seeds for kitchen gardens, pots, and raised beds.</p>",
        "seo": {"title": "", "description": ""},
    }
    attrs = extract_verified_product_attributes(rich_seeds)
    assert any("230" in q for q in attrs["pack_quantity_or_size"])
    assert "organic" in attrs["verified_differentiators"]
    assert attrs["intended_use"]

    # 2. Validation rejects unsupported claims & keyword stuffing without silent truncation
    ok_claims, errs_claims = validate_seo_proposal(
        seo_title="Buy Carrot Seeds Online | Free Shipping Discount",
        seo_description="Buy Carrot Seeds with 100% organic non-GMO certification and fast delivery for your home garden today.",
        current_title="",
        current_description="",
        needs_title=True,
        needs_description=True,
        primary_keyword="carrot seeds",
        facts_corpus="Carrot Vegetable Seeds GreenRoot home garden",
    )
    assert ok_claims is False
    assert any("Unsupported claim" in e for e in errs_claims)

    # 3. Over-length meta triggers natural rewrite retry instead of silent truncation
    async def fake_research(*args, **kwargs):
        return {
            "available": True,
            "research_status": krs.STATUS_AUTOCOMPLETE_COMPLETED,
            "research_freshness": "Live",
            "is_cached": False,
            "providers_used": ["Google Autocomplete", "Shopify Product Record"],
            "country": "IN",
            "language": "en",
            "keyword_ideas": [
                {"keyword": "buy organic red carrot seeds", "intents": ["transactional"], "source": "google_autocomplete", "providers": ["Google Autocomplete"]},
            ],
        }

    calls = {"n": 0}

    async def fake_gemini(prompt: str) -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            return json.dumps({
                "seo_title_suggestion": "Buy Organic Red Carrot Seeds (230 Seeds) | GreenRoot Kitchen Garden",  # > 60 chars
                "seo_description_suggestion": "Buy Organic Red Carrot Seeds (230 Seeds) from GreenRoot for kitchen gardens, pots, and raised beds. Ideal for growing fresh carrots at home with reliable quality.",  # > 155 chars
                "primary_keyword": "buy organic red carrot seeds",
            })
        assert "rewrite naturally" in prompt.lower()
        return json.dumps({
            "seo_title_suggestion": "Buy Organic Red Carrot Seeds (230 Seeds) | GreenRoot",
            "seo_description_suggestion": "Buy Organic Red Carrot Seeds (230 Seeds) from GreenRoot for kitchen gardens, pots, and raised beds. Order quality seeds online today.",
            "primary_keyword": "buy organic red carrot seeds",
        })

    monkeypatch.setattr("app.services.keyword_research_service.research_product_keywords", fake_research)
    monkeypatch.setattr("app.agent_guides.seo.generator.generate_gemini_text", fake_gemini)

    res = await SeoGenerator.generate_proposal(rich_seeds, shop_domain="greenroot.myshopify.com")
    assert calls["n"] == 2
    assert res["is_updated"] is True
    assert 30 <= len(res["proposed_updates"]["seo"]["title"]) <= 60
    assert 120 <= len(res["proposed_updates"]["seo"]["description"]) <= 155
    assert "..." not in res["proposed_updates"]["seo"]["description"]
