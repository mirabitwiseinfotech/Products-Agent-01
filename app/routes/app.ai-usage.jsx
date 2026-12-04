import { authenticate } from "../shopify.server";
import { fetchAiUsageTable } from "../src/services/ai-usage/usage.server";
import { getBillingState } from "../src/services/billing.server";
import { BYO_GEMINI_PLAN_KEYS } from "../src/services/billingplans";

export const loader = async ({ request }) => {
  const { admin, session } = await authenticate.admin(request);
  const url = new URL(request.url);
  const days = Number(url.searchParams.get("days")) || 30;
  const tzOffset = Number(url.searchParams.get("tz_offset")) || 0;
  let ownKey = false;
  try {
    ownKey = BYO_GEMINI_PLAN_KEYS.includes((await getBillingState(admin)).plan.key);
  } catch {
    ownKey = false;
  }
  return Response.json(await fetchAiUsageTable(session.shop, days, ownKey, tzOffset));
};