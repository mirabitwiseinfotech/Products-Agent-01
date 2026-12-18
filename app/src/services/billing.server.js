export const PLANS = {
  free:    { key: "free",    name: "Free",    price: 0,  credits: 200,   support: null },
  starter: { key: "starter", name: "Starter", price: 40, credits: 10000, support: "Email support" },
  growth:  { key: "growth",  name: "Growth",  price: 60, credits: 18000, support: "Priority support" },
  pro:     { key: "pro",     name: "Pro",     price: 90, credits: 30000, support: "Priority support" },
};

export const COST = { normal: 8, search: 14 };
export const isTestBilling = () => process.env.BILLING_TEST !== "false";

const STATE_QUERY = `#graphql
  query BillingState {
    currentAppInstallation {
      id
      activeSubscriptions { id name status test currentPeriodEnd }
      metafield(namespace: "$app", key: "credits") { value }
    }
  }`;

const SAVE_MUTATION = `#graphql
  mutation SaveCredits($metafields: [MetafieldsSetInput!]!) {
    metafieldsSet(metafields: $metafields) {
      userErrors { field message }
    }
  }`;

const CREATE_MUTATION = `#graphql
  mutation CreateSubscription($name: String!, $returnUrl: URL!, $test: Boolean!, $amount: Decimal!) {
    appSubscriptionCreate(
      name: $name
      returnUrl: $returnUrl
      test: $test
      replacementBehavior: APPLY_IMMEDIATELY
      lineItems: [{
        plan: {
          appRecurringPricingDetails: {
            price: { amount: $amount, currencyCode: USD }
            interval: EVERY_30_DAYS
          }
        }
      }]
    ) {
      confirmationUrl
      userErrors { field message }
    }
  }`;

const CANCEL_MUTATION = `#graphql
  mutation CancelSubscription($id: ID!) {
    appSubscriptionCancel(id: $id, prorate: true) {
      userErrors { field message }
    }
  }`;

async function saveRecord(admin, installationId, record) {
  const res = await admin.graphql(SAVE_MUTATION, {
    variables: {
      metafields: [{
        ownerId: installationId,
        namespace: "$app",
        key: "credits",
        type: "json",
        value: JSON.stringify(record),
      }],
    },
  });
  const { data } = await res.json();
  const errors = data?.metafieldsSet?.userErrors || [];
  if (errors.length) console.error("Credits save failed:", errors);
}

// Reads the real Shopify subscription and keeps the credit record in sync with it.
async function loadState(admin) {
  const res = await admin.graphql(STATE_QUERY);
  const { data } = await res.json();
  const inst = data.currentAppInstallation;
  if (process.env.DEBUG_BILLING) console.log("[billing] subscriptions:", JSON.stringify(inst.activeSubscriptions));

  const sub = inst.activeSubscriptions.find((s) => s.status === "ACTIVE") || null;
  const plan = (sub && Object.values(PLANS).find((p) => p.name === sub.name)) || PLANS.free;

  let record = null;
  try {
    record = inst.metafield?.value ? JSON.parse(inst.metafield.value) : null;
  } catch {
    record = null;
  }

  const subId = sub?.id ?? null;
  const periodEnd = sub?.currentPeriodEnd ?? null;
  const stale =
    !record ||
    record.plan !== plan.key ||
    record.subscriptionId !== subId ||
    (sub
      ? record.periodEnd !== periodEnd
      : Date.now() > new Date(record.periodEnd).getTime());

  if (stale) {
    // Plan change inside a running paid cycle: keep the old cycle window so used credits carry over.
    let effectiveEnd = null;
    if (record && record.subscriptionId !== subId && (record.subscriptionId || record.effectiveEnd)) {
      const prevEnd = new Date(record.effectiveEnd || record.periodEnd).getTime();
      if (Number.isFinite(prevEnd) && prevEnd > Date.now()) effectiveEnd = new Date(prevEnd).toISOString();
    }
    record = {
      plan: plan.key,
      subscriptionId: subId,
      remaining: plan.credits,
      periodEnd: periodEnd ?? new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString(),
      ...(effectiveEnd ? { effectiveEnd } : {}),
    };
    await saveRecord(admin, inst.id, record);
  }
  return { installationId: inst.id, sub, plan, record };
}

