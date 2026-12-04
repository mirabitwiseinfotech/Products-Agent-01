import { authenticate } from "../shopify.server";
import { fetchAiUsageByPlan } from "../src/services/ai-usage/planUsage.server";

const ALLOWED = new Set(["free", "starter", "growth", "pro", "unassigned"]);

export const loader = async ({ request }) => {
  const { session } = await authenticate.admin(request);
  const url = new URL(request.url);
  const days = Number(url.searchParams.get("days")) || 30;
  const plan = (url.searchParams.get("plan") || "").toLowerCase();
  const tzOffset = Number(url.searchParams.get("tz_offset")) || 0;
  return Response.json(await fetchAiUsageByPlan(session.shop, days, ALLOWED.has(plan) ? plan : null, tzOffset));
};