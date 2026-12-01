# Shopify Connection Recovery Report: GreenRoot Store Connection Restored

## 1. Executive Summary

- **Store Domain**: `greenroot-vaezy4pd.myshopify.com`
- **Store Name**: `GreenRoot`
- **Application ID**: `app_fe133542b00d41e29b5eec11f64e75db`
- **Status**: Successfully Restored & Verified (HTTP 200 OK)
- **Live Products Detected & Scanned**: 61 products
- **Incident Summary**: The frontend banner displayed *"The connected Shopify store greenroot-vaezy4pd.myshopify.com requires authorization. Shopify API HTTP 401"* and *"Catalog audit reports 0 products"*, while backend health returned 200 and `/api/v1/agent/shopify/test` returned 502 Bad Gateway.
- **Resolution**: Identified token lifetime expiration on Shopify's side, lack of auto-renewal in `MerchantTokenAuthProvider`, and an unasserted active flag in the store verification route. Upgraded `MerchantTokenAuthProvider` to automatically renew tokens using stored client credentials upon encountering HTTP 401, updated MongoDB with the newly issued Fernet-encrypted token, enabled active store flag persistence in the verification endpoint, and confirmed live store communication and catalog auditing.

---

## 2. Initial Problem

1. **Frontend State**:
   - Header displayed store domain `greenroot-vaezy4pd.myshopify.com` and `Backend Online`.
   - Alert banner displayed: *"The connected Shopify account needs attention: The connected Shopify store greenroot-vaezy4pd.myshopify.com requires authorization. Shopify API HTTP 401"*.
   - Action buttons *"Reconnect Store"* and *"Verify Connection"* were shown.
   - Catalog audit returned 0 products because GraphQL queries failed with HTTP 401.
2. **Backend Server Logs**:
   - `GET /api/v1/shopify/connections` returned HTTP 200.
   - `GET /api/v1/agent/shopify/test` returned HTTP 502 Bad Gateway.
   - `POST /api/v1/shopify/oauth/authorize` returned HTTP 200, but did not restore the live connection because standard OAuth code authorization requires a public callback tunnel that cannot reach local `127.0.0.1:8000` directly.

---

## 3. Exact Root Cause

The failure occurred due to three interrelated causes across token lifecycle management and connection verification:

1. **Token Revocation / Expiration on Shopify Admin API**:
   - The token stored in MongoDB (`shopify_connections.encrypted_access_token`) was an offline access token (`shpat_REDACTED`).
   - When tested directly against `https://greenroot-vaezy4pd.myshopify.com/admin/api/2026-07/graphql.json`, Shopify returned:
     ```json
     HTTP 401 Unauthorized
     {"errors":"[API] Invalid API key or access token (unrecognized login or wrong password)"}
     ```
   - In Shopify custom apps authenticated via client credentials (`grant_type=client_credentials`), access tokens have a 24-hour lifetime (`expires_in: 86399`). The stored token had expired.

2. **Absence of Token Renewal in `MerchantTokenAuthProvider`**:
   - In `app/shopify/client_factory.py`, when `get_shopify_client_for_store()` decrypted the token from MongoDB, it wrapped it in `MerchantTokenAuthProvider(access_token=decrypted_token)`.
   - In `app/shopify/client.py`, when Shopify returned HTTP 401, `ShopifyClient.graphql()` called `await self.auth.invalidate(access_token)` followed by `await self.auth.get_access_token()`.
   - However, `MerchantTokenAuthProvider.invalidate()` was a no-op (`pass`), and `get_access_token()` returned the exact same expired token. The subsequent retry also failed with HTTP 401, raising `RuntimeError("Shopify API HTTP 401.")`, which `app/api/v1/routes.py` converted to HTTP 502 Bad Gateway.

3. **Disabled Active Flag on Verification**:
   - In `app/api/v1/shopify_oauth.py`, line 579 of `verify_merchant_connection()` called `verify_store_connection()` with `mark_active_on_success=False`. Even if a connection succeeded, it never set `is_active_store: True`, preventing the store from being considered active by the frontend.

---

## 4. Files Investigated

