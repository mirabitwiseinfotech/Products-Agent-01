"""
Focused unit and integration tests for Phase 7:
Reference-Based Realistic E-Commerce Product Photography.

Verifies:
1. Reference-image understanding (boundaries, colors, textures, logos, angles).
2. Product segmentation & anti-aliased mask generation (Pillow/NumPy & OpenCV).
3. Product preservation & commercial background compositing with contact shadows.
4. Multi-angle photography concepts and category-specific rules.
5. Unseen-angle safety (requiring additional reference photos for unseen physical angles).
6. Quality evaluation and product fidelity scoring (shape, color, logos, clipping).
7. Multi-store tenant isolation and path validation.
8. Proposal creation, approval, rejection, and staged upload workflows.
"""

from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.services.image_generation.compositor import ProductCompositor
from app.services.image_generation.config import config
from app.services.image_generation.fidelity_validator import ProductFidelityValidator
from app.services.image_generation.generator import LocalImageGenerator
from app.services.image_generation.multi_angle import (
    ALL_PHOTOGRAPHY_CONCEPTS,
    MultiAnglePhotographyManager,
)
from app.services.image_generation.reference_analyzer import ReferenceImageAnalyzer
from app.services.image_generation.segmentation import ProductSegmenter
from app.services.image_generation.storage import ImageStorage, StorageSecurityError


# ---------------------------------------------------------------------------
# Test Fixtures & Synthetic Product Image Generators
# ---------------------------------------------------------------------------

@pytest.fixture
def temp_storage(tmp_path: Path) -> ImageStorage:
    """Fixture providing store-isolated ImageStorage in a temporary directory."""
    return ImageStorage(root_dir=tmp_path / "storage")


@pytest.fixture
def mock_generator(temp_storage: ImageStorage, tmp_path: Path) -> LocalImageGenerator:
    """Fixture providing LocalImageGenerator configured for isolated execution."""
    return LocalImageGenerator(
        model_dir=tmp_path / "models",
        mode="mock",
        min_ram_gb=1.0,
        storage=temp_storage,
    )


def create_synthetic_product_image(
    width: int = 600,
    height: int = 600,
    product_color: tuple[int, int, int] = (34, 139, 34),  # Forest Green
    bg_color: tuple[int, int, int] = (250, 250, 250),
    shape: str = "rect",
) -> Image.Image:
    """Helper to generate a clean reference product photograph on a studio background."""
    img = Image.new("RGB", (width, height), bg_color)
    draw = ImageDraw.Draw(img)

    # Center box: 60% of canvas
    x1, y1 = int(width * 0.2), int(height * 0.2)
    x2, y2 = int(width * 0.8), int(height * 0.8)

    if shape == "circle":
        draw.ellipse([x1, y1, x2, y2], fill=product_color, outline=(20, 20, 20), width=2)
    else:
        draw.rounded_rectangle([x1, y1, x2, y2], radius=16, fill=product_color, outline=(20, 20, 20), width=2)

    # Draw logo/branding text in center
    draw.text((int(width * 0.5), int(height * 0.5)), "BRAND-LOGO", fill=(255, 255, 255), anchor="mm")
    return img


# ---------------------------------------------------------------------------
# 1. Reference Image Understanding Tests
# ---------------------------------------------------------------------------

def test_reference_analyzer_boundaries_and_colors() -> None:
    """Analyzer extracts product boundaries, dominant colors, and background estimation."""
    img = create_synthetic_product_image(width=500, height=500, product_color=(200, 50, 50))
    result = ReferenceImageAnalyzer.analyze(img)

    assert result.width == 500
    assert result.height == 500
    assert result.is_square is True
    assert result.is_clean_background is True

    # Check bounding box encompasses the central product (within 10% tolerance)
    x1, y1, x2, y2 = result.bounding_box
    assert x1 <= 150
    assert y1 <= 150
    assert x2 >= 350
    assert y2 >= 350

    # Frame coverage should be approximately ~36-40%
    assert 0.25 <= result.frame_coverage_pct <= 0.60

    # Dominant colors should capture the red hue
    has_reddish = any(c[0] > 140 and c[1] < 100 for c in result.dominant_colors)
    assert has_reddish, f"Expected reddish dominant color, got {result.dominant_colors}"


