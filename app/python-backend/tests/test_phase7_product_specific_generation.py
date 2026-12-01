"""
Focused test suite for product-specific real AI image generation and category differentiation.

Validates:
1. Product-specific prompt generation:
   - Black Rose plant -> dark burgundy Aeonium succulent rosette, green center.
   - Pinkflower plant -> vibrant pink floral blossoms, natural petals, green branches.
   - Ceramic planter -> empty ceramic planter, craftsmanship, no invented flowers or plants.
2. Mock generator category differentiation:
   - Different visual outputs, distinct pixels, distinct SHA-256 for each category.
   - Mock indicator badge "[MOCK PREVIEW - DEMO ONLY]" is present.
3. Real AI generation mode configuration & execution integrity:
   - Default generation mode detection based on model existence.
   - No silent fallback to mock on real model errors.
4. Security & lifecycle guard:
   - Mock images are strictly blocked from Shopify staged upload and mutation.
5. Storage uniqueness:
   - Distinct filenames and paths for every generated image proposal.
"""

import hashlib
import os
import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from PIL import Image

from app.services.image_prompt_builder import (
    build_ecommerce_image_prompt,
    generate_ai_image_prompt,
)
from app.services.image_generation.config import (
    _get_default_generation_mode,
    ImageGenerationConfig,
)
from app.services.image_generation.generator import (
    LocalImageGenerator,
    ImageGenerationEngineError,
    GenerationResult,
)


class TestProductSpecificPromptConstruction:
    """Validates that distinct products receive tailored, non-identical prompt briefs."""

    def test_black_rose_succulent_prompt(self):
        product = {
            "id": "gid://shopify/Product/15488486178921",
            "title": "Black Rose plant",
            "body_html": "<p>Stunning dark rosette succulent plant.</p>",
            "product_type": "Plants",
            "tags": ["succulent", "aeonium", "indoor"],
        }
        res = build_ecommerce_image_prompt(product)
        prompt = res["prompt"].lower()
        neg = res["negative_prompt"].lower()

        assert "aeonium" in prompt or "succulent" in prompt or "black rose" in prompt
        assert "rosette" in prompt or "burgundy" in prompt
        assert "pink" not in prompt

    def test_pinkflower_plant_prompt(self):
        product = {
            "id": "gid://shopify/Product/15488486178922",
            "title": "Pinkflower plant",
            "body_html": "<p>Beautiful flowering houseplant with bright pink blooms.</p>",
            "product_type": "Flowering Plants",
            "tags": ["flowering", "pink", "indoor"],
        }
        res = build_ecommerce_image_prompt(product)
        prompt = res["prompt"].lower()

        assert "pink" in prompt
        assert "flower" in prompt or "blossom" in prompt or "bloom" in prompt
        assert "aeonium" not in prompt
        assert "black rose" not in prompt

    def test_ceramic_planter_prompt_has_no_invented_plants(self):
        product = {
            "id": "gid://shopify/Product/15488486178923",
            "title": "Ceramic planter",
            "body_html": "<p>Handcrafted minimalist ceramic planter pot.</p>",
            "product_type": "Home & Garden",
            "tags": ["planter", "pot", "ceramic"],
        }
        res = build_ecommerce_image_prompt(product)
        prompt = res["prompt"].lower()
        neg = res["negative_prompt"].lower()

        assert "ceramic planter" in prompt or "ceramic pot" in prompt
        assert "empty ceramic" in prompt or "clean lines" in prompt or "craftsmanship" in prompt
        assert "live plants" in neg or "flowers" in neg or "soil" in neg


class TestMockGeneratorDifferentiation:
    """Validates that mock mode produces visually differentiated images and badges."""

    def test_mock_images_are_product_specific_and_distinct(self):
        gen = LocalImageGenerator(mode="mock")

        img_black_rose = gen.generate_mock_image(
            prompt="Commercial studio photograph of Black Rose plant, dark burgundy succulent rosette",
            width=512,
            height=512,
        )
        img_pinkflower = gen.generate_mock_image(
            prompt="Commercial studio photograph of Pinkflower plant, vibrant pink blossoms and green foliage",
            width=512,
            height=512,
        )
        img_planter = gen.generate_mock_image(
            prompt="Commercial studio photograph of Ceramic planter, minimalist empty terracotta ceramic pot",
            width=512,
            height=512,
        )

        assert img_black_rose.size == (512, 512)
        assert img_pinkflower.size == (512, 512)
        assert img_planter.size == (512, 512)

        # Compare pixel bytes
        bytes_br = img_black_rose.tobytes()
        bytes_pf = img_pinkflower.tobytes()
        bytes_pl = img_planter.tobytes()

        hash_br = hashlib.sha256(bytes_br).hexdigest()
        hash_pf = hashlib.sha256(bytes_pf).hexdigest()
        hash_pl = hashlib.sha256(bytes_pl).hexdigest()

        # All 3 categories must have completely distinct pixel representations
        assert hash_br != hash_pf
        assert hash_pf != hash_pl
        assert hash_br != hash_pl

    def test_mock_preview_has_mock_indicator_badge(self):
        gen = LocalImageGenerator(mode="mock")
        img = gen.generate_mock_image("Test product prompt", width=512, height=512)

        # Check badge region (top right: x around 350-500, y around 12-40)
        # The badge is a dark rounded rectangle with white text
        badge_pixel = img.getpixel((img.width - 50, 20))
        # Top-right background without badge would be near white (245, 245, 247)
        # Badge fill is dark (25, 30, 40)
        assert badge_pixel[0] < 100
        assert badge_pixel[1] < 100
        assert badge_pixel[2] < 100