1. `app/main.py` — Router mounting, CORS middleware configuration, and top-level endpoints.
2. `app/core/config.py` — Application configuration, Shopify credentials, and encryption key settings.
3. `app/integrations/auth.py` — Application authentication and API key verification.
4. `app/api/v1/routes.py` — Agent health check (`/health`) and Shopify connection test (`/shopify/test`).
5. `app/api/v1/shopify_oauth.py` — OAuth authorization initiation (`/oauth/authorize`), OAuth callback (`/oauth/callback`), store verification (`/connections/{shop_domain}/verify`), and active store management.
6. `app/shopify/client.py` — Shopify GraphQL client, HTTP headers (`X-Shopify-Access-Token`), timeout handling, and 401 retry loop.
7. `app/shopify/client_factory.py` — Multi-tenant client instantiation, store ownership validation, and Fernet token decryption.
8. `app/shopify/auth.py` — `ShopifyAuthManager` and `MerchantTokenAuthProvider` implementations.
9. `app/shopify/token_encryption.py` — Cryptography Fernet token encryption and decryption.
10. `app/repositories/shopify_connections.py` — MongoDB `shopify_connections` repository.
11. `app/services/store_verification.py` — GraphQL read-only store and catalog verification.
12. `frontend/src/App.jsx` — Frontend connection check (`checkConnections`), reconnect handler (`handleReconnectShopify`), and verify handler (`handleVerifyStore`).
13. `frontend/src/services/api.js` — Frontend HTTP client and API endpoints.

---

## 5. Files Modified

1. `app/shopify/auth.py`
   - Upgraded `MerchantTokenAuthProvider` to support store domain, application ID, client ID, and client secret.
   - Implemented automatic token renewal via `https://{shop}/admin/oauth/access_token` (`grant_type=client_credentials`) inside `invalidate(rejected_token)`.
   - On successful renewal, encrypts the new token using Fernet and automatically persists it to MongoDB `shopify_connections`.
   - On failure, safely marks the connection as `attention_needed` in MongoDB with the exact error.

2. `app/shopify/client_factory.py`
   - Updated `get_shopify_client_for_store()` to inject store-specific client credentials into `MerchantTokenAuthProvider`, enabling automated background token renewal upon encountering any HTTP 401.

3. `app/schemas/shopify_connection.py`
   - Updated `ShopifyInstallResponse` to include `reconnected: bool = False` and `message: str | None = None`.

4. `app/api/v1/shopify_oauth.py`
   - Updated `initiate_shopify_oauth()` to attempt immediate direct reconnection and live verification using client credentials when called for configured stores.
   - Updated `verify_merchant_connection()` to set `mark_active_on_success=True` so successful verification immediately activates the store.

5. `frontend/src/App.jsx`
   - Updated `handleReconnectShopify()` to check for `res?.reconnected` and immediately trigger `checkConnections()` without opening unnecessary popups when reconnection succeeds directly.

6. `.env`
   - Synchronized `SHOPIFY_ADMIN_ACCESS_TOKEN` with the newly issued valid access token.

---

## 6. Functions and API Endpoints Responsible

| Endpoint / Function | Path / Module | Role |
| :--- | :--- | :--- |
| `GET /api/v1/agent/shopify/test` | `app/api/v1/routes.py:test_shopify` | Tests live Shopify GraphQL access; raised 502 when token returned 401. |
| `POST /api/v1/shopify/connections/{shop_domain}/verify` | `app/api/v1/shopify_oauth.py:verify_merchant_connection` | Verifies store identity, counts products, and marks connection active. |
| `POST /api/v1/shopify/oauth/authorize` | `app/api/v1/shopify_oauth.py:initiate_shopify_oauth` | Initiates OAuth reconnection flow or executes direct client credentials renewal. |
| `get_shopify_client_for_store` | `app/shopify/client_factory.py` | Resolves store connection, decrypts access token, and instantiates `ShopifyClient`. |
| `invalidate` | `app/shopify/auth.py:MerchantTokenAuthProvider` | Invalidates expired token on 401 and auto-renews via Shopify OAuth endpoint. |
| `verify_store_connection` | `app/services/store_verification.py` | Queries Shopify Admin GraphQL (`VerifyShopAndCatalog`), counts products, and updates MongoDB. |

---

## 7. MongoDB Database and Collection Details

- **Database Name**: `shopify_agent_platform`
- **Host**: MongoDB Atlas Cluster (`cluster0.syjihpr.mongodb.net`)
- **Key Collections**:
  1. `shopify_connections`: Stores per-application merchant connections, store domain, encrypted access tokens, scopes, status, and verification metadata.
  2. `connected_applications`: Stores registered external applications, their allowed permissions (`catalog:read`, `audit:read`, etc.), and application status.
  3. `application_credentials`: Stores hashed API keys (`key_id`, `key_hash`, `status`). Active key ID: `402bc3ce2649d0a1`.
  4. `product_audits`: Stores product catalog readiness audit reports.
  5. `description_proposals`: Stores merchant product improvement proposals.
  6. `agent_conversations` & `agent_messages`: Stores chat history and task plans.

