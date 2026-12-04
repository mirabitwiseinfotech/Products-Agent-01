// Server-side only: asks the Python backend for this shop's AI usage split per plan.
export async function fetchAiUsageByPlan(shop, days = 30, plan = null, tzOffsetMinutes = 0) {
  const base = (process.env.PYTHON_BACKEND_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
  const qs = new URLSearchParams({
    days: String(Number(days) || 30),
    tz_offset_minutes: String(Number.isFinite(Number(tzOffsetMinutes)) ? Math.trunc(Number(tzOffsetMinutes)) : 0),
  });
  if (plan) qs.set("plan", plan);
  try {
    const res = await fetch(`${base}/api/v1/ai-usage/table-by-plan?${qs.toString()}`, {
      headers: { Accept: "application/json", "X-Shop-Domain": shop },
      signal: AbortSignal.timeout(20000),
    });
    if (!res.ok) return { error: `Usage service returned status ${res.status}.` };
    return await res.json();
  } catch (err) {
    if (err && err.name === "TimeoutError") {
      return { error: "The usage service took too long to respond. Please try again." };
    }
    return { error: "Could not reach the usage service." };
  }
}