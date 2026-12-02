export default function PlanCard({ plan, current, popular, loading, disabled, onChoose }) {
  const label = current
    ? "Current plan"
    : plan.price === 0
      ? "Switch to Free"
      : `Choose ${plan.name}`;

  return (
    <s-box padding="base" border="base" borderRadius="base">
      <s-stack gap="small">
        <s-stack direction="inline" gap="small">
          <s-heading>{plan.name}</s-heading>
          {current && <s-badge tone="success">Current</s-badge>}
          {popular && !current && <s-badge tone="info">Most popular</s-badge>}
        </s-stack>
        <s-text type="strong">${plan.price} / month</s-text>
        <s-text color="subdued">{plan.credits.toLocaleString()} credits included</s-text>
        <s-text>About {Math.floor(plan.credits / 8).toLocaleString()} normal answers</s-text>
        {plan.support && <s-text>{plan.support}</s-text>}
        <s-button
          variant={current ? "secondary" : "primary"}
          disabled={current || disabled || loading}
          loading={loading}
          onClick={onChoose}
        >
          {label}
        </s-button>
      </s-stack>
    </s-box>
  );
}