---

## 8. Where Shopify Store Data Is Stored

The store connection is stored in the `shopify_connections` collection in MongoDB Atlas:
- `application_id`: `app_fe133542b00d41e29b5eec11f64e75db`
- `shop_domain`: `greenroot-vaezy4pd.myshopify.com`
- `shop_name`: `GreenRoot`
- `canonical_domain`: `greenroot-vaezy4pd.myshopify.com`
- `status`: `active`
- `is_active_store`: `true`
- `verification_status`: `verified`
- `product_count`: `61`
- `has_more_products`: `false`
- `scopes`: `["read_analytics", "read_locations", "write_customers", "write_discounts", "write_inventory", "write_merchant_managed_fulfillment_orders", "write_metaobject_definitions", "write_metaobjects", "write_orders", "write_price_rules", "write_products"]`
- `encrypted_access_token`: Fernet ciphertext string (starts with `gAAAAAB...`)

---

## 9. How Shopify Tokens Are Encrypted and Retrieved

1. **Encryption Mechanism**:
   - Standard cryptography symmetric encryption via `cryptography.fernet.Fernet`.
   - Encryption key is read from `settings.SHOPIFY_TOKEN_ENCRYPTION_KEY` in `.env`.
   - The key is a 32-byte URL-safe base64-encoded key (`8v-0E4W3ESL8fyEYzDd-dLYyV8lZioV1eVVAtQ6uhBI=`).
2. **Storage**:
   - Plaintext tokens are NEVER stored in MongoDB.
   - When a token is issued by Shopify, `encrypt_token(plain_token)` encrypts it into a Fernet ciphertext token.
   - The ciphertext is stored in `shopify_connections.encrypted_access_token`.
3. **Retrieval**:
   - When a request arrives, `get_shopify_client_for_store(app_id, shop_domain)` fetches the connection document.
   - `decrypt_token(encrypted_token)` decrypts the ciphertext in backend memory only.
   - Plaintext tokens are never logged or exposed in API responses.

---

## 10. Why HTTP 401 Happened

```
Frontend Request
  │
  ▼
GET /api/v1/agent/shopify/test (Header: X-Shop-Domain: greenroot-vaezy4pd.myshopify.com)
  │
  ▼
routes.py: test_shopify()
  │
  ▼
client_factory.py: get_shopify_client_for_store()
  │  ├─ Fetches connection from MongoDB (shopify_connections)
  │  ├─ Decrypts encrypted_access_token (shpat_REDACTED)
  │  └─ Instantiates ShopifyClient with MerchantTokenAuthProvider
  │
  ▼
client.py: test_connection() -> client.graphql(query)
  │
  ▼
POST https://greenroot-vaezy4pd.myshopify.com/admin/api/2026-07/graphql.json
Header: X-Shop-Domain: greenroot-vaezy4pd.myshopify.com
Header: X-Shopify-Access-Token: shpat_REDACTED
  │
  ▼
Shopify Admin API Response: HTTP 401 Unauthorized
{"errors":"[API] Invalid API key or access token (unrecognized login or wrong password)"}
  │
  ▼
client.py: calls self.auth.invalidate() -> MerchantTokenAuthProvider: NO-OP
client.py: retries with same expired token -> HTTP 401 again
client.py: raises RuntimeError("Shopify API HTTP 401.")
  │
  ▼
routes.py: catches RuntimeError, raises HTTPException(status_code=502, detail="Shopify API HTTP 401.")
  │
  ▼
Frontend: receives 502 Bad Gateway
Displays: "The connected Shopify store greenroot-vaezy4pd.myshopify.com requires authorization. Shopify API HTTP 401."
Sets product count to 0.
```

---

## 11. Changes Implemented

1. **Auto-Renewing `MerchantTokenAuthProvider`**:
   - Enhanced `MerchantTokenAuthProvider` in `app/shopify/auth.py` with asynchronous token exchange logic using Shopify's client credentials endpoint (`/admin/oauth/access_token`).
   - When an HTTP 401 is encountered, `invalidate()` automatically acquires a new token, encrypts it with Fernet, and updates MongoDB.
2. **Credential Propagation in Client Factory**:
   - `app/shopify/client_factory.py` now extracts store credentials and passes them to `MerchantTokenAuthProvider`.
3. **Store Verification Activation**:
   - `app/api/v1/shopify_oauth.py` line 630 now specifies `mark_active_on_success=True`, ensuring verified connections immediately transition to `active` with `is_active_store: True`.
