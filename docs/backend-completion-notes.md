# Backend workflow changes

This patch keeps the existing FastAPI routes and adds the following backend behavior.

## 1. Research-backed proposal preparation

`POST /api/v1/agent/proposals` now:

1. Reads the exact Shopify product.
2. Builds product facts from Shopify.
3. Runs the existing research function.
4. Validates the research against the returned source URLs.
5. Generates a pending proposal using Shopify facts and accepted evidence.
6. Saves the research and evidence report with the proposal.

When Gemini Search grounding is unavailable, the research response remains
`fallback_no_external_research`. The proposal generator then uses conservative,
deterministic copy based only on Shopify product fields. It does not use the
fallback model's unsupported product claims.

## 2. Safe Shopify approval

`POST /api/v1/agent/proposals/{proposal_id}/approve` now uses these states:

- `pending` -> `approving` -> `update_started` -> `approved`
- stale product fields -> `stale`
- uncertain Shopify mutation result -> `verification_required`
- read-back mismatch -> `verification_failed`

The backend records `update_started` **before** sending the Shopify mutation.
If the network call fails after that point, the proposal is never reset to
`pending`, because Shopify may already have applied the update.

After a successful mutation, the backend fetches the product again and compares
all approved fields with the requested values.

The approval service accepts only title, description, product type, tags, and
SEO title/description. Price, SKU, barcode, and inventory are rejected before
any Shopify mutation. The conversation presents each proposal's current
values, proposed values, reasons, evidence, and missing information; each
product remains a separate approve-or-reject decision.

### Read-only reconciliation endpoint

`POST /api/v1/agent/proposals/{proposal_id}/verify`

This endpoint only reads Shopify. It never retries a mutation. It can reconcile
a proposal in `update_started`, `verification_required`, or
`verification_failed` state.

## 3. Confirmation workflow

Improvement tasks are saved as `awaiting_research_permission` before any
research starts. A merchant's explicit Yes starts research; No safely declines
it. The older `awaiting_confirmation` status remains accepted for existing
tasks and clients. Research permission does not update Shopify; each proposal
still requires its own approval through the existing proposal endpoint.

Catalog suggestion tasks persist the selected product IDs, titles, and order
in `selected_products`, including products whose individual suggestion call
failed. A follow-up proposal request reuses that list and does not infer a
replacement selection from successful suggestion results.

Evidence questions read the saved research and validation result. They return
verified facts and source URLs, validation status, uncertain/unsupported
claims, and missing information without triggering another research call.

## 4. Persistent conversation history

`POST /api/v1/agent-chat/message` accepts the existing `message` field and
an optional `conversation_id`.

- Omit `conversation_id` to start a new conversation.
- Reuse the returned `conversation_id` for later messages.
- The planner receives recent messages as context.
- The response includes `conversation_id`.

Read history with:

`GET /api/v1/agent-chat/conversations/{conversation_id}/messages`

The legacy `/api/v1/agent/chat` route is also wired to the orchestrator and
accepts the optional conversation ID.

## 5. Module boundaries

The implementation is split along existing business responsibilities:

- `app/agent/workflows/` handles product selection, merchant decisions,
  active-task replies, evidence responses, next-product processing, and
  planned task execution.
- `app/agent/proposals.py`, `catalog_service.py`, and `research_service.py`
  own proposal lifecycle, catalog operations, and research/evidence services.
- `app/repositories/workflow_state.py` owns persisted task, conversation, and
  message operations; `app/agent/workflows/state.py` owns active task states.
- `app/shopify/access.py` provides the shared configured client, while
  `app/shopify/client.py` owns Shopify API access.
- `app/schemas/agent.py` holds the HTTP request schemas. The two existing API
  router modules retain their paths and response handling.

`app/agent/orchestrator.py`, `task_manager.py`, and `service.py` remain
backward-compatible import surfaces. Existing callers, route contracts, and
MongoDB record formats are unchanged.

## 6. PowerShell verification

Keep Uvicorn running in one terminal. Run these commands in a second terminal:

```powershell
$base = "http://127.0.0.1:8000"
$productId = "15394526330985"

# Start a conversation and request an audit/improvement plan.
$chat = Invoke-RestMethod -Method Post `
    -Uri "$base/api/v1/agent-chat/message" `
    -ContentType "application/json" `
    -Body (@{
        message = "Audit my catalog and find products that need description improvements."
    } | ConvertTo-Json)

$chat | ConvertTo-Json -Depth 20
$conversationId = $chat.conversation_id
$taskId = $chat.task_id

# Read the saved conversation.
Invoke-RestMethod -Method Get `
    -Uri "$base/api/v1/agent-chat/conversations/$conversationId/messages?limit=20" |
    ConvertTo-Json -Depth 15

# Merchant confirms research and proposal preparation.
# This does not update Shopify.
$confirmation = Invoke-RestMethod -Method Post `
    -Uri "$base/api/v1/agent-chat/confirm" `
    -ContentType "application/json" `
    -Body (@{
        task_id = $taskId
        approved = $true
    } | ConvertTo-Json)

$confirmation | ConvertTo-Json -Depth 20
```

Review every returned proposal before approving it. Do not approve a live
product unless the merchant explicitly intends to publish those exact changes.

For a proposal whose approval response reports an uncertain update outcome,
use the new read-only verification endpoint. Do not resend the approval request.

```powershell
$proposalId = "PUT_THE_PROPOSAL_ID_HERE"

Invoke-RestMethod -Method Post `
    -Uri "$base/api/v1/agent/proposals/$proposalId/verify" |
    ConvertTo-Json -Depth 20
```

## 7. Verification performed while preparing this patch

- Python syntax compilation passed for all application modules.
- The approval logic was exercised with mocked MongoDB and Shopify clients:
  - successful mutation plus read-back -> `approved`
  - timeout after simulated Shopify write -> `verification_required`, then
    read-only reconciliation -> `approved`
  - failure before mutation -> safely returns to `pending`
  - stale product -> `stale`
  - rejected proposal -> approval blocked
- The evidence-bounded proposal copy was exercised with deliberately
  unsupported AI suggestions; those unsupported claims were not used.

## 8. Important remaining deployment limitation

The uploaded project currently configures one Shopify store through global
`.env` settings and a module-level `shopify_client`. This patch does not create
a secure multi-merchant Shopify OAuth/session system. Before deploying this
backend for multiple merchants, each request and MongoDB record must be bound
to an authenticated merchant/store context. Do not expose these routes publicly
until that authentication layer is implemented.
