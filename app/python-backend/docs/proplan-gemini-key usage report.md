# Pro Plan: "Use Your Own Gemini Key" - Setup, Usage Tracking and Report

Project: product-growth-agent (Shopify app + Python backend)
Date: 2 December 2026
Status: Working. First real usage record verified in the live store.

---

## 1. Summary

- Merchants on the **Pro plan ($90 / month)** can save their own Gemini API key. The agent then uses that key for Gemini calls.
- Merchants on **Free, Starter and Growth** cannot use their own key. Their requests use **your platform Gemini key** and your models.
- Every Gemini call is now saved in MongoDB with **real token counts from Google**, the shop name, the feature, and whether the merchant's key or your key was used.
- The Gemini key page shows a **live dashboard** (requests, tokens, estimated cost, per-feature table) for the Pro merchant's own-key usage.

First real check (2 Dec 2026, chat in the live store):

| Feature | Model | Requests | Prompt tokens | Completion tokens | Total tokens | Estimated cost |
|---|---|---|---|---|---|---|
| agent-chat | gemini-3.5-flash-lite | 1 | 962 | 147 | 1,109 | $0.0002 |

---

## 2. Plans

| Plan | Price | Credits / month | Own Gemini key |
|---|---|---|---|
| Free | $0 | 200 | No (your key) |
| Starter | $40 | 10,000 | No (your key) |
| Growth | $60 | 18,000 | No (your key) |
| Pro | $90 | 30,000 | **Yes** |

Credits are the app's own usage allowance. They are separate from Gemini tokens.

- A normal answer costs **8 credits**. An answer with search costs **22 credits** (8 + 14).
- Credits reset when the billing period renews (every 30 days).
- Tokens are what Google counts. Credits are what your app counts.

---

## 3. How the Pro merchant's own key works (end to end)

1. **Save.** The merchant opens the Gemini key page (Pro only). The key is checked with Google, encrypted (AES-256-GCM) and stored in an app metafield. Only the last 4 characters are shown.
2. **Chat.** The merchant sends a message. The Shopify app's agent-chat proxy decrypts the key and sends it to the Python backend in the `X-Gemini-Api-Key` header, together with `X-Shop-Domain`. This happens only if the plan allows it and a key is saved.
3. **Python backend.** `ByoGeminiKeyMiddleware` keeps the key for this request only. `ShopContextMiddleware` keeps the shop name and the feature (for example `agent-chat`). `install_client_override` makes every `genai.Client` use the merchant key.
4. **Gemini call.** The provider manager tries Gemini first, with the models from your config. The call is made with the merchant's key.
5. **Recording.** After the call, the usage is saved to MongoDB (`ai_usage_records`). Tokens come from Google's `usage_metadata`. `credential_source` is `merchant`.
6. **Dashboard.** The Gemini key page loads usage through a resource route, which asks the backend, which reads MongoDB and groups the records. It refreshes every 60 seconds while the tab is open.

Merchants on other plans send no key header, so their calls use your platform key and are saved with `credential_source = platform`.

---

## 4. What is saved for every AI call

Collection: `ai_usage_records`

| Field | Meaning |
|---|---|
| shop_domain | Which store made the request |
| provider | gemini, groq, ollama or grok |
| model | Model used, for example gemini-3.5-flash-lite |
| credential_source | `merchant` (their key) or `platform` (your key) |
| feature | API area, for example agent-chat |
| prompt_tokens | Input tokens (from Google) |
| completion_tokens | Output tokens, including thinking tokens |
| total_tokens | prompt + completion |
| success / error_category | Whether the call worked, and why not |
| latency_ms | How long the call took |
| created_at | UTC time |

Note: `estimated_cost_usd` in the record uses an old flat rate. The dashboard does not use it. It calculates cost again from the model price table.

---

## 5. How the numbers are calculated

**Tokens**

- Total tokens = prompt tokens + completion tokens
- Completion tokens = Google's total token count - prompt token count (this also counts thinking tokens, which are billed as output)

**Cost of one call**

```
cost = (prompt_tokens x input_price + completion_tokens x output_price) / 1,000,000
```

Prices are in USD per 1 million tokens, from `app/key_usage/pricing.py`.

**Worked example (the real call above)**

The model name matches the generic "flash-lite" row: input $0.10, output $0.40 per 1M tokens.

```
(962 x 0.10 + 147 x 0.40) / 1,000,000
= (96.2 + 58.8) / 1,000,000
= $0.000155   (shown as $0.0002)
```

**Dashboard totals**

- Requests = number of successful Gemini calls with the merchant key in the chosen period
- Total tokens, cost = sums over the table rows (one row per feature + model)
- Failed requests are counted separately and are not included in tokens or cost
- Last used = newest call time

**Important:** the prices are estimates. The model `gemini-3.5-flash-lite` uses the generic flash-lite row. Check Google's pricing page and edit `pricing.py` if the real price is different.

**Formulas planned for the plan-based pages (not built yet)**

- Monthly projection = tokens so far / days passed in the month x days in the month
- Credits used = plan credits - remaining credits
- Quota used % = credits used / plan credits x 100
- Real cost per credit = real Gemini cost / credits consumed
- Margin per plan = plan price - (average real cost per shop x shops on that plan)

