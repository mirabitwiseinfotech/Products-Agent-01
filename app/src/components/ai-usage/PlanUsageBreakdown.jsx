import { useEffect, useRef, useState } from "react";
import { useFetcher } from "react-router";
import {
  Badge, BlockStack, Banner, InlineStack, Select, Spinner, Text,
} from "@shopify/polaris";
import { ChartPie, Coins, Cpu, Inbox, Info } from "lucide-react";
import DataCardTable from "../common/DataCardTable";
import SectionTitle from "../common/SectionTitle";

const nf = new Intl.NumberFormat("en-US");

const PLAN_LABELS = {
  free: "Free",
  starter: "Starter",
  growth: "Growth",
  pro: "Pro",
  unassigned: "Before plan tracking",
};
const planLabel = (key) => PLAN_LABELS[key] || key;

const PLAN_OPTIONS = [
  { label: "All plans", value: "all" },
  { label: "Free", value: "free" },
  { label: "Starter", value: "starter" },
  { label: "Growth", value: "growth" },
  { label: "Pro", value: "pro" },
  { label: "Before plan tracking", value: "unassigned" },
];

const PERIODS = [
  { label: "Today", value: "1" },
  { label: "Last 7 days", value: "7" },
  { label: "Last 30 days", value: "30" },
  { label: "Last 90 days", value: "90" },
];

function timeAgo(iso) {
  if (!iso) return "Never";
  const s = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

export default function PlanUsageBreakdown({ currentPlanKey }) {
  const fetcher = useFetcher();
  const [days, setDays] = useState("30");
  const [plan, setPlan] = useState("all");
  const inFlightRef = useRef(false);
  const pendingRef = useRef(false);
  const loadRef = useRef(null);

  useEffect(() => {
    const load = () => {
      if (inFlightRef.current) {
        pendingRef.current = true;
        return;
      }
      inFlightRef.current = true;
      const qs = new URLSearchParams({
        days,
        tz_offset: String(new Date().getTimezoneOffset()),
      });
      if (plan !== "all") qs.set("plan", plan);
      fetcher.load(`/app/ai-usage-plans?${qs.toString()}`);
    };
    loadRef.current = load;
    load();
    const id = setInterval(() => {
      if (document.visibilityState === "visible") load();
    }, 60000);
    const onVisibility = () => {
      if (document.visibilityState === "visible") load();
    };
    const onUsageUpdated = () => load();
    const onStorage = (e) => {
      if (e.key === "ai_usage_last_updated") load();
    };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("ai-usage-updated", onUsageUpdated);
    window.addEventListener("storage", onStorage);
    return () => {
      clearInterval(id);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("ai-usage-updated", onUsageUpdated);
      window.removeEventListener("storage", onStorage);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [days, plan]);

  useEffect(() => {
    if (fetcher.state === "idle" && inFlightRef.current) {
      inFlightRef.current = false;
      if (pendingRef.current) {
        pendingRef.current = false;
        loadRef.current?.();
      }
    }
  }, [fetcher.state]);

  const data = fetcher.data;
  const loading = !data && fetcher.state !== "idle";
  const byPlan = data?.by_plan || [];
  const rows = data?.rows || [];
  const totals = data?.totals || {};

  const planRows = byPlan.map((p) => [
    <InlineStack gap="200" blockAlign="center" wrap={false}>
      <Text as="span" fontWeight="semibold">{planLabel(p.plan_key)}</Text>
      {p.plan_key === currentPlanKey && <Badge tone="info">Current</Badge>}
    </InlineStack>,
    nf.format(p.requests),
    nf.format(p.answers),
    nf.format(p.total_tokens),
    nf.format(p.avg_tokens_per_answer),
    nf.format(p.credits_used),
    timeAgo(p.last_used),
  ]);

  const totalsRow = [
    "Total",
    nf.format(totals.requests || 0),
    nf.format(totals.answers || 0),
    nf.format(totals.total_tokens || 0),
    "-",
    nf.format(totals.credits_used || 0),
    "-",
  ];

  const detailRows = rows.map((r) => [
    planLabel(r.plan_key),
    r.provider,
    <Badge>{r.model}</Badge>,
    r.credential_source === "merchant" ? "Your key" : "App key",
    nf.format(r.requests),
    nf.format(r.prompt_tokens),
    nf.format(r.completion_tokens),
    nf.format(r.total_tokens),
    nf.format(r.credits_used),
  ]);

  return (
    <BlockStack gap="400">
      <InlineStack align="space-between" blockAlign="center" wrap>
        <SectionTitle icon={ChartPie} title="AI usage by plan" />
        <InlineStack gap="200" blockAlign="center" wrap>
          {loading && <Spinner size="small" accessibilityLabel="Loading usage" />}
          <Select label="Plan" labelInline options={PLAN_OPTIONS} value={plan} onChange={setPlan} />
          <Select label="Period" labelInline options={PERIODS} value={days} onChange={setDays} />
        </InlineStack>
      </InlineStack>

      {data?.error && <Banner tone="warning">{data.error}</Banner>}

      {data && !data.error && (
        <>
          <DataCardTable
            icon={Coins}
            title="Usage by plan"
            resourceName={{ singular: "plan", plural: "plans" }}
            columns={[
              { title: "Plan" },
              { title: "Requests", numeric: true },
              { title: "Answers", numeric: true },
              { title: "Total tokens", numeric: true },
              { title: "Avg tokens per answer", numeric: true },
              { title: "Credits used", numeric: true },
              { title: "Last used" },
            ]}
            rows={planRows}
            totals={totalsRow}
            emptyContent={
              <InlineStack gap="200" blockAlign="center" wrap={false}>
                <Inbox size={18} aria-hidden="true" />
                <Text as="p" tone="subdued">No AI requests recorded for this selection yet.</Text>
              </InlineStack>
            }
          />

          {byPlan.length > 0 && (
            <DataCardTable
              icon={Cpu}
              title="Usage by plan and model"
              resourceName={{ singular: "row", plural: "rows" }}
              columns={[
                { title: "Plan" },
                { title: "Provider" },
                { title: "Model" },
                { title: "Key" },
                { title: "Requests", numeric: true },
                { title: "Prompt tokens", numeric: true },
                { title: "Completion tokens", numeric: true },
                { title: "Total tokens", numeric: true },
                { title: "Credits", numeric: true },
              ]}
              rows={detailRows}
              emptyContent={null}
              delay={80}
            />
          )}

          <InlineStack gap="200" blockAlign="start" wrap={false}>
            <Info size={16} aria-hidden="true" />
            <Text as="p" tone="subdued" variant="bodySm">
              Each AI request is saved with the plan that was active when it was made. Requests from before plan
              tracking started appear as "Before plan tracking". Requests that use your own Gemini key use no credits.
            </Text>
          </InlineStack>
        </>
      )}
    </BlockStack>
  );
}