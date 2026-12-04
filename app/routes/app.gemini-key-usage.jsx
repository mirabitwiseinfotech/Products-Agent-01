import { authenticate } from "../shopify.server";
import { getGeminiKeyStatus } from "../src/services/geminiKey.server";
import { fetchGeminiKeyUsage } from "../src/services/gemini-key-usage/usage.server";

export const loader = async ({ request }) => {
  const { admin, session } = await authenticate.admin(request);
  const status = await getGeminiKeyStatus(admin);
  if (!status.allowed) {
    return Response.json({ error: "Available on the Pro plan." }, { status: 403 });
  }
  const days = Number(new URL(request.url).searchParams.get("days")) || 30;
  return Response.json(await fetchGeminiKeyUsage(session.shop, days));
};
