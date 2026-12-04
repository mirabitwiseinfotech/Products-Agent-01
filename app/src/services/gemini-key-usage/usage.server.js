// Server-side only: asks the Python backend for this shop's own-key usage.
export async function fetchGeminiKeyUsage(shop, days = 30) {
  const base = (process.env.PYTHON_BACKEND_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
  try {
    const res = await fetch(`${base}/api/v1/gemini-key/usage?days=${Number(days) || 30}`, {
      headers: { Accept: "application/json", "X-Shop-Domain": shop },
    });
    if (!res.ok) return { error: `Usage service returned status ${res.status}.` };
    return await res.json();
  } catch {
    return { error: "Could not reach the usage service." };
  }
}