class TestRealModeConfigurationAndSafety:
    """Validates real AI mode configuration and error-handling without silent degradation."""

    def test_default_generation_mode_detects_installed_model(self):
        # When models/sd15-lcm/model_index.json exists, defaults to local
        mode = _get_default_generation_mode()
        if os.path.exists("models/sd15-lcm/model_index.json"):
            assert mode == "local"
        else:
            assert mode == "mock"

    @pytest.mark.asyncio
    async def test_real_mode_raises_error_on_model_failure_never_silently_mocks(self):
        gen = LocalImageGenerator(mode="local")
        # Simulate loaded pipeline that raises an error during inference
        gen._pipeline = MagicMock(side_effect=RuntimeError("Diffusion OOM or device error"))

        with pytest.raises(ImageGenerationEngineError) as exc_info:
            await gen.generate(
                prompt="Commercial studio photograph of Black Rose plant",
                store_domain="test.myshopify.com",
                product_id="15488486178921",
            )
        assert "Real AI diffusion inference failed" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_storage_generates_unique_paths_per_proposal(self):
        gen = LocalImageGenerator(mode="mock")
        res1 = await gen.generate(
            prompt="Black Rose plant",
            store_domain="test.myshopify.com",
            product_id="15488486178921",
        )
        res2 = await gen.generate(
            prompt="Pinkflower plant",
            store_domain="test.myshopify.com",
            product_id="15488486178922",
        )

        assert res1.filename != res2.filename
        assert res1.image_path != res2.image_path
        assert res1.static_url != res2.static_url
        assert "15488486178921" in res1.static_url
        assert "15488486178922" in res2.static_url


class TestProposalExecutorUploadGuard:
    """Validates that mock images can NEVER be uploaded to Shopify."""

    @pytest.mark.asyncio
    async def test_approve_rejects_mock_generated_image(self):
        from app.agent.proposals.executor import approve_description_proposal

        prop_hex_id = "507f1f77bcf86cd799439011"
        gid = "gid://shopify/Product/15488486178921"
        mock_proposal = {
            "_id": prop_hex_id,
            "proposal_id": prop_hex_id,
            "product_id": gid,
            "store": "test-store.myshopify.com",
            "approval_status": "pending",
            "lifecycle_status": "pending",
            "improvement_type": "image",
            "current_values": {"title": "Test Product"},
            "proposed_updates": {
                "media": {
                    "url": "/static/generated_images/test-store.myshopify.com/15488486178921/mock.webp",
                    "filename": "mock.webp",
                }
            },
            "generated_image": {
                "mock_mode": True,
                "engine": "mock-engine",
                "static_url": "/static/generated_images/test-store.myshopify.com/15488486178921/mock.webp",
            },
        }

        mock_collection = MagicMock()
        mock_collection.find_one.return_value = mock_proposal
        mock_collection.update_one.return_value = MagicMock(modified_count=1)

        mock_shopify_client = MagicMock()
        mock_shopify_client.normalize_product_id = lambda pid: pid
        mock_shopify_client.get_product_by_id = AsyncMock(return_value={
            "id": gid,
            "title": "Test Product",
        })

        with patch("app.agent.proposals.executor._resolve_proposal_store", return_value="test-store.myshopify.com"):
            with pytest.raises(ValueError) as exc_info:
                await approve_description_proposal(
                    proposal_id=prop_hex_id,
                    proposal_collection=mock_collection,
                    shopify_client=mock_shopify_client,
                    settings=MagicMock(),
                    shop_domain="test-store.myshopify.com",
                )

        assert "Mock-generated preview images cannot be uploaded to Shopify" in str(exc_info.value)
        # Ensure zero network mutation calls were made to Shopify
        mock_shopify_client.execute_graphql.assert_not_called()