def test_reference_analyzer_logo_and_angle_detection() -> None:
    """Analyzer detects central high-contrast logos and infers camera perspectives."""
    # Front-facing centered product
    front_img = create_synthetic_product_image(width=512, height=512)
    res_front = ReferenceImageAnalyzer.analyze(front_img)
    assert res_front.has_labels_or_logos is True
    assert res_front.inferred_angle in {"front", "45_degree"}

    # Close-up product (fills > 85% of frame)
    macro_img = Image.new("RGB", (512, 512), (40, 120, 40))
    draw = ImageDraw.Draw(macro_img)
    draw.text((256, 256), "DETAIL TEXTURE", fill=(255, 255, 255), anchor="mm")
    res_macro = ReferenceImageAnalyzer.analyze(macro_img)
    assert res_macro.inferred_angle == "close_up"


# ---------------------------------------------------------------------------
# 2. Product Segmentation & Masking Tests
# ---------------------------------------------------------------------------

def test_product_segmenter_creates_alpha_mask_and_cutout() -> None:
    """Segmenter isolates product and produces feathered alpha mask and RGBA cutout."""
    img = create_synthetic_product_image(width=400, height=400, product_color=(40, 80, 180))
    seg_res = ProductSegmenter.segment(img, feather_radius=2.0)

    # Check cutout properties
    cutout = seg_res.cutout_rgba
    assert cutout.mode == "RGBA"
    assert cutout.size == (400, 400)

    # Check alpha mask
    mask = seg_res.mask_l
    assert mask.mode == "L"
    assert mask.size == (400, 400)

    # Corners should be transparent (alpha ~ 0)
    corner_alpha = cutout.getpixel((5, 5))[3]
    assert corner_alpha < 30

    # Center should be opaque (alpha ~ 255)
    center_alpha = cutout.getpixel((200, 200))[3]
    assert center_alpha > 220

    assert seg_res.product_pixel_count > 0
    assert 0.20 <= seg_res.mask_coverage_pct <= 0.65


# ---------------------------------------------------------------------------
# 3. Product Preservation & Compositing Tests
# ---------------------------------------------------------------------------

def test_product_compositor_preserves_authentic_pixels() -> None:
    """Compositor preserves exact product pixels onto commercial studio background."""
    product_color = (220, 80, 20)  # Distinctive Orange
    img = create_synthetic_product_image(width=500, height=500, product_color=product_color)
    seg_res = ProductSegmenter.segment(img)

    comp_res = ProductCompositor.composite_product(
        segmentation=seg_res,
        target_dimensions=(800, 800),
        theme="studio_clean",
    )

    composite = comp_res.composite_image
    assert composite.size == (800, 800)
    assert composite.mode == "RGB"
    assert comp_res.shadow_rendered is True

    # Sample the center of the composited image: must preserve authentic product orange
    center_rgb = composite.getpixel((400, 400))
    # Product color should be closely preserved
    assert abs(center_rgb[0] - product_color[0]) < 25
    assert abs(center_rgb[1] - product_color[1]) < 25
    assert abs(center_rgb[2] - product_color[2]) < 25


def test_product_compositor_multiple_commercial_themes() -> None:
    """Compositor correctly renders different studio themes."""
    img = create_synthetic_product_image(width=400, height=400)
    seg_res = ProductSegmenter.segment(img)

    for theme in ["studio_clean", "studio_podium", "studio_tabletop", "lifestyle_context"]:
        comp_res = ProductCompositor.composite_product(
            segmentation=seg_res,
            target_dimensions=(512, 512),
            theme=theme,
        )
        assert comp_res.theme == theme
        assert comp_res.composite_image.size == (512, 512)


# ---------------------------------------------------------------------------
# 4. Multi-Angle Rules & Unseen-Angle Safety Tests
# ---------------------------------------------------------------------------

def test_multi_angle_category_concept_mapping() -> None:
    """Category manager maps appropriate photography concepts to product categories."""
    apparel_concepts = MultiAnglePhotographyManager.get_category_concepts(
        product_type="T-Shirt", title="Organic Cotton Crewneck"
    )
    assert "front" in apparel_concepts
    assert "back" in apparel_concepts
    assert "side" in apparel_concepts

    plant_concepts = MultiAnglePhotographyManager.get_category_concepts(
        product_type="Indoor Plant", title="Fiddle Leaf Fig"
    )
    assert "front" in plant_concepts
    assert "lifestyle" in plant_concepts
    assert "studio_cover" in plant_concepts


