import { useEffect, useRef } from "react";
import { useLoaderData, useFetcher, useRevalidator, useRouteError } from "react-router";
import { boundary } from "@shopify/shopify-app-react-router/server";
import { authenticate } from "../shopify.server";
import {
  PLANS,
  isTestBilling,
  getBillingState,
  subscribeToPlan,
  cancelToFree,
  consumeCredits,
  renewCredits,
} from "../src/services/billing.server";
import PlanCard from "../src/components/billing/PlanCard";
import UsageCard from "../src/components/billing/UsageCard";
import AiUsageTable from "../src/components/ai-usage/AiUsageTable";
import PlanUsageBreakdown from "../src/components/ai-usage/PlanUsageBreakdown";

export const loader = async ({ request }) => {
  const { admin } = await authenticate.admin(request);
  const state = await getBillingState(admin);
  const upgraded = new URL(request.url).searchParams.get("upgraded");
  return { state, plans: Object.values(PLANS), upgraded, test: isTestBilling() };
};

export const action = async ({ request }) => {
  const { admin, session, redirect } = await authenticate.admin(request);
  const form = await request.formData();
  const intent = form.get("intent");

  if (intent === "subscribe") {
    const result = await subscribeToPlan(admin, session.shop, form.get("plan"));
    if (result.error) return { error: result.error };
    return redirect(result.confirmationUrl, { target: "_top" });
  }
  if (intent === "free") return cancelToFree(admin);
  if (intent === "run") return consumeCredits(admin, form.get("kind"));
  if (intent === "renew") return renewCredits(admin);
  return { error: "Unknown action" };
};

export default function Billing() {
  const { state, plans, upgraded, test } = useLoaderData();
  const fetcher = useFetcher();
  const revalidator = useRevalidator();
  const tries = useRef(0);

  const busy = fetcher.state !== "idle";
  const intent = busy ? fetcher.formData?.get("intent") : null;
  const pendingPlan =
    intent === "subscribe" ? fetcher.formData.get("plan") : intent === "free" ? "free" : null;
  const pendingKind =
    intent === "run" ? fetcher.formData.get("kind") : intent === "renew" ? "renew" : null;

  const send = (data) => fetcher.submit(data, { method: "post" });
  const onChoose = (plan) =>
    plan.price === 0 ? send({ intent: "free" }) : send({ intent: "subscribe", plan: plan.key });
  const onRun = (kind) =>
    kind === "renew" ? send({ intent: "renew" }) : send({ intent: "run", kind });

  // After returning from payment, Shopify can take a few seconds. Retry up to 5 times.
  const waiting = Boolean(upgraded) && state.plan.key !== upgraded;
  useEffect(() => {
    if (!waiting || tries.current >= 5) return;
    const t = setTimeout(() => {
      tries.current += 1;
      revalidator.revalidate();
    }, 3000);
    return () => clearTimeout(t);
  }, [waiting, state, revalidator]);

  return (
    <s-page heading="Billing & plans">
      {test && (
        <s-banner tone="warning" heading="Demo mode">
          Shopify test billing. No real payment is made.
        </s-banner>
      )}
      {upgraded && !waiting && (
        <s-banner tone="success" heading="Payment approved">
          You are now on the {state.plan.name} plan.
        </s-banner>
      )}
      {waiting && tries.current < 5 && (
        <s-banner tone="info" heading="Confirming your payment">
          Checking with Shopify...
        </s-banner>
      )}
      {waiting && tries.current >= 5 && (
        <s-banner tone="critical" heading="Payment not confirmed">
          Shopify did not report an active subscription. Choose the plan again and press Approve.
        </s-banner>
      )}
      {fetcher.data?.error && <s-banner tone="critical">{fetcher.data.error}</s-banner>}

      <s-section heading="Plans">
        <s-grid gridTemplateColumns="repeat(auto-fit, minmax(210px, 1fr))" gap="base">
          {plans.map((plan) => (
            <PlanCard
              key={plan.key}
              plan={plan}
              current={plan.key === state.plan.key}
              popular={plan.key === "growth"}
              loading={pendingPlan === plan.key}
              disabled={busy}
              onChoose={() => onChoose(plan)}
            />
          ))}
        </s-grid>
      </s-section>

      <UsageCard
        credits={state.credits}
        disabled={busy}
        pendingKind={pendingKind}
        onRun={onRun}
      />

      <AiUsageTable plans={plans} currentPlanKey={state.plan.key} />
      <PlanUsageBreakdown currentPlanKey={state.plan.key} />
    </s-page>
  );
}

export function ErrorBoundary() {
  return boundary.error(useRouteError());
}

export const headers = (headersArgs) => boundary.headers(headersArgs);