function toView({ sub, plan, record }) {
  return {
    plan,
    subscription: sub ? { id: sub.id, test: sub.test, currentPeriodEnd: sub.currentPeriodEnd } : null,
    credits: { remaining: record.remaining, total: plan.credits, periodEnd: record.effectiveEnd || record.periodEnd },
  };
}

// Display only: credits the Python backend recorded for platform-key AI usage this period.
const usageCache = new Map();
const inFlightCredits = new Map();

async function recordedPlatformCredits(admin, installationId, periodEnd, planKey) {
  const hit = usageCache.get(installationId);
  if (hit && Date.now() - hit.at < 15000) return hit.used;
  try {
    const shopRes = await admin.graphql("{ shop { myshopifyDomain } }");
    const shop = (await shopRes.json()).data?.shop?.myshopifyDomain;
    if (!shop) return null;
    const base = (process.env.PYTHON_BACKEND_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
    const start = new Date(periodEnd).getTime() - 30 * 24 * 60 * 60 * 1000;
    const since = new Date(start).toISOString();
    const days = Math.min(31, Math.max(1, Math.ceil((Date.now() - start) / 86400000)));
    const qs = new URLSearchParams({ days: String(days), since });
    const key = `${shop}|${planKey || ""}|${qs.toString()}`;
    if (inFlightCredits.has(key)) {
      return await inFlightCredits.get(key);
    }
    const reqPromise = (async () => {
      try {
        const res = await fetch(`${base}/api/v1/ai-usage/period-credits?${qs.toString()}`, {
          headers: { Accept: "application/json", "X-Shop-Domain": shop },
          signal: AbortSignal.timeout(2500),
        });
        if (!res.ok) return null;
        const used = Number((await res.json()).credits_used);
        if (!Number.isFinite(used)) return null;
        usageCache.set(installationId, { at: Date.now(), used });
        return used;
      } finally {
        inFlightCredits.delete(key);
      }
    })();
    inFlightCredits.set(key, reqPromise);
    return await reqPromise;
  } catch (e) {
    console.error("[billing] recorded usage unavailable:", e.message);
    return null;
  }
}

export async function getBillingState(admin) {
  const state = await loadState(admin);
  const view = toView(state);
  const used = await recordedPlatformCredits(admin, state.installationId, state.record.effectiveEnd || state.record.periodEnd, state.plan.key);
  if (used !== null) {
    view.credits.remaining = Math.max(0, Math.floor(state.plan.credits - used));
  }
  return view;
}

export async function subscribeToPlan(admin, shop, planKey) {
  const plan = PLANS[planKey];
  if (!plan || plan.price === 0) return { error: "Invalid plan" };

  const storeHandle = shop.replace(".myshopify.com", "");
  const appHandle = process.env.SHOPIFY_APP_HANDLE || process.env.SHOPIFY_API_KEY;
  const returnUrl = `https://admin.shopify.com/store/${storeHandle}/apps/${appHandle}/app/billing?upgraded=${plan.key}`;

  const res = await admin.graphql(CREATE_MUTATION, {
    variables: { name: plan.name, returnUrl, test: isTestBilling(), amount: plan.price },
  });
  const { data } = await res.json();
  const result = data.appSubscriptionCreate;
  if (result.userErrors?.length) return { error: result.userErrors[0].message };
  return { confirmationUrl: result.confirmationUrl };
}

export async function cancelToFree(admin) {
  const state = await loadState(admin);
  if (state.sub) {
    const res = await admin.graphql(CANCEL_MUTATION, { variables: { id: state.sub.id } });
    const { data } = await res.json();
    const errors = data.appSubscriptionCancel.userErrors || [];
    if (errors.length) return { error: errors[0].message };
  }
  return { ok: true };
}

// kind: "normal" or "search"
export async function consumeCredits(admin, kind) {
  const state = await loadState(admin);
  const cost = kind === "search" ? COST.normal + COST.search : COST.normal;
  if (state.record.remaining < cost) {
    return { error: "Not enough credits. Upgrade your plan." };
  }
  state.record.remaining -= cost;
  await saveRecord(admin, state.installationId, state.record);
  return { ok: true };
}

export async function renewCredits(admin) {
  const state = await loadState(admin);
  state.record.remaining = state.plan.credits;
  await saveRecord(admin, state.installationId, state.record);
  return { ok: true };
}