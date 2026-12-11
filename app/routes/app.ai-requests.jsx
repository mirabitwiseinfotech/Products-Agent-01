import { authenticate } from "../shopify.server";
import { getBillingState } from "../src/services/billing.server";
import { BYO_GEMINI_PLAN_KEYS } from "../src/services/billingplans";

export const loader = async ({ request }) => {
  const { admin, session } = await authenticate.admin(request);
  const url = new URL(request.url);
  let ownKey = false;
  try {
    ownKey = BYO_GEMINI_PLAN_KEYS.includes((await getBillingState(admin)).plan.key);
  } catch {
    ownKey = false;
  }
  const base = (process.env.PYTHON_BACKEND_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

  const get = async (path, page) => {
    const qs = new URLSearchParams({
      days: String(Number(url.searchParams.get("days")) || 30),
      tz_offset_minutes: String(Math.trunc(Number(url.searchParams.get("tz_offset")) || 0)),
      own_key: ownKey ? "true" : "false",
      page: String(Number(page) || 1),
    });
    const res = await fetch(`${base}/api/v1/ai-usage/${path}?${qs}`, {
      headers: { Accept: "application/json", "X-Shop-Domain": session.shop },
      signal: AbortSignal.timeout(20000),
    });
    if (!res.ok) throw new Error(`status ${res.status}`);
    return res.json();
  };

  const only = url.searchParams.get("only");

  try {
    const [requests, calls] = await Promise.all([
      only === "calls" ? Promise.resolve(null) : get("requests", url.searchParams.get("request_page")),
      only === "requests" ? Promise.resolve(null) : get("calls", url.searchParams.get("call_page")),
    ]);
    return Response.json({ requests, calls });
  } catch (err) {
    console.error("[ai-requests]", err.message);
    return Response.json({ error: "Could not load request usage. Please try again." });
  }
};
