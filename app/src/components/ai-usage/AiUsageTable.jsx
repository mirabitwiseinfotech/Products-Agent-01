import { useEffect, useState } from "react";
import { useFetcher } from "react-router";
import { CREDITS } from "../../services/billingplans";

const nf = new Intl.NumberFormat("en-US");

function timeAgo(iso) {
  if (!iso) return "Never";
  const s = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

function Stat({ label, value }) {
  return (
    <s-box padding="base" border="base" borderRadius="base">
      <s-text color="subdued">{label}</s-text>
      <s-heading>{value}</s-heading>
    </s-box>
  );
}

export default function AiUsageTable({ plans = [], currentPlanKey }) {
  const fetcher = useFetcher();
  const [days, setDays] = useState("30");

  useEffect(() => {
    const load = () => {
      const tzOffset = new Date().getTimezoneOffset();
      fetcher.load(`/app/ai-usage?days=${days}&tz_offset=${tzOffset}`);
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
  }, [days]);

  const data = fetcher.data;
  const loading = !data && fetcher.state !== "idle";
  const periodDays = data?.days || Number(days) || 30;
  const answers = data?.answers || 0;
  const creditAnswers = data?.app_key_answers ?? answers;
  const projectedAnswers = Math.round((creditAnswers * 30) / periodDays);
  const projectedCredits = projectedAnswers * CREDITS.answer;
  const comparePlans = plans.filter((p) => p.key !== "pro");

  return (
    <s-section heading="AI usage and plan fit">
      <s-stack gap="base">
        <s-select label="Period" value={days} onChange={(e) => setDays(e.currentTarget.value)}>
          <s-option value="1">Today</s-option>
          <s-option value="7">Last 7 days</s-option>
          <s-option value="30">Last 30 days</s-option>
          <s-option value="90">Last 90 days</s-option>
        </s-select>

        {loading && <s-text color="subdued">Loading usage...</s-text>}
        {data?.error && <s-banner tone="warning">{data.error}</s-banner>}

        {data && !data.error && (
          <>
            <s-grid gridTemplateColumns="repeat(auto-fit, minmax(180px, 1fr))" gap="base">
              <Stat label="Answers" value={nf.format(answers)} />
              <Stat label="Total tokens" value={nf.format(data.total_tokens || 0)} />
              <Stat label="Avg tokens per answer" value={nf.format(data.avg_tokens_per_answer || 0)} />
              <Stat label="Projected credits / 30 days" value={nf.format(projectedCredits)} />
            </s-grid>

            <s-table>
              <s-table-header-row>
                <s-table-header>Plan</s-table-header>
                <s-table-header>Price</s-table-header>
                <s-table-header>Included credits</s-table-header>
                <s-table-header>About answers</s-table-header>
                <s-table-header>Your projected use</s-table-header>
                <s-table-header>Fit</s-table-header>
              </s-table-header-row>
              <s-table-body>
                {comparePlans.map((p) => {
                  const included = p.credits ?? p.includedCredits ?? 0;
                  const fits = projectedCredits <= included;
                  return (
                    <s-table-row key={p.key}>
                      <s-table-cell>
                        {p.name} {p.key === currentPlanKey && <s-badge>Current</s-badge>}
                      </s-table-cell>
                      <s-table-cell>{p.price ? `$${p.price} / month` : "$0 / month"}</s-table-cell>
                      <s-table-cell>{nf.format(included)}</s-table-cell>
                      <s-table-cell>{nf.format(Math.floor(included / CREDITS.answer))}</s-table-cell>
                      <s-table-cell>
                        {nf.format(projectedCredits)} credits ({nf.format(projectedAnswers)} answers)
                      </s-table-cell>
                      <s-table-cell>
                        <s-badge tone={fits ? "success" : "critical"}>{fits ? "Fits" : "Over limit"}</s-badge>
                      </s-table-cell>
                    </s-table-row>
                  );
                })}
              </s-table-body>
            </s-table>

            {data.rows.length === 0 ? (
              <s-text color="subdued">No AI requests recorded in this period yet.</s-text>
            ) : (
              <s-table>
                <s-table-header-row>
                  <s-table-header>Provider</s-table-header>
                  <s-table-header>Model</s-table-header>
                  <s-table-header>Key</s-table-header>
                  <s-table-header>Requests</s-table-header>
                  <s-table-header>Prompt tokens</s-table-header>
                  <s-table-header>Completion tokens</s-table-header>
                  <s-table-header>Total tokens</s-table-header>
                  <s-table-header>Last used</s-table-header>
                </s-table-header-row>
                <s-table-body>
                  {data.rows.map((r) => (
                    <s-table-row key={`${r.provider}-${r.model}-${r.key_source}`}>
                      <s-table-cell>{r.provider}</s-table-cell>
                      <s-table-cell><s-badge>{r.model}</s-badge></s-table-cell>
                      <s-table-cell>{r.key_source === "merchant" ? "Your key" : "App key"}</s-table-cell>
                      <s-table-cell>{nf.format(r.requests)}</s-table-cell>
                      <s-table-cell>{nf.format(r.prompt_tokens)}</s-table-cell>
                      <s-table-cell>{nf.format(r.completion_tokens)}</s-table-cell>
                      <s-table-cell>{nf.format(r.total_tokens)}</s-table-cell>
                      <s-table-cell>{timeAgo(r.last_used)}</s-table-cell>
                    </s-table-row>
                  ))}
                </s-table-body>
              </s-table>
            )}

            <s-text color="subdued">
              Projected credits assume each answer uses {CREDITS.answer} credits. Answers are counted from when tracking
              started. Tokens come from the AI provider, or are estimated when the provider does not report them.
            </s-text>
          </>
        )}
      </s-stack>
    </s-section>
  );
}