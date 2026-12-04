import { authenticate } from "../shopify.server";
import { getAgentGeminiHeaders } from "../src/services/geminiKey.server";
import { getAgentPlanHeaders } from "../src/services/planHeaders.server";

// More specific than api.v1.$.jsx, so this handles /api/v1/agent-chat/*.
// Same forwarding as the catch-all, plus the merchant's own Gemini key header
// (Pro plan only, only on POST requests that can call Gemini).

function getBackendBaseUrl() {
  return (process.env.PYTHON_BACKEND_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
}

async function proxyAgentChat(request, params) {
  const { session, admin } = await authenticate.admin(request);
  const t0 = Date.now();
  const splat = params["*"] || "";
  const incomingUrl = new URL(request.url);
  const targetUrl = `${getBackendBaseUrl()}/api/v1/agent-chat/${splat}${incomingUrl.search}`;

  const headers = new Headers();
  headers.set("Accept", request.headers.get("Accept") || "application/json");

  const contentType = request.headers.get("Content-Type");
  if (contentType) headers.set("Content-Type", contentType);

  const authHeader = request.headers.get("Authorization");
  if (authHeader) headers.set("Authorization", authHeader);

  if (session?.shop) headers.set("X-Shop-Domain", session.shop);

  const init = { method: request.method, headers };

  if (!["GET", "HEAD"].includes(request.method.toUpperCase())) {
    const geminiHeaders = await getAgentGeminiHeaders(admin);
    for (const [name, value] of Object.entries(geminiHeaders)) headers.set(name, value);
  const planHeaders = await getAgentPlanHeaders(admin, session?.shop);
  for (const [name, value] of Object.entries(planHeaders)) headers.set(name, value);

    const bodyText = await request.text();
    if (bodyText) init.body = bodyText;
  }

  const startedAt = Date.now();
  init.signal = AbortSignal.timeout(95000); // reply before Cloudflare's 100s limit
  try {
    const backendRes = await fetch(targetUrl, init);
    console.log(`[proxy] ${request.method} ${splat} prework=${startedAt - t0}ms backend=${Date.now() - startedAt}ms`);
    const responseHeaders = new Headers({
      "Content-Type": backendRes.headers.get("content-type") || "application/json",
    });
    const cacheControl = backendRes.headers.get("cache-control");
    if (cacheControl) responseHeaders.set("Cache-Control", cacheControl);
    const contentTypeOptions = backendRes.headers.get("x-content-type-options");
    if (contentTypeOptions) responseHeaders.set("X-Content-Type-Options", contentTypeOptions);

    const body =
      backendRes.status === 204 || backendRes.status === 304
        ? null
        : await backendRes.arrayBuffer();

    return new Response(body, { status: backendRes.status, headers: responseHeaders });
  } catch {
    if (Date.now() - startedAt >= 94000) {
      return Response.json(
        { detail: "The agent is taking longer than expected. It may still be working - check the saved result before trying again.", code: "AGENT_TIMEOUT" },
        { status: 504 },
      );
    }
    return Response.json(
      { detail: "Python backend service is unreachable from the Shopify app server." },
      { status: 502 },
    );
  }
}

export const loader = async ({ request, params }) => proxyAgentChat(request, params);
export const action = async ({ request, params }) => proxyAgentChat(request, params);