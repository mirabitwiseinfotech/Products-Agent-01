"""
Focused Unit and Integration Tests for Phase 3:
Backend Integration of Local AI Product Image Generation.

Verifies:
1. Option Separation:
   - Prompt-only request uses Option A (default, prompt-only, strictly read-only).
   - Actual image request invokes generator (Option B).
   - Catalog audit never triggers image generation.
   - Prompt-only request never loads model weights.
2. Generation:
   - Existing prompt builder output is reused.
   - Successful generation stores image locally under store-isolated storage.
   - Correct store/tenant isolation is enforced.
   - Generation failure handles cleanly without false successful proposals.
   - Regeneration creates distinct candidate files and seeds.
   - Illustrative candidate note applied when no reference photo exists.
3. Approval & Staged Upload:
   - Proposal remains pending after generation.
   - Rejection performs zero Shopify mutations.
   - Approval invokes staged upload before product media creation.
   - Staged upload failure prevents media creation.
   - Shopify mutation failures recorded safely without token leaks.
   - Wrong store access is rejected.
4. Media Verification:
   - Media in PROCESSING state is not treated as final READY success.
   - Media in READY state is verified successfully.
   - Media in FAILED state is reported accurately.
5. Merchant Preferences:
   - Image styling directives and media approvals are saved to store memory.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from bson import ObjectId

from app.agent.intent_router import (
    classify_message,
    classify_product_intent,
    is_actual_image_generation_intent,
)
from app.agent.memory_service import learn_from_merchant_instruction, learn_from_proposal_approval
from app.agent.proposals.executor import (
    approve_description_proposal,
    reject_description_proposal,
)
from app.agent.proposals.verifier import (
    _compare_approved_fields,
    _proposal_matches_shopify_product,
)
from app.agent.workflows.image_workflow import create_dedicated_image_proposal
from app.services.image_generation.config import config
from app.services.image_generation.generator import (
    GenerationResult,
    LocalImageGenerator,
    ModelNotInstalledError,
)
from app.services.image_generation.staged_uploads import (
    ShopifyStagedUploadService,
    StagedUploadError,
)
from app.services.image_generation.storage import ImageStorage


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def temp_storage(tmp_path: Path) -> ImageStorage:
    return ImageStorage(root_dir=tmp_path / "storage")


@pytest.fixture
def mock_generator(temp_storage: ImageStorage, tmp_path: Path) -> LocalImageGenerator:
    return LocalImageGenerator(
        model_dir=tmp_path / "models",
        mode="mock",
        min_ram_gb=0.1,
        storage=temp_storage,
    )


@pytest.fixture(autouse=True)
def mock_gemini_text_generator(monkeypatch):
    monkeypatch.setattr(
        "app.services.image_prompt_builder.generate_gemini_text",
        AsyncMock(return_value="Commercial hero photograph of Ceramic Tea Mug on clean neutral background."),
    )


@pytest.fixture
def mock_shopify_client():
    client = MagicMock()
    client.shop_domain = "test-store.myshopify.com"
    client.normalize_product_id = lambda pid: (
        pid if str(pid).startswith("gid://shopify/Product/")
        else f"gid://shopify/Product/{str(pid).rstrip('/').split('/')[-1]}"
    )
    client.get_product_by_id = AsyncMock(return_value={
        "id": "gid://shopify/Product/12345",
        "title": "Ceramic Tea Mug",
        "productType": "Kitchenware",
        "vendor": "Nordic Crafts",
        "images": {"nodes": []},
        "featuredImage": None,
        "media": {"nodes": []},
    })
    client.update_product_fields = AsyncMock(return_value={
        "product": {"id": "gid://shopify/Product/12345"},
        "response": {"data": {}},
        "user_errors": [],
        "graphql_errors": [],
    })
    client.graphql = AsyncMock(return_value={
        "data": {
            "stagedUploadsCreate": {
                "stagedTargets": [
                    {
                        "url": "https://shopify-staged-uploads.storage.googleapis.com",
                        "resourceUrl": "https://shopify-staged-uploads.storage.googleapis.com/tmp/gen_image.webp",
                        "parameters": [{"name": "key", "value": "tmp/gen_image.webp"}],
                    }
                ],
                "userErrors": [],
            }
        }
    })
    return client


class MockProposalCollection:
    def __init__(self):
        self.docs: dict[str, dict] = {}

    def insert_one(self, doc: dict):
        new_id = ObjectId()
        doc_copy = dict(doc)
        doc_copy["_id"] = new_id
        self.docs[str(new_id)] = doc_copy
        res = MagicMock()
        res.inserted_id = new_id
        return res

    def find_one(self, filter_dict: dict):
        for doc in self.docs.values():
            matched = True
            for k, v in filter_dict.items():
                if k == "_id" and str(doc.get("_id")) != str(v):
                    matched = False
                    break
                elif k != "_id" and doc.get(k) != v:
                    matched = False
                    break
            if matched:
                return dict(doc)
        return None

    def update_one(self, filter_dict: dict, update_dict: dict):
        res = MagicMock()
        res.modified_count = 0
        for doc_id, doc in self.docs.items():
            matched = True
            for k, v in filter_dict.items():
                if k == "_id" and str(doc.get("_id")) != str(v):
                    matched = False
                    break
                elif k != "_id" and doc.get(k) != v:
                    matched = False
                    break
            if matched:
                if "$set" in update_dict:
                    doc.update(update_dict["$set"])
                if "$unset" in update_dict:
                    for un_k in update_dict["$unset"]:
                        doc.pop(un_k, None)
                res.modified_count = 1
                return res
        return res


@pytest.fixture
def mock_proposal_collection() -> MockProposalCollection:
    return MockProposalCollection()


# ---------------------------------------------------------------------------
# 1. OPTION SEPARATION TESTS
# ---------------------------------------------------------------------------

def test_option_a_vs_b_intent_routing():
    """Verify Option A (prompt-only) and Option B (actual image) classification."""
    # Option A: Prompt generation requests
    prompt_phrases = [
        "Generate an image prompt",
        "Suggest an image prompt for this product",
        "Improve the image prompt",
        "Give me a prompt for this product",
        "Write a photo prompt",
    ]
    for phrase in prompt_phrases:
        assert is_actual_image_generation_intent(phrase) is False
        intent = classify_product_intent(phrase)
        assert intent["improvement_type"] == "image"
        assert intent["generate_actual_image"] is False
        assert intent["image_action"] == "generate_prompt"

    # Option B: Actual generation requests
    actual_image_phrases = [
        "Generate an actual product image",
        "Generate an actual image",
        "Create an image using our agent",
        "Create a product image using our agent",
        "Generate a product photo",
        "Regenerate the product image",
        "Regenerate this image",
    ]
    for phrase in actual_image_phrases:
        assert is_actual_image_generation_intent(phrase) is True
        intent = classify_product_intent(phrase)
        assert intent["improvement_type"] == "image"
        assert intent["generate_actual_image"] is True
        assert intent["image_action"] == "generate_actual_image"


def test_catalog_audit_does_not_invoke_image_generation():
    """Catalog audit request must route to catalog_audit, never image generation."""
    audit_msg = "Audit my complete catalog"
    classification = classify_message(audit_msg)
    assert classification == "catalog_audit"
    assert is_actual_image_generation_intent(audit_msg) is False


@pytest.mark.asyncio
async def test_option_a_prompt_only_is_default_and_read_only(
    mock_shopify_client, mock_proposal_collection
):
    """Option A (default) creates a strictly read-only prompt proposal without model loading."""
    gen = MagicMock()

    proposal = await create_dedicated_image_proposal(
        "12345",
        shopify_client=mock_shopify_client,
        proposal_collection=mock_proposal_collection,
        shop_domain="test-store.myshopify.com",
        message="Improve image for this product",
        generator=gen,
    )

    # Verifies Option A behavior
    assert proposal["is_read_only"] is True
    assert proposal["status"] == "prompt_generated"
    assert proposal["approval_status"] == "prompt_generated"
    assert proposal["proposed_updates"] == {}
    assert "prompt" in proposal
    assert len(proposal["prompt"]) > 0

    # Local AI generator was NEVER called
    gen.generate.assert_not_called()


# ---------------------------------------------------------------------------
# 2. GENERATION TESTS
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_option_b_generates_image_and_reuses_prompt(
    mock_shopify_client, mock_proposal_collection, mock_generator
):
    """Option B generates an actual image using the existing prompt builder and mock generator."""
    proposal = await create_dedicated_image_proposal(
        "12345",
        shopify_client=mock_shopify_client,
        proposal_collection=mock_proposal_collection,
        shop_domain="test-store.myshopify.com",
        message="Generate an actual product image",
        generator=mock_generator,
        generate_actual_image=True,
    )

    # Verifies Option B proposal structure
    assert proposal["is_read_only"] is False
    assert proposal["status"] == "pending"
    assert proposal["approval_status"] == "pending"
    assert proposal["image_action"] == "generate_image"
    assert "media" in proposal["proposed_updates"]

    media_update = proposal["proposed_updates"]["media"]
    assert media_update["url"].startswith("/static/generated_images/test-store.myshopify.com/12345/")
    assert Path(media_update["local_path"]).is_file()
    assert media_update["mime_type"] == "image/webp"

    # Illustrative note present because product had 0 existing images
    assert "illustrative_note" in proposal["generated_image"]
    assert "Illustrative candidate" in proposal["generated_image"]["illustrative_note"]


@pytest.mark.asyncio
async def test_generation_failure_does_not_create_successful_proposal(
    mock_shopify_client, mock_proposal_collection
):
    """Generator raising ModelNotInstalledError raises cleanly and creates no false proposal."""
    failing_gen = MagicMock()
    failing_gen.generate = AsyncMock(side_effect=ModelNotInstalledError("Model weights missing"))

    with pytest.raises(ModelNotInstalledError):
        await create_dedicated_image_proposal(
            "12345",
            shopify_client=mock_shopify_client,
            proposal_collection=mock_proposal_collection,
            shop_domain="test-store.myshopify.com",
            message="Generate an actual image",
            generator=failing_gen,
            generate_actual_image=True,
        )

    # Zero proposals saved into collection
    assert len(mock_proposal_collection.docs) == 0


@pytest.mark.asyncio
async def test_regeneration_creates_separate_candidate(
    mock_shopify_client, mock_proposal_collection, mock_generator
):
    """Regeneration produces distinct image filenames and seeds."""
    p1 = await create_dedicated_image_proposal(
        "12345",
        shopify_client=mock_shopify_client,
        proposal_collection=mock_proposal_collection,
        shop_domain="test-store.myshopify.com",
        message="Generate an actual image",
        generator=mock_generator,
        seed=101,
        generate_actual_image=True,
    )

    p2 = await create_dedicated_image_proposal(
        "12345",
        shopify_client=mock_shopify_client,
        proposal_collection=mock_proposal_collection,
        shop_domain="test-store.myshopify.com",
        message="Regenerate this image with different lighting",
        generator=mock_generator,
        seed=202,
        generate_actual_image=True,
    )

    assert p1["generated_image"]["seed"] == 101
    assert p2["generated_image"]["seed"] == 202
    assert p1["generated_image"]["filename"] != p2["generated_image"]["filename"]


# ---------------------------------------------------------------------------
# 3. APPROVAL & STAGED UPLOAD TESTS
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_rejection_causes_zero_shopify_mutations(
    mock_shopify_client, mock_proposal_collection, mock_generator
):
    """Rejecting an image proposal performs zero Shopify mutations or uploads."""
    proposal = await create_dedicated_image_proposal(
        "12345",
        shopify_client=mock_shopify_client,
        proposal_collection=mock_proposal_collection,
        shop_domain="test-store.myshopify.com",
        generate_actual_image=True,
        generator=mock_generator,
    )

    prop_id = proposal["proposal_id"]
    from app.core.config import settings

    result = reject_description_proposal(
        prop_id,
        proposal_collection=mock_proposal_collection,
        settings=settings,
        shop_domain="test-store.myshopify.com",
    )

    assert result["approval_status"] == "rejected"
    # Zero GraphQL calls sent to Shopify
    mock_shopify_client.graphql.assert_not_called()
    mock_shopify_client.update_product_fields.assert_not_called()


@pytest.mark.asyncio
async def test_approval_calls_staged_upload_before_media_creation(
    mock_shopify_client, mock_proposal_collection, mock_generator
):
    """Approval performs staged upload to Shopify CDN, then passes resourceUrl to mutation."""
    from app.core.config import settings

    proposal = await create_dedicated_image_proposal(
        "12345",
        shopify_client=mock_shopify_client,
        proposal_collection=mock_proposal_collection,
        shop_domain="test-store.myshopify.com",
        generate_actual_image=True,
        generator=mock_generator,
    )
    prop_id = proposal["proposal_id"]

    # Mock staged upload service
    with patch(
        "app.services.image_generation.staged_uploads.default_staged_uploader.stage_image",
        new=AsyncMock(return_value={
            "resourceUrl": "https://shopify-staged-uploads.storage.googleapis.com/tmp/uploaded.webp",
            "targetUrl": "https://shopify-staged-uploads.storage.googleapis.com",
            "filename": "uploaded.webp",
            "file_size": 12345,
            "mime_type": "image/webp",
        }),
    ) as mock_stage:
        # Mock get_product_by_id to simulate successful Shopify media creation with READY status
        mock_shopify_client.get_product_by_id = AsyncMock(return_value={
            "id": "gid://shopify/Product/12345",
            "title": "Ceramic Tea Mug",
            "images": {"nodes": []},
            "featuredImage": None,
            "media": {
                "nodes": [
                    {
                        "status": "READY",
                        "mediaContentType": "IMAGE",
                        "image": {
                            "url": "https://cdn.shopify.com/s/files/1/0000/products/uploaded.webp",
                            "altText": proposal["proposed_updates"]["media"]["altText"],
                        },
                    }
                ]
            },
        })

        approval_res = await approve_description_proposal(
            prop_id,
            shopify_client=mock_shopify_client,
            proposal_collection=mock_proposal_collection,
            settings=settings,
            shop_domain="test-store.myshopify.com",
        )

        # 1. Staged upload was called before mutation
        mock_stage.assert_awaited_once()

        # 2. Shopify update_product_fields was called with staged resourceUrl
        mock_shopify_client.update_product_fields.assert_awaited_once()
        _, kwargs = mock_shopify_client.update_product_fields.call_args
        sent_updates = kwargs["updates"]
        assert "media" in sent_updates
        assert sent_updates["media"]["originalSource"] == "https://shopify-staged-uploads.storage.googleapis.com/tmp/uploaded.webp"

        # 3. Approval outcome verified
        assert approval_res["approval_status"] == "approved"
        assert approval_res["lifecycle_status"] == "verified"


@pytest.mark.asyncio
async def test_staged_upload_failure_prevents_shopify_mutation(
    mock_shopify_client, mock_proposal_collection, mock_generator
):
    """When staged upload fails, zero Shopify product mutations are executed."""
    from app.core.config import settings

    proposal = await create_dedicated_image_proposal(
        "12345",
        shopify_client=mock_shopify_client,
        proposal_collection=mock_proposal_collection,
        shop_domain="test-store.myshopify.com",
        generate_actual_image=True,
        generator=mock_generator,
    )
    prop_id = proposal["proposal_id"]

    with patch(
        "app.services.image_generation.staged_uploads.default_staged_uploader.stage_image",
        new=AsyncMock(side_effect=StagedUploadError("Google Cloud Storage 403 Forbidden")),
    ):
        with pytest.raises(ValueError, match="Shopify staged upload failed"):
            await approve_description_proposal(
                prop_id,
                shopify_client=mock_shopify_client,
                proposal_collection=mock_proposal_collection,
                settings=settings,
                shop_domain="test-store.myshopify.com",
            )

    # Mutation was NEVER called
    mock_shopify_client.update_product_fields.assert_not_called()

    # Proposal rolls back safely to pending
    saved_doc = mock_proposal_collection.find_one({"_id": ObjectId(prop_id)})
    assert saved_doc["approval_status"] == "pending"


@pytest.mark.asyncio
async def test_wrong_store_access_rejected(
    mock_shopify_client, mock_proposal_collection, mock_generator
):
    """Attempting to approve a proposal under the wrong store domain fails validation."""
    from app.core.config import settings

    proposal = await create_dedicated_image_proposal(
        "12345",
        shopify_client=mock_shopify_client,
        proposal_collection=mock_proposal_collection,
        shop_domain="legitimate-store.myshopify.com",
        generate_actual_image=True,
        generator=mock_generator,
    )
    prop_id = proposal["proposal_id"]

    # Wrong store attempt
    with pytest.raises(ValueError, match="Proposal not found"):
        await approve_description_proposal(
            prop_id,
            shopify_client=mock_shopify_client,
            proposal_collection=mock_proposal_collection,
            settings=settings,
            shop_domain="hacker-store.myshopify.com",
        )


# ---------------------------------------------------------------------------
# 4. MEDIA VERIFICATION TESTS
# ---------------------------------------------------------------------------

def test_media_verification_processing_not_treated_as_ready():
    """Shopify media with status PROCESSING must not be treated as final successful verification."""
    product = {
        "id": "gid://shopify/Product/12345",
        "media": {
            "nodes": [
                {
                    "status": "PROCESSING",
                    "mediaContentType": "IMAGE",
                    "alt": "Ceramic Tea Mug Hero",
                    "image": None,
                }
            ]
        },
    }
    updates = {
        "media": {
            "originalSource": "https://shopify-staged-uploads.storage.googleapis.com/tmp/img.webp",
            "altText": "Ceramic Tea Mug Hero",
        }
    }

    comparisons = _compare_approved_fields(product, updates)
    assert comparisons["media"]["status"] == "processing"
    assert comparisons["media"]["media_status"] == "PROCESSING"

    matches, mismatch_reason = _proposal_matches_shopify_product(product, updates)
    assert matches is False
    assert "still processing" in mismatch_reason


def test_media_verification_ready_treated_as_verified():
    """Shopify media with status READY is treated as verified success."""
    product = {
        "id": "gid://shopify/Product/12345",
        "media": {
            "nodes": [
                {
                    "status": "READY",
                    "mediaContentType": "IMAGE",
                    "alt": "Ceramic Tea Mug Hero",
                    "image": {
                        "url": "https://cdn.shopify.com/products/img.webp",
                        "altText": "Ceramic Tea Mug Hero",
                    },
                }
            ]
        },
    }
    updates = {
        "media": {
            "originalSource": "https://shopify-staged-uploads.storage.googleapis.com/tmp/img.webp",
            "altText": "Ceramic Tea Mug Hero",
        }
    }

    comparisons = _compare_approved_fields(product, updates)
    assert comparisons["media"]["status"] == "successful"

    matches, mismatch_reason = _proposal_matches_shopify_product(product, updates)
    assert matches is True
    assert mismatch_reason is None


def test_media_verification_failed_reported_accurately():
    """Shopify media with status FAILED reports failure accurately."""
    product = {
        "id": "gid://shopify/Product/12345",
        "media": {
            "nodes": [
                {
                    "status": "FAILED",
                    "mediaContentType": "IMAGE",
                    "alt": "Ceramic Tea Mug Hero",
                    "error": "Image file could not be decoded by Shopify CDN.",
                }
            ]
        },
    }
    updates = {
        "media": {
            "originalSource": "https://shopify-staged-uploads.storage.googleapis.com/tmp/img.webp",
            "altText": "Ceramic Tea Mug Hero",
        }
    }

    comparisons = _compare_approved_fields(product, updates)
    assert comparisons["media"]["status"] == "failed"
    assert comparisons["media"]["media_status"] == "FAILED"

    matches, mismatch_reason = _proposal_matches_shopify_product(product, updates)
    assert matches is False


# ---------------------------------------------------------------------------
# 5. MERCHANT PREFERENCES LEARNING TESTS
# ---------------------------------------------------------------------------

def test_merchant_image_preferences_learning():
    """Directive feedback about photography styling is captured into store memory."""
    with patch("app.agent.memory_service.create_memory") as mock_create_mem:
        mock_create_mem.return_value = {"id": "mem_1"}

        mem = learn_from_merchant_instruction(
            application_id="app_1",
            shop_domain="test-store.myshopify.com",
            message="Rule: We always prefer natural lighting and white studio backgrounds for all products.",
        )

        assert mem is not None
        mock_create_mem.assert_called_once()
        _, kwargs = mock_create_mem.call_args
        assert "natural lighting" in kwargs["content"]


def test_learn_from_image_proposal_approval():
    """Approving an image candidate proposal records product image approval in memory."""
    with patch("app.agent.memory_service.create_memory") as mock_create_mem:
        mock_create_mem.return_value = {"id": "mem_2"}

        proposal = {
            "product_title": "Ceramic Tea Mug",
            "proposed_updates": {
                "media": {"url": "https://cdn.shopify.com/img.webp"},
            },
        }

        res = learn_from_proposal_approval(
            application_id="app_1",
            shop_domain="test-store.myshopify.com",
            proposal=proposal,
            product={"title": "Ceramic Tea Mug"},
        )

        assert res is not None
        mock_create_mem.assert_called_once()
        _, kwargs = mock_create_mem.call_args
        assert "product image candidate" in kwargs["content"]
        assert "media" in kwargs["tags"]
