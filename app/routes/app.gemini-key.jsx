import { useEffect, useState } from "react";
import { useLoaderData, useFetcher, useRouteError } from "react-router";
import { boundary } from "@shopify/shopify-app-react-router/server";
import { authenticate } from "../shopify.server";
import {
  getGeminiKeyStatus,
  saveGeminiKey,
  removeGeminiKey,
} from "../src/services/geminiKey.server";
import GeminiKeyUsage from "../src/components/gemini-key-usage/GeminiKeyUsage";

export const loader = async ({ request }) => {
  const { admin } = await authenticate.admin(request);
  return { status: await getGeminiKeyStatus(admin) };
};

export const action = async ({ request }) => {
  const { admin } = await authenticate.admin(request);
  const form = await request.formData();
  const intent = form.get("intent");

  if (intent === "save") {
    const result = await saveGeminiKey(admin, form.get("key"));
    if (result.error) return { error: result.error };
    return { ok: true, message: "Gemini key saved. The agent now uses it." };
  }
  if (intent === "remove") {
    const result = await removeGeminiKey(admin);
    if (result.error) return { error: result.error };
    return { ok: true, message: "Key removed. The agent uses the built-in key again." };
  }
  return { error: "Unknown action" };
};

export default function GeminiKey() {
  const { status } = useLoaderData();
  const fetcher = useFetcher();
  const [key, setKey] = useState("");

  const busy = fetcher.state !== "idle";
  const intent = busy ? fetcher.formData?.get("intent") : null;

  useEffect(() => {
    if (fetcher.data?.ok) setKey("");
  }, [fetcher.data]);

  if (!status.allowed) {
    return (
      <s-page heading="Use your own Gemini key">
        <s-banner tone="info" heading="Pro plan feature">
          Using your own Gemini API key is available on the Pro plan ($90 / month). Other plans use
          our built-in key.
        </s-banner>
        {status.hasKey && (
          <s-banner tone="warning">
            Your saved key is paused. The agent uses the built-in key until you are on Pro again.
          </s-banner>
        )}
        <s-section>
          <s-button variant="primary" href="/app/billing">View plans</s-button>
        </s-section>
      </s-page>
    );
  }

  return (
    <s-page heading="Use your own Gemini key">
      {fetcher.data?.error && <s-banner tone="critical">{fetcher.data.error}</s-banner>}
      {fetcher.data?.ok && <s-banner tone="success">{fetcher.data.message}</s-banner>}
      {status.hasKey ? (
        <s-banner tone="success" heading="Your own key is active">
          The agent uses your Gemini key ending in {status.last4}.
        </s-banner>
      ) : (
        <s-banner tone="info" heading="Using the built-in key">
          Add your Gemini API key below to make the agent use your own key.
        </s-banner>
      )}

      <s-section heading="Gemini API key">
        <s-stack gap="base">
          <s-text color="subdued">
            Create a key in Google AI Studio. We check it with Google before saving and store it
            encrypted.
          </s-text>
          <s-password-field
            label="Gemini API key"
            value={key}
            onInput={(e) => setKey(e.currentTarget.value)}
          />
          <s-stack direction="inline" gap="small">
            <s-button
              variant="primary"
              disabled={busy || !key.trim()}
              loading={intent === "save"}
              onClick={() => fetcher.submit({ intent: "save", key }, { method: "post" })}
            >
              {status.hasKey ? "Replace key" : "Save key"}
            </s-button>
            {status.hasKey && (
              <s-button
                tone="critical"
                disabled={busy}
                loading={intent === "remove"}
                onClick={() => fetcher.submit({ intent: "remove" }, { method: "post" })}
              >
                Remove key
              </s-button>
            )}
          </s-stack>
        </s-stack>
      </s-section>
      {status.hasKey && <GeminiKeyUsage />}
    </s-page>
  );
}

export function ErrorBoundary() {
  return boundary.error(useRouteError());
}

export const headers = (headersArgs) => boundary.headers(headersArgs);