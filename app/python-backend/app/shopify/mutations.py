"""
Shopify mutations module.

Responsibilities:
- Strict field whitelist enforcement (APPROVABLE_PRODUCT_FIELDS).
- Input type and shape validation for product mutations.
- Safe execution of product description and approved field mutations.
- Verification of updated product IDs.
- Mutation userErrors handling and reporting via ShopifyMutationError.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

import httpx

logger = logging.getLogger(__name__)

APPROVABLE_PRODUCT_FIELDS = frozenset({
    "title",
    "descriptionHtml",
    "productType",
    "tags",
    "seo",
    "media",
})


class ShopifyMutationError(RuntimeError):
    def __init__(self, message: str, user_errors: list[dict]):
        super().__init__(message)
        self.user_errors = user_errors


def normalize_product_id(product_id: str) -> str:
    """Validate and format a Shopify product ID as a global ID (gid)."""
    product_id = str(product_id).strip()

    if product_id.isdigit():
        return f"gid://shopify/Product/{product_id}"

    if product_id.startswith("gid://shopify/Product/"):
        return product_id

    raise ValueError("Invalid Shopify product ID.")


def validate_and_build_product_input(
    product_gid: str,
    updates: dict[str, Any],
) -> dict[str, Any]:
    """
    Validate updates against APPROVABLE_PRODUCT_FIELDS whitelist and construct
    the ProductUpdateInput dictionary for Shopify GraphQL.
    """
    if not updates:
        raise ValueError("No product fields were approved.")

    invalid_fields = set(updates.keys()) - APPROVABLE_PRODUCT_FIELDS
    if invalid_fields:
        raise ValueError(
            f"Unsupported product fields: {invalid_fields}"
        )

    product_input: dict[str, Any] = {
        "id": product_gid,
    }

    # Validate title
    if "title" in updates:
        if not isinstance(updates["title"], str) or not updates["title"].strip():
            raise ValueError("Invalid product title.")
        product_input["title"] = updates["title"].strip()

    # Validate description
    if "descriptionHtml" in updates:
        if not isinstance(updates["descriptionHtml"], str):
            raise ValueError("Invalid product description.")
        product_input["descriptionHtml"] = updates["descriptionHtml"]

    # Validate product type
    if "productType" in updates:
        if not isinstance(updates["productType"], str) or not updates["productType"].strip():
            raise ValueError("Invalid product type.")
        product_input["productType"] = updates["productType"].strip()

    # Validate tags
    if "tags" in updates:
        if not isinstance(updates["tags"], list):
            raise ValueError("Tags must be a list.")
        product_input["tags"] = updates["tags"]

    # Validate SEO
    if "seo" in updates:
        seo = updates["seo"]
        if not isinstance(seo, dict):
            raise ValueError("SEO must be an object.")
        if set(seo.keys()) - {"title", "description"}:
            raise ValueError("Unsupported SEO field.")
        product_input["seo"] = seo

    # Validate media (image url and alt)
    if "media" in updates:
        media_val = updates["media"]
        if isinstance(media_val, dict):
            url = media_val.get("url") or media_val.get("originalSource")
            if not url or not isinstance(url, str):
                raise ValueError("Invalid media URL in updates.")
        elif isinstance(media_val, list):
            for item in media_val:
                if not isinstance(item, dict) or not (item.get("url") or item.get("originalSource")):
                    raise ValueError("Invalid media item in updates list.")
        else:
            raise ValueError("Media updates must be a dictionary or list of media objects.")

    return product_input


async def create_product_media(
    graphql_fn: Callable[..., Any],
    normalize_id_fn: Callable[[str], str] | None,
    product_id: str,
    media: dict[str, Any] | list[dict[str, Any]],
    *,
    return_response: bool = False,
) -> dict[str, Any]:
    """Execute productCreateMedia mutation for product image additions."""
    norm_fn = normalize_id_fn or normalize_product_id
    product_gid = norm_fn(product_id)

    media_items = media if isinstance(media, list) else [media]
    create_media_input = []
    for item in media_items:
        if not isinstance(item, dict):
            continue
        url = item.get("url") or item.get("originalSource")
        alt = item.get("altText") or item.get("alt") or ""
        # If url is a local relative URL, convert or ensure it is valid
        if url:
            source_url = str(url).strip()
            # If local relative static url, Shopify requires a reachable HTTPS URL in production.
            # However in sandbox / staging or test environments, pass the source or staged URL.
            create_media_input.append({
                "originalSource": source_url,
                "alt": str(alt).strip(),
                "mediaContentType": "IMAGE",
            })

    if not create_media_input:
        raise ValueError("No valid media items provided for productCreateMedia.")

    query = """
    mutation CreateProductMedia($productId: ID!, $media: [CreateMediaInput!]!) {
        productCreateMedia(productId: $productId, media: $media) {
            media {
                id
                alt
                status
                mediaContentType
                ... on MediaImage {
                    id
                    alt
                    image {
                        url
                        altText
                    }
                }
            }
            mediaUserErrors {
                code
                field
                message
            }
            product {
                id
                title
            }
        }
    }
    """
    variables = {
        "productId": product_gid,
        "media": create_media_input,
    }

    if return_response:
        response = await graphql_fn(query, variables, include_response=True)
        mutation_result = (response.get("data") or {}).get("productCreateMedia") or {}
        user_errors = mutation_result.get("mediaUserErrors") or []
        return {
            "response": response,
            "product": mutation_result.get("product") or {"id": product_gid},
            "media": mutation_result.get("media"),
            "user_errors": user_errors,
            "graphql_errors": response.get("errors") or [],
        }

    data = await graphql_fn(query, variables)
    result = data.get("productCreateMedia") or {}
    user_errors = result.get("mediaUserErrors") or []
    if user_errors:
        raise ShopifyMutationError(
            f"Shopify productCreateMedia userErrors: {user_errors}",
            user_errors,
        )
    return result


async def update_product_description(
    graphql_fn: Callable[..., Any],
    normalize_id_fn: Callable[[str], str] | None,
    product_id: str,
    description_html: str,
) -> dict[str, Any]:
    """Execute product description update mutation with error and ID checks."""
    norm_fn = normalize_id_fn or normalize_product_id
    product_gid = norm_fn(product_id)

    query = """
    mutation UpdateProductDescription(
        $product: ProductUpdateInput!
    ) {
        productUpdate(product: $product) {
            product {
                id
                title
                descriptionHtml
            }

            userErrors {
                field
                message
            }
        }
    }
    """

    data = await graphql_fn(
        query,
        {
            "product": {
                "id": product_gid,
                "descriptionHtml": description_html,
            }
        },
    )

    result = data.get("productUpdate")
    if not isinstance(result, dict):
        raise RuntimeError(
            "Shopify productUpdate returned a malformed response."
        )

    user_errors = result.get("userErrors")
    if not isinstance(user_errors, list):
        raise RuntimeError(
            "Shopify productUpdate response omitted userErrors."
        )

    if user_errors:
        raise ShopifyMutationError(
            f"Shopify productUpdate userErrors: {user_errors}",
            user_errors,
        )

    updated_product = result.get("product")
    if not updated_product or updated_product.get("id") != product_gid:
        raise RuntimeError(
            "Shopify update verification failed."
        )

    return updated_product


async def update_product_fields(
    graphql_fn: Callable[..., Any],
    normalize_id_fn: Callable[[str], str] | None,
    product_id: str,
    updates: dict[str, Any],
    *,
    return_response: bool = False,
) -> dict[str, Any]:
    """Execute approved product fields update mutation with whitelist safety checks."""
    norm_fn = normalize_id_fn or normalize_product_id
    product_gid = norm_fn(product_id)

    has_media = "media" in updates
    media_val = updates.get("media")
    standard_updates = {k: v for k, v in updates.items() if k != "media"}

    media_result = None
    if has_media:
        media_result = await create_product_media(
            graphql_fn,
            norm_fn,
            product_id,
            media_val,
            return_response=return_response,
        )

    # If only media was updated, return media result directly
    if not standard_updates:
        if return_response:
            return media_result
        return media_result.get("product") if isinstance(media_result, dict) and "product" in media_result else {"id": product_gid}

    product_input = validate_and_build_product_input(product_gid, standard_updates)

    query = """
    mutation UpdateApprovedProductFields(
        $product: ProductUpdateInput!
    ) {
        productUpdate(product: $product) {
            product {
                id
                title
                descriptionHtml
                productType
                tags
                seo {
                    title
                    description
                }
            }

            userErrors {
                field
                message
            }
        }
    }
    """

    variables = {"product": product_input}
    if return_response:
        response = await graphql_fn(
            query,
            variables,
            include_response=True,
        )
        update_result = (response.get("data") or {}).get("productUpdate")
        user_errs = (
            update_result.get("userErrors")
            if isinstance(update_result, dict)
            else None
        ) or []
        if media_result and isinstance(media_result, dict):
            user_errs = [*user_errs, *(media_result.get("user_errors") or [])]
        return {
            "response": response,
            "product": (
                update_result.get("product")
                if isinstance(update_result, dict)
                else None
            ),
            "media": media_result.get("media") if isinstance(media_result, dict) else None,
            "user_errors": user_errs if user_errs else None,
            "graphql_errors": response.get("errors") or [],
        }

    data = await graphql_fn(query, variables)

    result = data.get("productUpdate")
    if not isinstance(result, dict):
        raise RuntimeError(
            "Shopify productUpdate returned a malformed response."
        )

    user_errors = result.get("userErrors")
    if not isinstance(user_errors, list):
        raise RuntimeError(
            "Shopify productUpdate response omitted userErrors."
        )

    if user_errors:
        raise ShopifyMutationError(
            f"Shopify productUpdate userErrors: {user_errors}",
            user_errors,
        )

    updated_product = result.get("product")
    if not updated_product or updated_product.get("id") != product_gid:
        raise RuntimeError(
            "Shopify product update verification failed."
        )

    return updated_product


async def staged_upload_image(
    graphql_fn: Callable[..., Any],
    filename: str,
    image_bytes: bytes,
    mime_type: str = "image/jpeg",
) -> str:
    """Create a Shopify staged upload target and upload raw image bytes."""
    if not image_bytes:
        raise ValueError("Cannot upload empty image bytes.")

    query = """
    mutation StagedUploadsCreate($input: [StagedUploadInput!]!) {
        stagedUploadsCreate(input: $input) {
            stagedTargets {
                url
                resourceUrl
                parameters {
                    name
                    value
                }
            }
            userErrors {
                field
                message
            }
        }
    }
    """
    variables = {
        "input": [
            {
                "filename": filename,
                "mimeType": mime_type,
                "httpMethod": "POST",
                "resource": "PRODUCT_IMAGE",
                "fileSize": str(len(image_bytes)),
            }
        ]
    }

    data = await graphql_fn(query, variables)
    result = data.get("stagedUploadsCreate") or {}
    user_errors = result.get("userErrors") or []
    if user_errors:
        raise ShopifyMutationError(
            f"Shopify stagedUploadsCreate userErrors: {user_errors}",
            user_errors,
        )

    targets = result.get("stagedTargets") or []
    if not targets:
        raise RuntimeError("Shopify stagedUploadsCreate returned no staged targets.")

    target = targets[0]
    upload_url = target.get("url")
    resource_url = target.get("resourceUrl")
    parameters = target.get("parameters") or []

    if not upload_url or not resource_url:
        raise RuntimeError("Shopify staged upload target is missing upload or resource URL.")

    form_data = {p["name"]: p["value"] for p in parameters if p.get("name")}

    async with httpx.AsyncClient(timeout=60) as client:
        upload_res = await client.post(
            upload_url,
            data=form_data,
            files={"file": (filename, image_bytes, mime_type)},
        )

    if upload_res.status_code not in (200, 201, 204):
        raise RuntimeError(
            f"Shopify staged image upload failed with HTTP {upload_res.status_code}."
        )

    return resource_url


async def wait_for_media_ready(
    graphql_fn: Callable[..., Any],
    media_id: str,
    *,
    timeout_seconds: float = 30.0,
    poll_interval: float = 1.5,
) -> dict[str, Any]:
    """Poll a Shopify MediaImage node until status is READY."""
    query = """
    query PollMediaStatus($id: ID!) {
        node(id: $id) {
            ... on MediaImage {
                id
                status
                alt
                image {
                    url
                    altText
                }
                mediaErrors {
                    code
                    details
                    message
                }
            }
        }
    }
    """

    deadline = asyncio.get_running_loop().time() + timeout_seconds
    last_node: dict[str, Any] = {}

    while True:
        data = await graphql_fn(query, {"id": media_id})
        node = data.get("node") or {}
        last_node = node
        status = str(node.get("status") or "").upper()

        if status == "READY":
            return node
        if status == "FAILED":
            errors = node.get("mediaErrors") or []
            raise RuntimeError(f"Shopify media processing failed: {errors}")

        if asyncio.get_running_loop().time() >= deadline:
            raise RuntimeError(
                f"Timed out waiting for Shopify media {media_id} to become READY (last status: {last_node.get('status')})."
            )

        await asyncio.sleep(poll_interval)


async def reorder_product_media(
    graphql_fn: Callable[..., Any],
    normalize_id_fn: Callable[[str], str] | None,
    product_id: str,
    media_id: str,
    new_position: str = "0",
) -> dict[str, Any]:
    """Move a product media item to new_position (default '0' for featured image)."""
    norm_fn = normalize_id_fn or normalize_product_id
    product_gid = norm_fn(product_id)

    query = """
    mutation ProductReorderMedia($id: ID!, $moves: [MoveInput!]!) {
        productReorderMedia(id: $id, moves: $moves) {
            job {
                id
                done
            }
            mediaUserErrors {
                code
                field
                message
            }
        }
    }
    """
    variables = {
        "id": product_gid,
        "moves": [{"id": media_id, "newPosition": str(new_position)}],
    }

    data = await graphql_fn(query, variables)
    result = data.get("productReorderMedia") or {}
    user_errors = result.get("mediaUserErrors") or []
    if user_errors:
        raise ShopifyMutationError(
            f"Shopify productReorderMedia userErrors: {user_errors}",
            user_errors,
        )

    job = result.get("job") or {}
    job_id = job.get("id")
    if job_id and not job.get("done"):
        job_query = """
        query PollJob($id: ID!) {
            job(id: $id) {
                id
                done
            }
        }
        """
        for _ in range(15):
            await asyncio.sleep(1.0)
            job_data = await graphql_fn(job_query, {"id": job_id})
            job_info = job_data.get("job") or {}
            if job_info.get("done"):
                break

    return result


async def verify_product_featured_media(
    graphql_fn: Callable[..., Any],
    normalize_id_fn: Callable[[str], str] | None,
    product_id: str,
    media_id: str,
    expected_alt: str | None = None,
    *,
    retries: int = 5,
    retry_interval: float = 1.0,
) -> dict[str, Any]:
    """Read back the Shopify product and verify featured media, alt text, and URL."""
    norm_fn = normalize_id_fn or normalize_product_id
    product_gid = norm_fn(product_id)

    query = """
    query VerifyProductMedia($id: ID!) {
        product(id: $id) {
            id
            title
            featuredMedia {
                id
                alt
                ... on MediaImage {
                    id
                    status
                    alt
                    image {
                        url
                        altText
                    }
                }
            }
            media(first: 25) {
                nodes {
                    id
                    alt
                    mediaContentType
                    ... on MediaImage {
                        id
                        status
                        alt
                        image {
                            url
                            altText
                        }
                    }
                }
            }
        }
    }
    """

    last_failure = "Verification did not run."
    for attempt in range(max(1, retries)):
        data = await graphql_fn(query, {"id": product_gid})
        product = data.get("product")
        if not product or product.get("id") != product_gid:
            raise RuntimeError(f"Shopify product {product_gid} could not be read back.")

        featured = product.get("featuredMedia") or {}
        media_nodes = (product.get("media") or {}).get("nodes") or []
        matching = next((m for m in media_nodes if m.get("id") == media_id), None)

        if not matching:
            last_failure = f"Media {media_id} not found on product {product_gid}."
        elif str(matching.get("status") or "").upper() != "READY":
            last_failure = f"Media {media_id} status is {matching.get('status')}, expected READY."
        elif featured.get("id") != media_id:
            last_failure = f"Featured media is {featured.get('id')}, expected {media_id}."
        else:
            image_obj = matching.get("image") or featured.get("image") or {}
            image_url = image_obj.get("url")
            actual_alt = (
                matching.get("alt")
                or image_obj.get("altText")
                or featured.get("alt")
                or ""
            ).strip()

            if not image_url:
                last_failure = f"Verified media {media_id} is missing image URL."
            elif expected_alt and actual_alt != expected_alt.strip():
                last_failure = (
                    f"Alt text mismatch: expected '{expected_alt.strip()}', got '{actual_alt}'."
                )
            else:
                return {
                    "verified": True,
                    "product_id": product_gid,
                    "product_title": product.get("title"),
                    "media_id": media_id,
                    "image_url": image_url,
                    "alt_text": actual_alt,
                    "media_count": len(media_nodes),
                }

        if attempt < retries - 1:
            await asyncio.sleep(retry_interval)

    raise RuntimeError(f"Shopify read-back verification failed: {last_failure}")