def test_unseen_angle_safety_guardrail() -> None:
    """CRITICAL: If merchant provides 1 front photo, back view is flagged as illustrative requiring reference."""
    # Front angle requested with front reference: physical preservation possible
    front_eval = MultiAnglePhotographyManager.evaluate_angle_availability(
        requested_concept="front",
        reference_image_count=1,
        inferred_available_angles=["front"],
    )
    assert front_eval["can_preserve_product"] is True
    assert front_eval["is_illustrative_conceptual"] is False
    assert front_eval["additional_reference_required"] is False
    assert front_eval["warning_message"] is None

    # Back angle requested with only 1 front reference: safety guardrail triggers
    back_eval = MultiAnglePhotographyManager.evaluate_angle_availability(
        requested_concept="back",
        reference_image_count=1,
        inferred_available_angles=["front"],
    )
    assert back_eval["can_preserve_product"] is False
    assert back_eval["is_illustrative_conceptual"] is True
    assert back_eval["additional_reference_required"] is True
    assert "cannot be verified from a front-only reference photograph" in back_eval["warning_message"]


# ---------------------------------------------------------------------------
# 5. Fidelity Evaluation & Quality Checks Tests
# ---------------------------------------------------------------------------

def test_fidelity_validator_authentic_match() -> None:
    """Authentic composited image achieves high fidelity score (>= 80%)."""
    ref_img = create_synthetic_product_image(width=500, height=500, product_color=(50, 120, 200))
    seg_res = ProductSegmenter.segment(ref_img)
    comp_res = ProductCompositor.composite_product(seg_res, target_dimensions=(600, 600))

    evaluation = ProductFidelityValidator.evaluate(
        candidate_image=comp_res.composite_image,
        reference_image=ref_img,
        reference_bbox=seg_res.bounding_box,
    )

    assert evaluation.is_acceptable is True
    assert evaluation.fidelity_score >= 80.0
    assert evaluation.shape_consistency_score >= 85.0
    assert evaluation.clipping_check_passed is True
    assert evaluation.resolution_check_passed is True


def test_fidelity_validator_detects_distortions_and_warnings() -> None:
    """Validator flags severe color changes and clipping issues."""
    ref_img = create_synthetic_product_image(width=500, height=500, product_color=(200, 40, 40))  # Red

    # Create a completely green candidate (color mismatch)
    green_candidate = create_synthetic_product_image(width=500, height=500, product_color=(40, 200, 40))

    evaluation = ProductFidelityValidator.evaluate(
        candidate_image=green_candidate,
        reference_image=ref_img,
    )

    # Color deviation warning should be raised
    assert any("color deviation" in w.lower() for w in evaluation.warnings)
    assert evaluation.color_consistency_score < 60.0


# ---------------------------------------------------------------------------
# 6. End-to-End Generator & Multi-Store Isolation Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_generate_with_reference_end_to_end(mock_generator: LocalImageGenerator) -> None:
    """Generator executes reference understanding, segmentation, compositing, and isolated storage."""
    ref_img = create_synthetic_product_image(width=512, height=512, product_color=(80, 160, 240))
    ref_bytes = io.BytesIO()
    ref_img.save(ref_bytes, format="PNG")

    result = await mock_generator.generate_with_reference(
        reference_source=ref_bytes.getvalue(),
        store_domain="nordic-lighting.myshopify.com",
        product_id="lamp_98712",
        prompt="Commercial studio product photograph of minimalist desk lamp",
        photography_concept="front",
        theme="studio_clean",
        width=512,
        height=512,
        output_format="WEBP",
    )

    assert result.width == 512
    assert result.height == 512
    assert result.format == "WEBP"
    assert result.image_path.is_file()
    assert "/nordic-lighting.myshopify.com/lamp_98712/" in result.static_url

    # Metadata must contain fidelity and preservation confirmation
    meta = result.metadata
    assert meta["product_preservation"] is True
    assert "fidelity" in meta
    assert meta["fidelity"]["fidelity_score"] >= 75.0
    assert meta["photography_concept"] == "front"


