export default function UsageCard({ credits, disabled, pendingKind, onRun }) {
  const percent = credits.total
    ? Math.max(0, Math.round((credits.remaining / credits.total) * 100))
    : 0;
  const tone = percent > 50 ? "success" : percent > 20 ? "warning" : "critical";

  return (
    <s-section heading="Usage this month">
      <s-stack gap="base">
        <s-stack direction="inline" gap="small">
          <s-text type="strong">
            {credits.remaining.toLocaleString()} of {credits.total.toLocaleString()} credits left
          </s-text>
          <s-badge tone={tone}>{percent}% left</s-badge>
        </s-stack>
        <s-text color="subdued">Normal answer = 8 credits. Each search adds 14.</s-text>
        <s-text color="subdued">
          Resets on {new Date(credits.periodEnd).toLocaleDateString()}
        </s-text>
        <s-stack direction="inline" gap="small">
          <s-button
            variant="primary"
            disabled={disabled}
            loading={pendingKind === "normal"}
            onClick={() => onRun("normal")}
          >
            Run normal answer
          </s-button>
          <s-button
            disabled={disabled}
            loading={pendingKind === "search"}
            onClick={() => onRun("search")}
          >
            Run answer with 1 search
          </s-button>
          <s-button
            disabled={disabled}
            loading={pendingKind === "renew"}
            onClick={() => onRun("renew")}
          >
            Renew month
          </s-button>
        </s-stack>
      </s-stack>
    </s-section>
  );
}