---

## 6. What the dashboard shows

On the Gemini key page, under the key card (Pro plan with a saved key only):

- Period selector: last 7, 30 or 90 days
- Four cards: Total tokens, Requests, Estimated cost, Last used
- Table: Feature, Model, Requests, Prompt tokens, Completion tokens, Total tokens, Last used
- A note that cost is an estimate
- A line showing failed requests, when there are any

The resource route also checks the plan on the server, so other plans cannot read this data.

---

## 7. Files

**New (backend)** - `app/python-backend/app/key_usage/`
- `__init__.py`
- `context.py` (shop + feature context, real token extraction)
- `pricing.py` (price table and cost formula)
- `router.py` (`GET /api/v1/gemini-key/usage`)

**Changed (backend), additions only**
- `app/main.py` (middleware and router registration)
- `app/services/ai_usage_service.py` (new `feature` field; fix for the bug in section 8)
- `app/agent/ai_providers/provider_manager.py` (passes shop, feature, key source and real tokens into the existing usage recording)

**New (frontend)**
- `app/src/gemini-key-usage/usage.server.js`
- `app/src/gemini-key-usage/GeminiKeyUsage.jsx`
- `app/routes/app.gemini-key-usage.jsx`

**Changed (frontend), two lines**
- `app/routes/app.gemini-key.jsx` (one import, one line to show the dashboard)

**Already existing, not changed**
- `app/core/byo_gemini_key.py`, `app/src/services/geminiKey.server.js`, the agent-chat proxy route

**Backups**
- `_key_usage_backup/` in the project root
- `app/services/ai_usage_service.py.bak_20261202_113823`

---

## 8. Bug found and fixed

`record_ai_usage` used `settings.DEFAULT_APPLICATION_ID`, which does not exist. It crashed on every call, and the crash was hidden by `except Exception: pass`. For this reason the usage table was empty before this work. It now uses `getattr(settings, "DEFAULT_APPLICATION_ID", "default")`. Usage before 2 Dec 2026 was never recorded and cannot be recovered.

---

## 9. What happens when limits are reached

**A. Credits run out (for example Pro: 30,000 credits)**

- `consumeCredits` checks the remaining credits before an action. If the remaining credits are less than the cost, it returns "Not enough credits. Upgrade your plan." and the action is blocked.
- Credits reset when the billing period renews.
- Pro is the highest plan, so "Upgrade" has no higher plan to offer.
- The $90 is the price of the plan. It does not buy a fixed number of Gemini tokens. For Pro, Google bills the Gemini tokens to the merchant's own key.
- Open question: should a Pro merchant using their own key still use up credits? This needs a product decision (see section 10).

**B. The merchant's own Google key fails (quota, billing, revoked key)**

- The Gemini call fails and is saved as a failed request.
- The provider manager tries the next option: other Gemini combinations, then Groq, Ollama and Grok, using **your** platform keys.
- The agent can still answer, but with a different model, and at your cost. These calls are saved as `platform`.

---

## 10. Known limits and open items

1. **Cross-merchant cooldown.** A failure with one merchant's key can put Gemini on cooldown for all merchants on your key (the provider manager keeps global health state). Recommended fix: skip the "mark unavailable" calls when a merchant key is in use.
2. **Only agent-chat requests carry the merchant key.** Other routes (catch-all proxy, bulk jobs, reports) and background threads may use your platform key. To be checked.
3. **Pricing table is an estimate** and needs checking against Google's current prices.
4. **Plan name is not saved on records yet.** The Shopify side must send the plan (for example `X-Plan-Key`) so usage can be grouped by plan.
5. **`ownKeyRequests`** limits exist in `billingplans.js` but nothing enforces them.
6. **Two plan lists** exist (`billing.server.js` and `billingplans.js`). They match today but can drift apart.
7. **Not counted:** rule-based answers (no AI call) and image generation (a different provider).
8. **Shop name trust.** The backend trusts the `X-Shop-Domain` header from the Shopify app server. Keep the backend private or add a shared secret.
9. **Failures are hidden** by `except Exception: pass` around the recording call. Adding a log line would make future problems visible.

---

## 11. Next steps

1. Send the plan name with each request and save it on every record.
2. Merchant page for all plans: "AI usage this month" with credits left and tokens used.
3. Owner-only analytics page: usage and margin per plan.
4. Decide whether Pro own-key requests should use credits.
5. Apply the cooldown fix (item 1 above).

---

## 12. Quick checks

Latest records:

```powershell
cd C:\mira_new\product-growth-agent\app\python-backend
.\.venv\Scripts\python.exe -c "from app.db.mongodb import ai_usage_collection as c; [print(d['created_at'], d['credential_source'], d['shop_domain'], d.get('feature'), d['model'], d['prompt_tokens'], d['completion_tokens'], d['success']) for d in c.find().sort('created_at',-1).limit(6)]"
```

Endpoint (use the real shop domain):

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/gemini-key/usage?days=30" -Headers @{"X-Shop-Domain"="your-store.myshopify.com"}
```

Independent proof: Google AI Studio usage for the key should show the same requests.