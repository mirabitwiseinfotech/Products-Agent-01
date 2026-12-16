import crypto from "node:crypto";
import { Outlet, useLoaderData, useRouteError } from "react-router";
import { boundary } from "@shopify/shopify-app-react-router/server";
import { AppProvider } from "@shopify/shopify-app-react-router/react";
import { AppProvider as PolarisAppProvider } from "@shopify/polaris";
import enTranslations from "@shopify/polaris/locales/en.json";
import polarisStyles from "@shopify/polaris/build/esm/styles.css?url";
export const links = () => [{ rel: "stylesheet", href: polarisStyles }];
import { authenticate } from "../shopify.server";

async function syncShopifySessionToBackend(request, session) {
  const apiSecret = process.env.SHOPIFY_API_SECRET || "";
  if (!session?.shop || !session?.accessToken || !apiSecret) {
    console.warn("[shopify-session-sync] skipped: missing session or app secret", {
      hasShop: Boolean(session?.shop),
      hasToken: Boolean(session?.accessToken),
      hasSecret: Boolean(apiSecret),
    });
    return;
  }

  const url = new URL(request.url);
  const authHeader = request.headers.get("authorization");
  const idToken = url.searchParams.get("id_token");
  const bearer = authHeader || (idToken ? `Bearer ${idToken}` : "");
  if (!bearer) {
    console.warn("[shopify-session-sync] skipped: missing App Bridge session token", {
      shop: session.shop,
    });
    return;
  }

  const backendBase = (process.env.PYTHON_BACKEND_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
  const backendUrl = new URL(`${backendBase}/api/v1/shopify/session-sync`);
  const isLoopback = ["127.0.0.1", "localhost", "::1"].includes(backendUrl.hostname);
  if (backendUrl.protocol !== "https:" && !isLoopback) {
    console.error("[shopify-session-sync] aborted: insecure non-loopback backend URL", {
      shop: session.shop,
      protocol: backendUrl.protocol,
    });
    return;
  }

  const rawBody = JSON.stringify({
    shop: session.shop,
    access_token: session.accessToken,
    scopes: session.scope || "",
  });
  const timestamp = String(Math.floor(Date.now() / 1000));
  const signature = crypto
    .createHmac("sha256", apiSecret)
    .update(Buffer.from(`${timestamp}.${rawBody}`, "utf8"))
    .digest("hex");

  try {
    const res = await fetch(backendUrl, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: bearer,
        "X-Shopify-Sync-Timestamp": timestamp,
        "X-Shopify-Sync-Signature": signature,
      },
      body: rawBody,
      signal: AbortSignal.timeout(4000),
    });
    if (!res.ok) {
      console.error("[shopify-session-sync] backend rejected sync", {
        shop: session.shop,
        status: res.status,
        error: "backend_rejected_sync",
      });
    }
  } catch (err) {
    console.error("[shopify-session-sync] sync request failed", {
      shop: session.shop,
      error: err?.name || "sync_request_failed",
    });
  }
}

export const loader = async ({ request }) => {
  const { session } = await authenticate.admin(request);
  await syncShopifySessionToBackend(request, session);

  // eslint-disable-next-line no-undef
  return { apiKey: process.env.SHOPIFY_API_KEY || "" };
};

export default function App() {
  const { apiKey } = useLoaderData();

  return (
    <AppProvider apiKey={apiKey}>
      <PolarisAppProvider i18n={enTranslations}>
        <s-app-nav>

          <s-link href="/app">Agent Chat</s-link>
          <s-link href="/app/collections">Collections</s-link>
          <s-link href="/app/billing">Billing</s-link>
          <s-link href="/app/gemini-key">Add own key</s-link>

        </s-app-nav>
        <Outlet />
      </PolarisAppProvider>
    </AppProvider>
  );
}

// Shopify needs React Router to catch some thrown responses, so that their headers are included in the response.
export function ErrorBoundary() {
  return boundary.error(useRouteError());
}

export const headers = (headersArgs) => {
  return boundary.headers(headersArgs);
};
