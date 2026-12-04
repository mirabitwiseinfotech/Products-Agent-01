import { useEffect, useState } from "react";
import { useFetcher } from "react-router";

const nf = new Intl.NumberFormat("en-US");

const PLAN_LABELS = {
  free: "Free",
  starter: "Starter",
  growth: "Growth",
  pro: "Pro",
  unassigned: "Before plan tracking",
};
const planLabel = (key) => PLAN_LABELS[key] || key;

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

  useEffect(() => {
    const load = () => {
      const qs = new URLSearchParams({
        days,
        tz_offset: String(new Date().getTimezoneOffset()),
      });
      if (plan !== "all") qs.set("plan", plan);
      fetcher.load(`/app/ai-usage-plans?${qs.toString()}`);
    };
    load();
    const id = setInterval(() => {
      if (document.visibilityState === "visible") load();
    }, 10000);
    const onUsageUpdated = () => load();
    const onStorage = (e) => {
      if (e.key === "ai_usage_last_updated") load();
    };
    window.addEventListener("ai-usage-updated", onUsageUpdated);
    window.addEventListener("storage", onStorage);
    return () => {
      clearInterval(id);
      window.removeEventListener("ai-usage-updated", onUsageUpdated);
      window.removeEventListener("storage", onStorage);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [days, plan]);

  const data = fetcher.data;
  const loading = !data && fetcher.state !== "idle";
  const byPlan = data?.by_plan || [];
  const rows = data?.rows || [];
  const totals = data?.totals || {};

  return (
    <s-section heading="AI usage by plan">
      <s-stack gap="base">
        <s-grid gridTemplateColumns="repeat(auto-fit, minmax(220px, 1fr))" gap="base">
          <s-select label="Plan" value={plan} onChange={(e) => setPlan(e.currentTarget.value)}>
            <s-option value="all">All plans</s-option>
            <s-option value="free">Free</s-option>
            <s-option value="starter">Starter</s-option>
            <s-option value="growth">Growth</s-option>
            <s-option value="pro">Pro</s-option>
            <s-option value="unassigned">Before plan tracking</s-option>
          </s-select>
          <s-select label="Period" value={days} onChange={(e) => setDays(e.currentTarget.value)}>
            <s-option value="1">Today</s-option>
            <s-option value="7">Last 7 days</s-option>
            <s-option value="30">Last 30 days</s-option>
            <s-option value="90">Last 90 days</s-option>
          </s-select>
        </s-grid>

        {loading && <s-text color="subdued">Loading usage...</s-text>}
        {data?.error && <s-banner tone="warning">{data.error}</s-banner>}

        {data && !data.error && (
          <>
            {byPlan.length === 0 ? (
              <s-text color="subdued">No AI requests recorded for this selection yet.</s-text>
            ) : (
              <>
                <s-table>
                  <s-table-header-row>
                    <s-table-header>Plan</s-table-header>
                    <s-table-header>Requests</s-table-header>
                    <s-table-header>Answers</s-table-header>
                    <s-table-header>Total tokens</s-table-header>
                    <s-table-header>Avg tokens per answer</s-table-header>
                    <s-table-header>Credits used</s-table-header>
                    <s-table-header>Last used</s-table-header>
                  </s-table-header-row>
                  <s-table-body>
                    {byPlan.map((p) => (
                      <s-table-row key={p.plan_key}>
                        <s-table-cell>
                          {planLabel(p.plan_key)} {p.plan_key === currentPlanKey && <s-badge>Current</s-badge>}
                        </s-table-cell>
                        <s-table-cell>{nf.format(p.requests)}</s-table-cell>
                        <s-table-cell>{nf.format(p.answers)}</s-table-cell>
                        <s-table-cell>{nf.format(p.total_tokens)}</s-table-cell>
                        <s-table-cell>{nf.format(p.avg_tokens_per_answer)}</s-table-cell>
                        <s-table-cell>{nf.format(p.credits_used)}</s-table-cell>
                        <s-table-cell>{timeAgo(p.last_used)}</s-table-cell>
                      </s-table-row>
                    ))}
                    <s-table-row>
                      <s-table-cell><s-text type="strong">Total</s-text></s-table-cell>
                      <s-table-cell>{nf.format(totals.requests || 0)}</s-table-cell>
                      <s-table-cell>{nf.format(totals.answers || 0)}</s-table-cell>
                      <s-table-cell>{nf.format(totals.total_tokens || 0)}</s-table-cell>
                      <s-table-cell>-</s-table-cell>
                      <s-table-cell>{nf.format(totals.credits_used || 0)}</s-table-cell>
                      <s-table-cell>-</s-table-cell>
                    </s-table-row>
                  </s-table-body>
                </s-table>

                <s-table>
                  <s-table-header-row>
                    <s-table-header>Plan</s-table-header>
                    <s-table-header>Provider</s-table-header>
                    <s-table-header>Model</s-table-header>
                    <s-table-header>Key</s-table-header>
                    <s-table-header>Requests</s-table-header>
                    <s-table-header>Prompt tokens</s-table-header>
                    <s-table-header>Completion tokens</s-table-header>
                    <s-table-header>Total tokens</s-table-header>
                    <s-table-header>Credits</s-table-header>
                  </s-table-header-row>
                  <s-table-body>
                    {rows.map((r) => (
                      <s-table-row key={`${r.plan_key}-${r.provider}-${r.model}-${r.credential_source}`}>
                        <s-table-cell>{planLabel(r.plan_key)}</s-table-cell>
                        <s-table-cell>{r.provider}</s-table-cell>
                        <s-table-cell><s-badge>{r.model}</s-badge></s-table-cell>
                        <s-table-cell>{r.credential_source === "merchant" ? "Your key" : "App key"}</s-table-cell>
                        <s-table-cell>{nf.format(r.requests)}</s-table-cell>
                        <s-table-cell>{nf.format(r.prompt_tokens)}</s-table-cell>
                        <s-table-cell>{nf.format(r.completion_tokens)}</s-table-cell>
                        <s-table-cell>{nf.format(r.total_tokens)}</s-table-cell>
                        <s-table-cell>{nf.format(r.credits_used)}</s-table-cell>
                      </s-table-row>
                    ))}
                  </s-table-body>
                </s-table>
              </>
            )}
            <s-text color="subdued">
              Each AI request is saved with the plan that was active when it was made. Requests from before plan
              tracking started appear as "Before plan tracking". Requests that use your own Gemini key use no credits.
            </s-text>
          </>
        )}
      </s-stack>
    </s-section>
  );
}