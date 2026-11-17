
import logging
import re
import unicodedata
import inspect

import httpx

from app.core.config import settings
from app.shopify.auth import ShopifyAuthManager


logger = logging.getLogger(__name__)


class ShopifyMutationError(RuntimeError):
    def __init__(self, message: str, user_errors: list[dict]):
        super().__init__(message)
        self.user_errors = user_errors


class ShopifyProductSearchError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        error_type: str,
        graphql_errors: bool = False,
    ):
        super().__init__(message)
        self.error_type = error_type
        self.graphql_errors = graphql_errors


class ShopifyProductSearchResults(list):
    def __init__(self, products: list[dict], diagnostics: dict):
        super().__init__(products)
        self.diagnostics = diagnostics


class ShopifyProductScanError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        products: list[dict],
        scan_metadata: dict,
    ):
        super().__init__(message)
        self.products = products
        self.scan_metadata = scan_metadata


def classify_shopify_search_error(message: str, error_codes=()) -> str:
    normalized = str(message or "").casefold()
    normalized_codes = {
        str(code or "").casefold()
        for code in error_codes
    }
    if (
        "authentication failed" in normalized
        or "authentication service" in normalized
        or "http 401" in normalized
    ):
        return "authentication"
    if normalized_codes.intersection({"access_denied", "missing_scopes"}):
        return "permissions"
    if "http 403" in normalized:
        return "permissions"
    if "graphql errors" in normalized:
        return "graphql"
    if "pagination" in normalized:
        return "pagination"
    return "api"


