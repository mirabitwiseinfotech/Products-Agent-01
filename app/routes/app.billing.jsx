import { useEffect, useRef } from "react";
import { useLoaderData, useFetcher, useRevalidator, useRouteError } from "react-router";
import { boundary } from "@shopify/shopify-app-react-router/server";
import { Banner, BlockStack, InlineGrid, Page } from "@shopify/polaris";
import { Layers } from "lucide-react";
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
import PlanHero from "../src/components/billing/PlanHero";
import UsageCard from "../src/components/billing/UsageCard";
import SectionTitle from "../src/components/common/SectionTitle";
import AiUsageTable from "../src/components/ai-usage/AiUsageTable";
import PlanUsageBreakdown from "../src/components/ai-usage/PlanUsageBreakdown";
import RequestUsageTables from "../src/components/ai-usage/RequestUsageTables";
import LegalFooter from "../src/components/billing/LegalFooter";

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

  const activePlan = { ...state.plan, ...(plans.find((p) => p.key === state.plan.key) || {}) };

  return (
    <Page title="Billing & plans">
      <BlockStack gap="400">
        {test && (
          <Banner tone="warning" title="Demo mode">
            Shopify test billing. No real payment is made.
          </Banner>
        )}
        {upgraded && !waiting && (
          <Banner tone="success" title="Payment approved">
            You are now on the {state.plan.name} plan.
          </Banner>
        )}
        {waiting && tries.current < 5 && (
          <Banner tone="info" title="Confirming your payment">
            Checking with Shopify...
          </Banner>
        )}
        {waiting && tries.current >= 5 && (
          <Banner tone="critical" title="Payment not confirmed">
            Shopify did not report an active subscription. Choose the plan again and press Approve.
          </Banner>
        )}
        {fetcher.data?.error && <Banner tone="critical">{fetcher.data.error}</Banner>}

        <PlanHero plan={activePlan} credits={state.credits} />

        <SectionTitle icon={Layers} title="Choose your plan" />
        <InlineGrid columns={{ xs: 1, sm: 2, lg: 4 }} gap="400">
          {plans.map((plan, i) => (
            <PlanCard
              key={plan.key}
              plan={plan}
              current={plan.key === state.plan.key}
              popular={plan.key === "growth"}
              loading={pendingPlan === plan.key}
              disabled={busy}
              delay={i * 70}
              onChoose={() => onChoose(plan)}
            />
          ))}
        </InlineGrid>

        <UsageCard
          credits={state.credits}
          disabled={busy}
          pendingKind={pendingKind}
          onRun={onRun}
        />

        <AiUsageTable plans={plans} currentPlanKey={state.plan.key} />
        <PlanUsageBreakdown currentPlanKey={state.plan.key} />
        <RequestUsageTables />

        <LegalFooter />
      </BlockStack>
    </Page>
  );
}

export function ErrorBoundary() {
  return boundary.error(useRouteError());
}

export const headers = (headersArgs) => boundary.headers(headersArgs);