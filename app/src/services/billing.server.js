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
  console.log("[billing] subscriptions:", JSON.stringify(inst.activeSubscriptions));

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
    record = {
      plan: plan.key,
      subscriptionId: subId,
      remaining: plan.credits,
      periodEnd: periodEnd ?? new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString(),
    };
    await saveRecord(admin, inst.id, record);
  }
  return { installationId: inst.id, sub, plan, record };
}

function toView({ sub, plan, record }) {
  return {
    plan,
    subscription: sub ? { id: sub.id, test: sub.test, currentPeriodEnd: sub.currentPeriodEnd } : null,
    credits: { remaining: record.remaining, total: plan.credits, periodEnd: record.periodEnd },
  };
}

export async function getBillingState(admin) {
  return toView(await loadState(admin));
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