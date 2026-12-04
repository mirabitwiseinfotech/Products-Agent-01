import { useEffect, useState } from "react";
import { useFetcher } from "react-router";

const nf = new Intl.NumberFormat("en-US");
const money = (n) => `$${n < 1 ? n.toFixed(4) : n.toFixed(2)}`;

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

export default function GeminiKeyUsage() {
  const fetcher = useFetcher();
  const [days, setDays] = useState("30");

  useEffect(() => {
    const load = () => fetcher.load(`/app/gemini-key-usage?days=${days}`);
    load();
    const id = setInterval(() => {
      if (document.visibilityState === "visible") load();
    }, 60000);
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [days]);

  const data = fetcher.data;
  const loading = !data && fetcher.state !== "idle";

  return (
    <s-section heading="API key usage & token analytics">
      <s-stack gap="base">
        <s-select label="Period" value={days} onChange={(e) => setDays(e.currentTarget.value)}>
          <s-option value="7">Last 7 days</s-option>
          <s-option value="30">Last 30 days</s-option>
          <s-option value="90">Last 90 days</s-option>
        </s-select>

        {loading && <s-text color="subdued">Loading usage...</s-text>}
        {data?.error && <s-banner tone="warning">{data.error}</s-banner>}

        {data?.totals && (
          <>
            <s-grid gridTemplateColumns="repeat(auto-fit, minmax(180px, 1fr))" gap="base">
              <Stat label="Total tokens" value={nf.format(data.totals.total_tokens)} />
              <Stat label="Requests" value={nf.format(data.totals.requests)} />
              <Stat label="Estimated cost" value={money(data.totals.cost_usd)} />
              <Stat label="Last used" value={timeAgo(data.last_used)} />
            </s-grid>

            {data.totals.failed_requests > 0 && (
              <s-text color="subdued">
                {nf.format(data.totals.failed_requests)} request(s) failed with your key in this period.
              </s-text>
            )}

            {data.rows.length === 0 ? (
              <s-text color="subdued">No requests have used your key in this period yet.</s-text>
            ) : (
              <s-table>
                <s-table-header-row>
                  <s-table-header>Feature</s-table-header>
                  <s-table-header>Model</s-table-header>
                  <s-table-header>Requests</s-table-header>
                  <s-table-header>Prompt tokens</s-table-header>
                  <s-table-header>Completion tokens</s-table-header>
                  <s-table-header>Total tokens</s-table-header>
                  <s-table-header>Last used</s-table-header>
                </s-table-header-row>
                <s-table-body>
                  {data.rows.map((r) => (
                    <s-table-row key={`${r.feature}-${r.model}`}>
                      <s-table-cell>{r.feature}</s-table-cell>
                      <s-table-cell><s-badge>{r.model}</s-badge></s-table-cell>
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
              Token counts come from Google's usage data. Cost is an estimate, so check Google AI Studio for your exact bill.
            </s-text>
          </>
        )}
      </s-stack>
    </s-section>
  );
}
