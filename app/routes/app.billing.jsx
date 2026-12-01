// Page: /app/billing  (Polaris web components, no CSS, no backend: demo data only)
import { useState } from "react";
import { authenticate } from "../shopify.server";
import { PLANS, CREDITS, getPlan } from "../src/services/billingPlans";

export const loader = async ({ request }) => {
  await authenticate.admin(request);
  return null;
};

const fmt = (n) => n.toLocaleString("en-US");

export default function BillingPage() {
  const [planId, setPlanId] = useState("free");
  const [keyMode, setKeyMode] = useState("our");
  const [usedCredits, setUsedCredits] = useState(0);
  const [usedRequests, setUsedRequests] = useState(0);
  const [pending, setPending] = useState(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [log, setLog] = useState([]);

  const plan = getPlan(planId);
  const own = keyMode === "own";
  const total = own ? plan.ownKeyRequests : plan.credits;
  const used = own ? usedRequests : usedCredits;
  const left = Math.max(0, total - used);
  const leftPct = Math.round((left / total) * 100);
  const meterTone = leftPct < 15 ? "critical" : leftPct < 40 ? "warning" : "success";

  const resetUsage = () => { setUsedCredits(0); setUsedRequests(0); setLog([]); };

  const choose = (p) => {
    setNotice(""); setError("");
    if (p.price === 0) {
      setPlanId(p.id); resetUsage(); setNotice("Switched to the Free plan.");
    } else {
      setPending(p);
    }
  };

  const approve = () => {
    setPlanId(pending.id); resetUsage();
    setNotice(`${pending.name} plan approved (test charge, no real payment).`);
    setPending(null);
  };

  const run = (searches) => {
    setNotice(""); setError("");
    const label = searches ? "Answer with 1 search" : "Normal answer";
    if (own) {
      if (usedRequests + 1 > plan.ownKeyRequests) return setError("Request limit reached. Upgrade your plan.");
      setUsedRequests(usedRequests + 1);
      setLog([`${label}: billed by Google, no credits used`, ...log]);
    } else {
      const cost = CREDITS.answer + searches * CREDITS.search;
      if (usedCredits + cost > plan.credits) return setError("Not enough credits. Upgrade your plan.");
      setUsedCredits(usedCredits + cost);
      setUsedRequests(usedRequests + 1);
      setLog([`${label}: -${cost} credits`, ...log]);
    }
  };

  const renew = () => { resetUsage(); setNotice("Monthly renewal: balance reset."); setError(""); };

  return (
    <s-page heading="Billing & plans">
      <s-banner tone="warning" heading="Demo mode">
        Shopify test billing. No real payment is made.
      </s-banner>
      {notice && <s-banner tone="success">{notice}</s-banner>}
      {error && <s-banner tone="critical">{error}</s-banner>}

      <s-section heading="Whose Gemini key?">
        <s-stack direction="inline" gap="base">
          <s-button variant={own ? "secondary" : "primary"} onClick={() => setKeyMode("our")}>Our key</s-button>
          <s-button variant={own ? "primary" : "secondary"} onClick={() => setKeyMode("own")}>My own key</s-button>
        </s-stack>
        <s-paragraph>
          {own ? "You pay Google directly. Your plan limits the number of requests." : "We pay Google. Your plan gives you monthly credits."}
        </s-paragraph>
      </s-section>

      <s-section heading="Plans">
        <s-grid gridTemplateColumns="repeat(auto-fit, minmax(220px, 1fr))" gap="base">
          {PLANS.map((p) => {
            const current = p.id === planId;
            return (
              <s-box key={p.id} padding="base" border="base" borderRadius="base" background="base">
                <s-stack gap="small">
                  <s-stack direction="inline" gap="small">
                    <s-heading>{p.name}</s-heading>
                    {p.popular && <s-badge tone="info">Most popular</s-badge>}
                    {current && <s-badge tone="success">Current</s-badge>}
                  </s-stack>
                  <s-heading>${p.price} / month</s-heading>
                  <s-text color="subdued">
                    {own ? `Limit: ${fmt(p.ownKeyRequests)} requests` : `${fmt(p.credits)} credits included`}
                  </s-text>
                  <s-unordered-list>
                    {p.features.map((f) => <s-list-item key={f}>{f}</s-list-item>)}
                  </s-unordered-list>
                  <s-button variant={current ? "secondary" : "primary"} disabled={current ? true : undefined} onClick={() => choose(p)}>
                    {current ? "Current plan" : p.price ? `Choose ${p.name}` : "Switch to Free"}
                  </s-button>
                </s-stack>
              </s-box>
            );
          })}
        </s-grid>
      </s-section>

      {pending && (
        <s-section heading="Approve subscription">
          <s-stack gap="base">
            <s-banner tone="info" heading="Simulated Shopify approval (test charge)" />
            <s-text>Plan: {pending.name}</s-text>
            <s-text>Price: ${pending.price}.00 / month</s-text>
            <s-text>Billing: every 30 days</s-text>
            <s-stack direction="inline" gap="base">
              <s-button onClick={() => setPending(null)}>Decline</s-button>
              <s-button variant="primary" onClick={approve}>Approve</s-button>
            </s-stack>
          </s-stack>
        </s-section>
      )}

      <s-section heading="Usage this month">
        <s-stack gap="base">
          <s-stack direction="inline" gap="base">
            <s-heading>
              {own ? `${fmt(used)} of ${fmt(total)} requests used` : `${fmt(left)} of ${fmt(total)} credits left`}
            </s-heading>
            <s-badge tone={meterTone}>{leftPct}% left</s-badge>
          </s-stack>
          <s-text color="subdued">
            {own ? "No credits used with your own key." : `Normal answer = ${CREDITS.answer} credits. Each search adds ${CREDITS.search}.`}
          </s-text>
          <s-stack direction="inline" gap="base">
            <s-button variant="primary" onClick={() => run(0)}>Run normal answer</s-button>
            <s-button onClick={() => run(1)}>Run answer with 1 search</s-button>
            <s-button onClick={renew}>Renew month</s-button>
          </s-stack>
          {log.length > 0 && (
            <s-unordered-list>
              {log.slice(0, 8).map((l, i) => <s-list-item key={i}>{l}</s-list-item>)}
            </s-unordered-list>
          )}
        </s-stack>
      </s-section>
    </s-page>
  );
}