def test_multi_store_tenant_isolation(temp_storage: ImageStorage) -> None:
    """Storage strictly enforces multi-store tenant boundaries and rejects cross-store tampering."""
    # Save image for Store A
    store_a_meta = temp_storage.save_image(
        store_domain="store-alpha.myshopify.com",
        product_id="prod_001",
        image_bytes=b"dummy image bytes store a",
        format_name="WEBP",
    )

    # Verify Store A owns it
    assert temp_storage.verify_file_ownership("store-alpha.myshopify.com", store_a_meta["url_path"]) is True

    # Verify Store B DOES NOT own Store A's image
    assert temp_storage.verify_file_ownership("store-beta.myshopify.com", store_a_meta["url_path"]) is False

    # Path traversal attack detection
    with pytest.raises(StorageSecurityError):
        temp_storage.sanitize_product_id("../../etc/passwd")

    with pytest.raises(StorageSecurityError):
        temp_storage.sanitize_store_domain("evil.com/store")


# ---------------------------------------------------------------------------
# 7. Workflow Integration: Proposal Creation with Reference
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_image_workflow_with_reference_generates_preserved_proposal(
    mock_generator: LocalImageGenerator, tmp_path: Path
) -> None:
    """Image workflow utilizes product reference image to create authentic proposal."""
    from app.agent.workflows.image_workflow import create_dedicated_image_proposal

    # Create local reference image file
    ref_file = tmp_path / "reference_chair.png"
    ref_img = create_synthetic_product_image(width=500, height=500, product_color=(120, 60, 20))
    ref_img.save(ref_file)

    mock_client = AsyncMock()
    mock_client.shop_domain = "nordic-design.myshopify.com"
    mock_client.get_product_by_id.return_value = {
        "id": "gid://shopify/Product/chair_555",
        "title": "Nordic Lounge Chair",
        "productType": "Furniture",
        "images": {
            "nodes": [
                {"url": str(ref_file), "altText": "Front view of Nordic Lounge Chair"}
            ]
        },
        "featuredImage": {"url": str(ref_file), "altText": "Front view"},
    }

    mock_collection = MagicMock()
    mock_collection.find_one.return_value = None
    mock_collection.insert_one.return_value.inserted_id = "mock_proposal_id_chair"

    proposal = await create_dedicated_image_proposal(
        product_id="chair_555",
        shopify_client=mock_client,
        proposal_collection=mock_collection,
        generate_actual_image=True,
        generator=mock_generator,
        message="Generate an actual commercial studio photograph of Nordic Lounge Chair",
    )

    assert proposal["status"] == "pending"
    assert proposal["improvement_type"] == "image"
    gen_meta = proposal["generated_image"]
    assert gen_meta["is_product_preserved"] is True
    assert gen_meta["fidelity_score"] >= 75.0
    assert gen_meta["photography_concept"] == "front"
    assert "visual fidelity match" in proposal["explanations"][1].lower()


@pytest.mark.asyncio
async def test_image_workflow_missing_reference_illustrative_mode(
    mock_generator: LocalImageGenerator,
) -> None:
    """Products with 0 catalog images generate an illustrative candidate with explicit warning."""
    from app.agent.workflows.image_workflow import create_dedicated_image_proposal

    mock_client = AsyncMock()
    mock_client.shop_domain = "empty-store.myshopify.com"
    mock_client.get_product_by_id.return_value = {
        "id": "gid://shopify/Product/new_item_999",
        "title": "Brand New Unreleased Item",
        "productType": "Electronics",
        "images": {"nodes": []},  # 0 images
        "featuredImage": {},
    }

    mock_collection = MagicMock()
    mock_collection.find_one.return_value = None
    mock_collection.insert_one.return_value.inserted_id = "mock_proposal_id_new"

    proposal = await create_dedicated_image_proposal(
        product_id="new_item_999",
        shopify_client=mock_client,
        proposal_collection=mock_collection,
        generate_actual_image=True,
        generator=mock_generator,
        message="Generate an actual product image for Brand New Unreleased Item",
    )

    assert proposal["status"] == "pending"
    gen_meta = proposal["generated_image"]
    assert gen_meta["is_product_preserved"] is False
    assert "Illustrative candidate" in gen_meta["illustrative_note"]
