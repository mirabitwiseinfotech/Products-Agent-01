import { useEffect, useRef, useState } from "react";
import {
  Badge, BlockStack, Banner, InlineGrid, InlineStack, Select, Spinner, Text,
} from "@shopify/polaris";
import {
  Activity, CalendarClock, CircleCheck, Cpu, Hash, Inbox, Info, Layers, MessageCircle, TriangleAlert, Zap,
} from "lucide-react";
import { CREDITS } from "../../services/billingplans";
import DataCardTable from "../common/DataCardTable";
import SectionTitle from "../common/SectionTitle";
import StatTile from "../common/StatTile";
import { fetchUsageJson, getLastUsageEventTime, invalidateUsageCache } from "./usageClient";

const nf = new Intl.NumberFormat("en-US");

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

function Empty({ children }) {
  return (
    <InlineStack gap="200" blockAlign="center" wrap={false}>
      <Inbox size={18} aria-hidden="true" />
      <Text as="p" tone="subdued">{children}</Text>
    </InlineStack>
  );
}

export default function AiUsageTable({ plans = [], currentPlanKey }) {
  const [days, setDays] = useState("30");
  const [state, setState] = useState({ data: null, loading: true });
  const lastLoadedAtRef = useRef(0);

  useEffect(() => {
    let cancelled = false;
    const qs = new URLSearchParams({
      days,
      tz_offset: String(new Date().getTimezoneOffset()),
    });
    const url = `/app/ai-usage?${qs.toString()}`;

    const run = async (force = false) => {
      setState((prev) => ({ ...prev, loading: true }));
      try {
        const result = await fetchUsageJson(url, { force });
        if (!cancelled) {
          lastLoadedAtRef.current = Date.now();
          setState({ data: result, loading: false });
        }
      } catch {
        if (!cancelled) {
          setState((prev) => ({
            data: prev.data || { error: "Could not load AI usage. Please try again." },
            loading: false,
          }));
        }
      }
    };

    run(false);

    const onVisibility = () => {
      if (document.visibilityState === "visible" && getLastUsageEventTime() > lastLoadedAtRef.current) {
        invalidateUsageCache("/app/ai-usage");
        run(true);
      }
    };
    const onUsageUpdated = () => {
      invalidateUsageCache("/app/ai-usage");
      run(true);
    };
    const onStorage = (e) => {
      if (e.key === "ai_usage_last_updated") {
        invalidateUsageCache("/app/ai-usage");
        run(true);
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("ai-usage-updated", onUsageUpdated);
    window.addEventListener("storage", onStorage);
    return () => {
      cancelled = true;
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("ai-usage-updated", onUsageUpdated);
      window.removeEventListener("storage", onStorage);
    };
  }, [days]);

  const data = state.data;
  const loading = state.loading;
  const periodDays = data?.days || Number(days) || 30;
  const answers = data?.answers || 0;
  const creditAnswers = data?.app_key_answers ?? answers;
  const projectedAnswers = Math.round((creditAnswers * 30) / periodDays);
  const projectedCredits = Math.round(((data?.credits_used || 0) * 30) / periodDays);
  const comparePlans = plans.filter((p) => p.key !== "pro");

  const fitRows = comparePlans.map((p) => {
    const included = p.credits ?? p.includedCredits ?? 0;
    const fits = projectedCredits <= included;
    return [
      <InlineStack gap="200" blockAlign="center" wrap={false}>
        <Text as="span" fontWeight="semibold">{p.name}</Text>
        {p.key === currentPlanKey && <Badge tone="info">Current</Badge>}
      </InlineStack>,
      p.price ? `$${p.price} / month` : "$0 / month",
      nf.format(included),
      nf.format(Math.floor(included / CREDITS.answer)),
      `${nf.format(projectedCredits)} credits (${nf.format(projectedAnswers)} answers)`,
      <InlineStack gap="100" blockAlign="center" wrap={false}>
        {fits ? <CircleCheck size={14} aria-hidden="true" /> : <TriangleAlert size={14} aria-hidden="true" />}
        <Badge tone={fits ? "success" : "critical"}>{fits ? "Fits" : "Over limit"}</Badge>
      </InlineStack>,
    ];
  });

  const usageRows = (data?.rows || []).map((r) => [
    r.provider,
    <Badge>{r.model}</Badge>,
    r.key_source === "merchant" ? "Your key" : "App key",
    nf.format(r.requests),
    nf.format(r.prompt_tokens),
    nf.format(r.completion_tokens),
    nf.format(r.total_tokens),
    timeAgo(r.last_used),
  ]);

  return (
    <BlockStack gap="400">
      <InlineStack align="space-between" blockAlign="center" wrap>
        <SectionTitle icon={Activity} title="AI usage and plan fit" />
        <InlineStack gap="200" blockAlign="center">
          {loading && <Spinner size="small" accessibilityLabel="Loading usage" />}
          <Select label="Period" labelInline options={PERIODS} value={days} onChange={setDays} />
        </InlineStack>
      </InlineStack>

      {data?.error && <Banner tone="warning">{data.error}</Banner>}

      {data && !data.error && (
        <>
          <InlineGrid columns={{ xs: 1, sm: 2, lg: 4 }} gap="400">
            <StatTile icon={MessageCircle} tone="info" label="AI answers" value={nf.format(answers)} delay={0} />
            <StatTile icon={Zap} tone="success" label="Total tokens" value={nf.format(data.total_tokens || 0)} delay={60} />
            <StatTile icon={Hash} tone="magic" label="Avg tokens per answer" value={nf.format(data.avg_tokens_per_answer || 0)} delay={120} />
            <StatTile icon={CalendarClock} tone="warning" label="Projected credits / 30 days" value={nf.format(projectedCredits)} delay={180} />
          </InlineGrid>

          {(() => {
            const byFeature = Array.isArray(data.by_feature) ? data.by_feature : [];
            const agentChatTokens = byFeature
              .filter((f) => f.feature === "agent-chat")
              .reduce((s, f) => s + (f.tokens || 0), 0);
            const collectionTokens = byFeature
              .filter((f) => f.feature === "collection-seo")
              .reduce((s, f) => s + (f.tokens || 0), 0);
            const otherTokens = byFeature
              .filter((f) => f.feature !== "agent-chat" && f.feature !== "collection-seo")
              .reduce((s, f) => s + (f.tokens || 0), 0);
            return (
              <Text as="p" variant="bodySm" tone="subdued">
                {`Agent chat: ${nf.format(agentChatTokens)} tokens · Collections: ${nf.format(collectionTokens)} tokens · Other: ${nf.format(otherTokens)} tokens`}
              </Text>
            );
          })()}

          <DataCardTable
            icon={Layers}
            title="Plan comparison"
            resourceName={{ singular: "plan", plural: "plans" }}
            columns={[
              { title: "Plan" },
              { title: "Price" },
              { title: "Included credits", numeric: true },
              { title: "About answers", numeric: true },
              { title: "Your projected use" },
              { title: "Fit" },
            ]}
            rows={fitRows}
            emptyContent={<Empty>No other plans to compare.</Empty>}
          />

          <DataCardTable
            icon={Cpu}
            title="AI calls by model"
            resourceName={{ singular: "model", plural: "models" }}
            columns={[
              { title: "Provider" },
              { title: "Model" },
              { title: "Key" },
              { title: "AI calls", numeric: true },
              { title: "Prompt tokens", numeric: true },
              { title: "Completion tokens", numeric: true },
              { title: "Total tokens", numeric: true },
              { title: "Last used" },
            ]}
            rows={usageRows}
            emptyContent={<Empty>No AI requests recorded in this period yet.</Empty>}
            delay={80}
          />

          <InlineStack gap="200" blockAlign="start" wrap={false}>
            <Info size={16} aria-hidden="true" />
            <Text as="p" tone="subdued" variant="bodySm">
              Projected credits scale the credits recorded in this period to 30 days. Answers are counted from when
              tracking started. Tokens come from the AI provider, or are estimated when the provider does not
              report them.
            </Text>
          </InlineStack>
        </>
      )}
    </BlockStack>
  );
}