// Server-side only: asks the Python backend for this shop's AI token usage table.
// Fails fast (20s) so the Cloudflare tunnel never hits its 100s limit (524).
export async function fetchAiUsageTable(shop, days = 30, ownKey = false, tzOffsetMinutes = 0) {
  const base = (process.env.PYTHON_BACKEND_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
  const qs = new URLSearchParams({
    days: String(Number(days) || 30),
    own_key: ownKey ? "true" : "false",
    tz_offset_minutes: String(Number.isFinite(Number(tzOffsetMinutes)) ? Math.trunc(Number(tzOffsetMinutes)) : 0),
  });
  try {
    const res = await fetch(`${base}/api/v1/ai-usage/table?${qs.toString()}`, {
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