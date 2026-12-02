# Billing: what is built and where

Billing uses the Shopify Billing API (`appSubscriptionCreate`). Shopify charges the merchant automatically every 30 days after one approval. The Python backend is **not** involved.

"Server side" below means the Shopify app's own server code (React Router loader/action), not `python-backend`.

## Server side (runs on the app server)

| File | What it does |
| --- | --- |
| `app/src/services/billing.server.js` | All billing logic. Defines the plans and credit costs (normal answer = 8, search adds 14). Creates the subscription and builds the return URL. Cancels back to Free. Reads the real subscription from Shopify and syncs the credit record. Deducts and renews credits. Credits are stored in an app metafield on the app installation. |
| `app/routes/app.billing.jsx` (`loader`, `action`) | Loader checks the real subscription on every visit. Action handles `subscribe`, `free`, `run` and `renew`, and sends the merchant to Shopify's approval page. |
| `app/routes/webhooks.app.subscriptions_update.jsx` | Receives `app_subscriptions/update`. Re-checks the subscription, so renewals and cancellations reset credits. |
| `shopify.app.toml` | Registers the `app_subscriptions/update` webhook. |
| `.env` | `BILLING_TEST` (true = test charges), `SHOPIFY_APP_HANDLE` (`product-growth-agent`, used in the return URL). |

## Frontend (browser, JSX only)

| File | What it does |
| --- | --- |
| `app/routes/app.billing.jsx` (default component) | Billing page. Shows banners, plan grid and usage card. Per-button loading state. After payment it retries up to 5 times until Shopify confirms the plan. |
| `app/src/components/billing/PlanCard.jsx` | One plan card: price, credits, current/popular badge, Choose button. |
| `app/src/components/billing/UsageCard.jsx` | Credits left, percent badge, reset date, demo buttons (run normal / run with search / renew month). |
| `app/routes/app.jsx` | Nav link to `/app/billing`. |

## Payment flow

1. Merchant clicks **Choose plan**. The action calls `appSubscriptionCreate` and redirects to Shopify's approval page.
2. Merchant approves. Shopify returns them to `/app/billing?upgraded=<plan>`.
3. The loader verifies the subscription with Shopify and sets the plan and credits. Credits are never granted just because the page was visited.
4. Shopify renews every 30 days. The webhook and the loader reset credits for the new period.
5. Cancel or failed payment drops the shop to Free (200 credits).

## Requirements and limits

- The app must use **public distribution** in the Dev Dashboard, or Shopify rejects `appSubscriptionCreate`.
- Use `BILLING_TEST=true` on dev stores. Set it to `false` only for real charges.
- Credit deduction is read-then-write, not atomic. Two simultaneous requests can lose one deduction.
- The agent does not spend credits yet. To enable it, call `consumeCredits(admin, "normal")` in the agent route before forwarding to the Python backend.
- For App Store publishing, billing may need to move to Shopify App Pricing.