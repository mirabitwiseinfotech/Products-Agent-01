import { getBillingState } from "./billing.server";

// Tells the Python agent which billing plan this shop is on, so each AI request
// is saved under the plan that was active at that moment.
// Cached briefly so polling requests do not ask Shopify every time.
const TTL_MS = 15000;
const cache = new Map();

export async function getAgentPlanHeaders(admin, shop) {
  const key = shop || "unknown";
  const hit = cache.get(key);
  if (hit && Date.now() - hit.at < TTL_MS) return hit.headers;
  try {
    const state = await getBillingState(admin);
    const headers = {
      "X-Plan-Key": String(state.plan.key),
      "X-Plan-Credits": String(state.plan.credits),
      "X-Period-End": String(state.credits.periodEnd),
    };
    cache.set(key, { at: Date.now(), headers });
    return headers;
  } catch (err) {
    console.error("[plan] could not read the billing plan, usage will be unassigned:", err.message);
    return {};
  }
}