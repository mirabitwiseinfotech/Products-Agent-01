import { authenticate } from "../shopify.server";
import { fetchAiUsageTable } from "../src/services/ai-usage/usage.server";

export const loader = async ({ request }) => {
  const { session } = await authenticate.admin(request);
  const url = new URL(request.url);
  const days = Number(url.searchParams.get("days")) || 30;
  const tzOffset = Number(url.searchParams.get("tz_offset")) || 0;
  // Always include historical merchant-key rows so token totals reconcile with AI usage by plan;
  // platform credits remain strictly separated (merchant-key calls carry 0 platform credits).
  return Response.json(await fetchAiUsageTable(session.shop, days, true, tzOffset));
};