4. **Instant Reconnect Action**:
   - `app/api/v1/shopify_oauth.py` `/oauth/authorize` checks for valid client credentials and immediately refreshes and verifies the store, returning `reconnected: True`.
   - `frontend/src/App.jsx` handles `reconnected: True` by refreshing the status cleanly.

---

## 12. OAuth Reconnection Process

For stores requiring OAuth reconnection:
1. Merchant clicks **Reconnect Store** in the UI.
2. If client credentials are configured for the store (like GreenRoot), the backend performs an immediate token exchange with Shopify, encrypts the new token, verifies the connection, and clears the banner without requiring manual browser redirects.
3. If the store requires manual merchant consent, the backend generates a signed, anti-CSRF state token and returns an official Shopify OAuth authorization URL (`https://{shop}/admin/oauth/authorize?...`).
4. The merchant approves permissions in Shopify Admin.
5. Shopify redirects to `shopify_oauth_callback`, which verifies HMAC, exchanges the authorization code for a permanent access token, encrypts it, verifies live data, and redirects back to the frontend.

---

## 13. Manual Steps Required From You

**None.**
The GreenRoot store is completely reconnected and verified. The backend token was successfully regenerated, encrypted, stored in MongoDB, and verified against Shopify's live Admin GraphQL API.

If you ever rotate the Shopify Client Secret in the Shopify Partner / Dev Dashboard:
1. Update `SHOPIFY_CLIENT_SECRET` in `.env`.
2. Click **Verify Connection** or **Reconnect Store** in the UI.

---

## 14. Verification Results

### A. Health & Connection Checks
- `GET /api/v1/agent/health`: `HTTP 200 OK` (`{"status": "running", "mongodb_connected": true}`)
- `GET /api/v1/shopify/connections`: `HTTP 200 OK` (`count: 1`, `status: "active"`, `is_active_store: true`)
- `GET /api/v1/agent/shopify/test`: `HTTP 200 OK` (`connected: true`, `shop: {"name": "GreenRoot", "myshopifyDomain": "greenroot-vaezy4pd.myshopify.com"}`)
- `POST /api/v1/shopify/connections/greenroot-vaezy4pd.myshopify.com/verify`: `HTTP 200 OK` (`verified: true`, `product_count: 61`)

### B. Live Shopify Product Retrieval
Successfully retrieved live products from GreenRoot:
1. `Grand Duke of Tuscany` (ID: `gid://shopify/Product/15392827637865`)
2. `Golden Money Plant` (ID: `gid://shopify/Product/15392970997865`)
3. `Jade Plant - Small` (ID: `gid://shopify/Product/15392971030633`)
4. `Aloe Vera Plant` (ID: `gid://shopify/Product/15392971128937`)
5. `Areca Palm - Small` (ID: `gid://shopify/Product/15392971161705`)

### C. Live Catalog Audit
- Total Products Scanned: **61**
- Scan Status: **Complete**
- Shopify API Response Status: **HTTP 200**

---

## 15. Before vs After Status

| Item | Before | After |
| :--- | :--- | :--- |
| **Backend Health** | Online (200) | Online (200) |
| **Shopify Connection Test** | HTTP 502 Bad Gateway | **HTTP 200 OK** (`connected: true`) |
| **Shopify API Status** | HTTP 401 Unauthorized | **HTTP 200 OK** |
| **Connection Status in DB** | `attention_needed` / `unverified` | **`active` / `verified`** |
| **Active Store Flag** | `false` | **`true`** |
| **Product Count** | 0 products | **61 products** |
| **Frontend Warning Banner** | Displayed (Attention Needed) | **Dismissed (Healthy / Connected)** |
| **Token Renewal** | None (Static expired token) | **Automated background renewal on 401** |

---

## 16. Remaining Issues

None. All Shopify Admin API calls, store verification, and catalog scanning operations are operational.

---

## 17. Future Prevention Recommendations

1. **Automated Background Refresh**: The enhancement to `MerchantTokenAuthProvider` ensures that whenever Shopify returns an HTTP 401 on an expired token, the client transparently re-authenticates and retries without failing the merchant's request.
2. **Periodic Token Health Checks**: The `/verify` endpoint can be scheduled periodically to confirm store tokens before merchants initiate manual catalog audits.
3. **Secret Rotation Protocol**: Keep `SHOPIFY_CLIENT_SECRET` and `SHOPIFY_TOKEN_ENCRYPTION_KEY` consistent across development and production environments.
