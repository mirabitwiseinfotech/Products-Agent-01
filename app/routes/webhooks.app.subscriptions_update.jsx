import { authenticate } from "../shopify.server";
import { getBillingState } from "../src/services/billing.server";

export const action = async ({ request }) => {
  const { admin, topic, shop } = await authenticate.webhook(request);
  console.log(`Received ${topic} webhook for ${shop}`);
  // Re-reads the real subscription and resets credits on renewal / cancel
  if (admin) await getBillingState(admin);
  return new Response();
};