class ShopifyClient:

    def __init__(self, shop_domain: str):

        if not shop_domain:
            raise ValueError(
                "Shop domain is required."
            )

        shop_domain = shop_domain.strip().lower()

        if (
            not shop_domain.endswith(".myshopify.com")
            or "://" in shop_domain
            or "/" in shop_domain
        ):
            raise ValueError(
                "Invalid Shopify store domain."
            )

        self.shop_domain = shop_domain

        self.url = (
            f"https://{self.shop_domain}"
            f"/admin/api/{settings.SHOPIFY_API_VERSION}/graphql.json"
        )

        # Every Shopify operation uses this same
        # authentication manager.
        self.auth = ShopifyAuthManager(
            shop_domain=self.shop_domain,
            client_id=settings.SHOPIFY_CLIENT_ID,
            client_secret=(
                settings.SHOPIFY_CLIENT_SECRET.get_secret_value()
            ),
        )

    # -------------------------------------------------
    # 1. COMMON GRAPHQL REQUEST
    # -------------------------------------------------

   
    async def graphql(
        self,
        query: str,
        variables: dict | None = None,
        *,
        include_response: bool = False,
    ):

        async def send_request(access_token: str):

            async with httpx.AsyncClient(timeout=45) as client:

                return await client.post(
                    self.url,
                    headers={
                        "X-Shopify-Access-Token": access_token,
                        "Content-Type": "application/json",
                    },
                    json={
                        "query": query,
                        "variables": variables or {},
                    },
                )

        # Get the centrally managed access token.
        access_token = await self.auth.get_access_token()

        response = await send_request(access_token)

        # Renew only when Shopify rejects the token.
        if response.status_code == 401:

            await self.auth.invalidate(access_token)

            access_token = await self.auth.get_access_token()

            response = await send_request(access_token)

        if response.status_code != 200:

            raise RuntimeError(f"Shopify API HTTP {response.status_code}.")

        result = response.json()

        if result.get("errors"):
            if not include_response:
                raise RuntimeError("Shopify returned GraphQL errors.")

        data = result.get("data")

        if data is None and not include_response:

            raise RuntimeError(
                "Shopify returned no GraphQL data."
            )

        return result if include_response else data


    # -------------------------------------------------
    # 2. NORMALIZE PRODUCT ID
    # -------------------------------------------------

    def normalize_product_id(self, product_id: str) -> str:
        product_id = str(product_id).strip()

        if product_id.isdigit():
            return f"gid://shopify/Product/{product_id}"

        if product_id.startswith("gid://shopify/Product/"):
            return product_id

        raise ValueError("Invalid Shopify product ID.")

    # -------------------------------------------------
    # 3. TEST SHOPIFY CONNECTION
    # -------------------------------------------------

    async def test_connection(self):
        query = """
        query {
            shop {
                name
                myshopifyDomain
            }
        }
        """

        data = await self.graphql(query)
        return data["shop"]

    # -------------------------------------------------
    # 4. REUSABLE PRODUCT FIELDS
    # -------------------------------------------------

    def product_fields(self):
        return """
            id
            title
            handle
            descriptionHtml
            vendor
            productType
            status
            tags

            category {
                id
                fullName
            }

            seo {
                title
                description
            }

            featuredImage {
                url
                altText
            }

            images(first: 250) {
                nodes {
                    id
                    url
                    altText
                }
            }

            metafields(first: 50) {
                nodes {
                    id
                    namespace
                    key
                    value
                    type
                }
            }

            variants(first: 50) {
                nodes {
                    id
                    title
                    sku
                    barcode
                    price
                    compareAtPrice
                    inventoryQuantity

                    inventoryItem {
                        tracked
                        requiresShipping

                        measurement {
                            weight {
                                value
                                unit
                            }
                        }
                    }
                }
            }
        """

    # -------------------------------------------------
    # 5. GET ONE EXACT PRODUCT
    # -------------------------------------------------

    async def get_product_by_id(self, product_id: str):
        product_gid = self.normalize_product_id(product_id)

        query = """
        query GetProductReadiness($id: ID!) {
            product(id: $id) {
                """ + self.product_fields() + """
            }
        }
        """

        data = await self.graphql(
            query,
            {"id": product_gid},
        )

        product = data.get("product")

        if not product:
            raise ValueError(
                f"Shopify product not found: {product_gid}"
            )

        if product.get("id") != product_gid:
            raise RuntimeError(
                "PRODUCT_ID_MISMATCH: Shopify returned a different product."
            )

        return product

    # -------------------------------------------------
    # 6. GET ALL PRODUCTS FOR AUDIT
    # -------------------------------------------------

    async def get_products(self, limit: int = 50):

        query = """
        query GetProducts($first: Int!, $after: String) {
            products(first: $first, after: $after) {
                pageInfo {
                    hasNextPage
                    endCursor
                }

                nodes {
                    """ + self.product_fields() + """
                }
            }
        }
        """

        maximum = max(
            1,
            min(limit, settings.MAX_PRODUCTS_PER_AUDIT),
        )

        products = []
        cursor = None

        while len(products) < maximum:

            batch_size = min(25, maximum - len(products))

            data = await self.graphql(
                query,
                {
                    "first": batch_size,
                    "after": cursor,
                },
            )

            connection = data["products"]
            nodes = connection["nodes"]

            products.extend(nodes)

            page_info = connection["pageInfo"]

            if not page_info["hasNextPage"] or not nodes:
                break

            cursor = page_info["endCursor"]

        return products

    async def get_product_count(self):
        query = """
        query GetProductCount {
            productsCount(limit: null) {
                count
                precision
            }
        }
        """
        data = await self.graphql(query)
        count_result = data.get("productsCount")
        if not isinstance(count_result, dict):
            raise RuntimeError("Shopify returned no product count.")
        return {
            "count": int(count_result["count"]),
            "precision": str(count_result.get("precision") or "UNKNOWN"),
        }

    async def scan_all_products(self, progress_callback=None):
        """Fetch every product page and report whether the scan is complete."""
        total_count = None
        total_count_precision = "UNKNOWN"
        scan_warnings = []
        try:
            count_result = await self.get_product_count()
        except (httpx.HTTPError, RuntimeError, TypeError, ValueError, KeyError):
            logger.warning(
                "Shopify product count is unavailable; scanning pages to completion",
                extra={
                    "search_function": "scan_all_products",
                    "shop_domain": self.shop_domain,
                    "total_count": None,
                    "pagination_complete": False,
                },
                exc_info=True,
            )
            scan_warnings.append(
                "Shopify total product count was unavailable; completion will be based on pagination."
            )
        else:
            total_count = count_result["count"]
            total_count_precision = count_result["precision"]

        query = """
        query ScanAllProducts($first: Int!, $after: String) {
            products(first: $first, after: $after) {
                pageInfo {
                    hasNextPage
                    endCursor
                }
                nodes {
                    """ + self.product_fields() + """
                }
            }
        }
        """
        products_by_id = {}
        cursor = None
        seen_cursors = set()
        pages_fetched = 0

        def progress_snapshot(*, pagination_complete, scan_complete=False):
            scanned_count = len(products_by_id)
            progress_percent = None
            if total_count is not None:
                progress_percent = (
                    100
                    if total_count == 0
                    else round(min(100, scanned_count * 100 / total_count), 1)
                )
            return {
                "scanned_count": scanned_count,
                "total_count": total_count,
                "total_count_precision": total_count_precision,
                "pages_fetched": pages_fetched,
                "progress_percent": progress_percent,
                "pagination_complete": pagination_complete,
                "scan_complete": scan_complete,
            }

        def incomplete_scan(message: str, error_type: str):
            metadata = progress_snapshot(pagination_complete=False)
            metadata.update({
                "scan_complete": False,
                "scan_error_type": error_type,
                "scan_warnings": list(scan_warnings),
            })
            logger.error(
                "Shopify catalog scan did not complete",
                extra={
                    "search_function": "scan_all_products",
                    "shop_domain": self.shop_domain,
                    **metadata,
                },
            )
            return ShopifyProductScanError(
                message,
                products=list(products_by_id.values()),
                scan_metadata=metadata,
            )

        while True:
            try:
                data = await self.graphql(
                    query,
                    {
                        "first": 25,
                        "after": cursor,
                    },
                )
            except httpx.HTTPError as exc:
                raise incomplete_scan(
                    "Shopify could not finish fetching the product catalog.",
                    "network",
                ) from exc
            except RuntimeError as exc:
                raise incomplete_scan(
                    "Shopify could not finish fetching the product catalog.",
                    classify_shopify_search_error(str(exc)),
                ) from exc

            connection = data.get("products") if isinstance(data, dict) else None
            if not isinstance(connection, dict):
                raise incomplete_scan(
                    "Shopify returned malformed product scan data.",
                    "graphql",
                )
            nodes = connection.get("nodes")
            page_info = connection.get("pageInfo")
            if not isinstance(nodes, list) or not isinstance(page_info, dict):
                raise incomplete_scan(
                    "Shopify returned malformed product scan pagination data.",
                    "pagination",
                )
            for product in nodes:
                if not isinstance(product, dict) or not product.get("id"):
                    raise incomplete_scan(
                        "Shopify returned a product without a valid ID.",
                        "graphql",
                    )
                products_by_id.setdefault(str(product["id"]), product)

            pages_fetched += 1
            has_next_page = page_info.get("hasNextPage")
            if not isinstance(has_next_page, bool):
                raise incomplete_scan(
                    "Shopify returned an invalid product pagination state.",
                    "pagination",
                )

            logger.info(
                "Shopify catalog scan progress",
                extra={
                    "search_function": "scan_all_products",
                    "shop_domain": self.shop_domain,
                    **progress_snapshot(
                        pagination_complete=not has_next_page,
                    ),
                },
            )
            if progress_callback:
                progress = progress_snapshot(
                    pagination_complete=not has_next_page,
                )
                callback_result = progress_callback(progress)
                if inspect.isawaitable(callback_result):
                    await callback_result

            if not has_next_page:
                break

            next_cursor = page_info.get("endCursor")
            if (
                not nodes
                or not isinstance(next_cursor, str)
                or not next_cursor
                or next_cursor == cursor
                or next_cursor in seen_cursors
            ):
                raise incomplete_scan(
                    "Shopify product scan pagination did not advance.",
                    "pagination",
                )
            seen_cursors.add(next_cursor)
            cursor = next_cursor

        products = list(products_by_id.values())
        scan_complete = True
        scan_error = None
        if (
            total_count is not None
            and total_count_precision.casefold() == "exact"
            and len(products) != total_count
        ):
            scan_complete = False
            scan_error = (
                "The Shopify product count changed or did not match the scanned IDs."
            )
            scan_warnings.append(scan_error)

        metadata = progress_snapshot(
            pagination_complete=True,
            scan_complete=scan_complete,
        )
        metadata.update({
            "scan_error": scan_error,
            "scan_error_type": "count_mismatch" if scan_error else None,
            "scan_warnings": scan_warnings,
        })
        logger.info(
            "Shopify catalog scan completed",
            extra={
                "search_function": "scan_all_products",
                "shop_domain": self.shop_domain,
                **metadata,
            },
        )
        if progress_callback:
            callback_result = progress_callback(metadata)
            if inspect.isawaitable(callback_result):
                await callback_result
        return {
            "products": products,
            "scan_metadata": metadata,
        }

    async def search_products_by_title(self, title: str):
        """Search all Shopify title matches, following every GraphQL page."""
        title = str(title or "").strip()
        if not title:
            return ShopifyProductSearchResults([], {
                "title_query": "",
                "graphql_search_queries": [],
                "status_scope": [],
                "products_retrieved": 0,
                "pages_fetched": 0,
                "graphql_errors": [],
                "graphql_warnings": [],
                "pagination_complete": True,
            })

        normalized_title = unicodedata.normalize("NFKD", title)
        normalized_title = "".join(
            character
            for character in normalized_title
            if not unicodedata.combining(character)
        )
        title_terms = list(dict.fromkeys(
            re.findall(r"[a-z0-9]+", normalized_title.casefold())
        ))
        if not title_terms:
            return ShopifyProductSearchResults([], {
                "title_query": "",
                "graphql_search_queries": [],
                "status_scope": [],
                "products_retrieved": 0,
                "pages_fetched": 0,
                "graphql_errors": [],
                "graphql_warnings": [],
                "pagination_complete": True,
            })

        title_query = " AND ".join(
            f"title:{term}*" for term in title_terms
        )
        query = """
        query SearchProductsByTitle($first: Int!, $after: String, $query: String!) {
            products(first: $first, after: $after, query: $query) {
                pageInfo {
                    hasNextPage
                    endCursor
                }
                nodes {
                    id
                    title
                }
            }
        }
        """
        products_by_id = {}
        pages_retrieved = 0
        graphql_errors = []
        graphql_warnings = []
        status_scope = []
        statuses = ("active", "draft", "archived", "unlisted")
        logger.info(
            "Starting Shopify product title search",
            extra={
                "search_function": "search_products_by_title",
                "shop_domain": self.shop_domain,
                "title_query": title_query,
                "status_scope": list(statuses),
            },
        )
        for status in statuses:
            search_query = f"{title_query} AND status:{status}"
            cursor = None
            seen_cursors = set()
            status_pages = 0
            status_supported = True
            while True:
                try:
                    response = await self.graphql(
                        query,
                        {
                            "first": 100,
                            "after": cursor,
                            "query": search_query,
                        },
                        include_response=True,
                    )
                except httpx.HTTPError as exc:
                    logger.exception(
                        "Shopify product title search could not reach Shopify",
                        extra={
                            "search_function": "search_products_by_title",
                            "shop_domain": self.shop_domain,
                            "graphql_search_query": search_query,
                            "product_status_scope": status,
                            "pages_fetched": pages_retrieved,
                            "pagination_complete": False,
                        },
                    )
                    raise ShopifyProductSearchError(
                        "Shopify product search failed because the Shopify API could not be reached.",
                        error_type="network",
                    ) from exc
                except RuntimeError as exc:
                    error_type = classify_shopify_search_error(str(exc))
                    logger.error(
                        "Shopify product title search request failed",
                        extra={
                            "search_function": "search_products_by_title",
                            "shop_domain": self.shop_domain,
                            "graphql_search_query": search_query,
                            "product_status_scope": status,
                            "pages_fetched": pages_retrieved,
                            "error_type": error_type,
                            "graphql_errors": error_type == "graphql",
                            "pagination_complete": False,
                        },
                    )
                    raise ShopifyProductSearchError(
                        (
                            "Shopify product search failed because the app is not authorized to search products."
                            if error_type == "permissions"
                            else "Shopify authentication failed during product search."
                            if error_type == "authentication"
                            else "Shopify returned GraphQL errors during product search."
                            if error_type == "graphql"
                            else "Shopify product search failed because the Shopify API returned an error."
                        ),
                        error_type=error_type,
                        graphql_errors=error_type == "graphql",
                    ) from exc

                errors = response.get("errors") or []
                error_codes = [
                    (item.get("extensions") or {}).get("code")
                    for item in errors
                    if isinstance(item, dict)
                ]
                error_messages = [
                    str(item.get("message") or "")
                    for item in errors
                    if isinstance(item, dict)
                ]
                error_type = classify_shopify_search_error(
                    " ".join(error_messages),
                    error_codes,
                )
                if errors:
                    graphql_errors.extend(error_codes or ["graphql_error"])
                    unsupported_unlisted_filter = (
                        status == "unlisted"
                        and "unlisted" in " ".join(error_messages).casefold()
                        and any(
                            word in " ".join(error_messages).casefold()
                            for word in ("invalid", "unknown", "unsupported", "not supported")
                        )
                    )
                    if unsupported_unlisted_filter:
                        status_supported = False
                        graphql_warnings.append(
                            "The unlisted product status filter is unsupported by this store/API."
                        )
                        logger.warning(
                            "Shopify does not support the unlisted product status filter",
                            extra={
                                "search_function": "search_products_by_title",
                                "shop_domain": self.shop_domain,
                                "graphql_search_query": search_query,
                                "product_status_scope": status,
                                "graphql_error_codes": error_codes,
                                "pagination_complete": True,
                            },
                        )
                        break
                    logger.error(
                        "Shopify returned GraphQL errors during product title search",
                        extra={
                            "search_function": "search_products_by_title",
                            "shop_domain": self.shop_domain,
                            "graphql_search_query": search_query,
                            "product_status_scope": status,
                            "graphql_error_codes": error_codes,
                            "error_type": error_type,
                            "pages_fetched": pages_retrieved,
                            "pagination_complete": False,
                        },
                    )
                    raise ShopifyProductSearchError(
                        (
                            "Shopify product search is missing required product permissions."
                            if error_type == "permissions"
                            else "Shopify returned GraphQL errors during product search."
                        ),
                        error_type=error_type,
                        graphql_errors=True,
                    )

                extensions = response.get("extensions") or {}
                warnings = list(extensions.get("warnings") or [])
                for search_diagnostic in extensions.get("search") or []:
                    if isinstance(search_diagnostic, dict):
                        warnings.extend(search_diagnostic.get("warnings") or [])
                if warnings:
                    warning_text = " ".join(str(item) for item in warnings)
                    graphql_warnings.extend(str(item) for item in warnings)
                    unsupported_unlisted_filter = (
                        status == "unlisted"
                        and "unlisted" in warning_text.casefold()
                        and any(
                            word in warning_text.casefold()
                            for word in ("invalid", "unknown", "unsupported", "not supported")
                        )
                    )
                    if unsupported_unlisted_filter:
                        status_supported = False
                        logger.warning(
                            "Shopify warned that unlisted products are not searchable",
                            extra={
                                "search_function": "search_products_by_title",
                                "shop_domain": self.shop_domain,
                                "graphql_search_query": search_query,
                                "product_status_scope": status,
                                "graphql_warnings": warnings,
                                "pagination_complete": True,
                            },
                        )
                        break
                    logger.warning(
                        "Shopify product title search returned search warnings",
                        extra={
                            "search_function": "search_products_by_title",
                            "shop_domain": self.shop_domain,
                            "graphql_search_query": search_query,
                            "product_status_scope": status,
                            "graphql_warnings": warnings,
                        },
                    )

                data = response.get("data")
                connection = data.get("products") if isinstance(data, dict) else None
                if not isinstance(connection, dict):
                    logger.error(
                        "Shopify product title search returned no product connection",
                        extra={
                            "search_function": "search_products_by_title",
                            "shop_domain": self.shop_domain,
                            "graphql_search_query": search_query,
                            "product_status_scope": status,
                            "pages_fetched": pages_retrieved,
                            "graphql_errors": [],
                            "pagination_complete": False,
                        },
                    )
                    raise ShopifyProductSearchError(
                        "Shopify returned no product search data.",
                        error_type="graphql",
                    )
                nodes = connection.get("nodes")
                page_info = connection.get("pageInfo")
                if not isinstance(nodes, list) or not isinstance(page_info, dict):
                    logger.error(
                        "Shopify product title search returned malformed pagination data",
                        extra={
                            "search_function": "search_products_by_title",
                            "shop_domain": self.shop_domain,
                            "graphql_search_query": search_query,
                            "product_status_scope": status,
                            "pages_fetched": pages_retrieved,
                            "graphql_errors": [],
                            "pagination_complete": False,
                        },
                    )
                    raise ShopifyProductSearchError(
                        "Shopify returned malformed product search pagination data.",
                        error_type="graphql",
                    )
                for product in nodes:
                    if isinstance(product, dict) and product.get("id"):
                        products_by_id.setdefault(str(product["id"]), product)
                pages_retrieved += 1
                status_pages += 1
                has_next_page = page_info.get("hasNextPage")
                if not isinstance(has_next_page, bool):
                    logger.error(
                        "Shopify product title search returned invalid page state",
                        extra={
                            "search_function": "search_products_by_title",
                            "shop_domain": self.shop_domain,
                            "graphql_search_query": search_query,
                            "product_status_scope": status,
                            "pages_fetched": pages_retrieved,
                            "graphql_errors": [],
                            "pagination_complete": False,
                        },
                    )
                    raise ShopifyProductSearchError(
                        "Shopify returned malformed product search pagination data.",
                        error_type="pagination",
                    )
                if not has_next_page:
                    break
                next_cursor = page_info.get("endCursor")
                if (
                    not nodes
                    or not isinstance(next_cursor, str)
                    or not next_cursor
                    or next_cursor == cursor
                    or next_cursor in seen_cursors
                ):
                    logger.error(
                        "Shopify product title search pagination did not advance",
                        extra={
                            "search_function": "search_products_by_title",
                            "shop_domain": self.shop_domain,
                            "graphql_search_query": search_query,
                            "product_status_scope": status,
                            "pages_fetched": pages_retrieved,
                            "products_retrieved": len(products_by_id),
                            "pagination_complete": False,
                        },
                    )
                    raise ShopifyProductSearchError(
                        "Shopify product search pagination did not complete.",
                        error_type="pagination",
                    )
                seen_cursors.add(next_cursor)
                cursor = next_cursor
            status_scope.append({
                "status": status,
                "pages_fetched": status_pages,
                "supported": status_supported,
            })

        products = list(products_by_id.values())
        diagnostics = {
            "title_query": title_query,
            "graphql_search_queries": [
                f"{title_query} AND status:{status}"
                for status in statuses
            ],
            "status_scope": status_scope,
            "products_retrieved": len(products),
            "pages_fetched": pages_retrieved,
            "graphql_errors": graphql_errors,
            "graphql_warnings": graphql_warnings,
            "pagination_complete": True,
        }
        logger.info(
            "Shopify product title search completed",
            extra={
                "search_function": "search_products_by_title",
                "shop_domain": self.shop_domain,
                "graphql_search_query": title_query,
                "product_status_scope": status_scope,
                "products_retrieved": len(products),
                "pages_fetched": pages_retrieved,
                "graphql_errors": graphql_errors,
                "graphql_warnings": graphql_warnings,
                "pagination_complete": True,
            },
        )
        return ShopifyProductSearchResults(products, diagnostics)

    # -------------------------------------------------
    # 7. UPDATE ONLY PRODUCT DESCRIPTION
    # -------------------------------------------------

    async def update_product_description(
        self,
        product_id: str,
        description_html: str,
    ):

        product_gid = self.normalize_product_id(product_id)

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

        data = await self.graphql(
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

        if (
            not updated_product
            or updated_product.get("id") != product_gid
        ):
            raise RuntimeError(
                "Shopify update verification failed."
            )

        return updated_product


    # -------------------------------------------------
    # 8. UPDATE APPROVED PRODUCT FIELDS
    # -------------------------------------------------

    async def update_product_fields(
        self,
        product_id: str,
        updates: dict,
        *,
        return_response: bool = False,
    ):
        product_gid = self.normalize_product_id(product_id)

        allowed_fields = {
            "title",
            "descriptionHtml",
            "productType",
            "tags",
            "seo",
        }

        if not updates:
            raise ValueError("No product fields were approved.")

        invalid_fields = set(updates.keys()) - allowed_fields

        if invalid_fields:
            raise ValueError(
                f"Unsupported product fields: {invalid_fields}"
            )

        product_input = {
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
            response = await self.graphql(
                query,
                variables,
                include_response=True,
            )
            update_result = (response.get("data") or {}).get("productUpdate")
            return {
                "response": response,
                "product": (
                    update_result.get("product")
                    if isinstance(update_result, dict)
                    else None
                ),
                "user_errors": (
                    update_result.get("userErrors")
                    if isinstance(update_result, dict)
                    else None
                ),
                "graphql_errors": response.get("errors") or [],
            }

        data = await self.graphql(query, variables)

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

        if (
            not updated_product
            or updated_product.get("id") != product_gid
        ):
            raise RuntimeError(
                "Shopify product update verification failed."
            )

        return updated_product
