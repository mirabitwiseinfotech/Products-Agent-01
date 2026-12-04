import { BlockStack, InlineStack, Text, Badge, Button, Divider } from "@shopify/polaris";
import { Gift, Rocket, Zap, Crown, Coins, MessageSquare, Headset } from "lucide-react";
import AnimatedCard from "../common/AnimatedCard";
import { CREDITS } from "../../services/billingplans";

const PLAN_ICONS = { free: Gift, starter: Rocket, growth: Zap, pro: Crown };

function Line({ icon: Icon, children }) {
  return (
    <InlineStack gap="200" blockAlign="center" wrap={false}>
      <Icon size={16} aria-hidden="true" />
      <Text as="span" variant="bodyMd">{children}</Text>
    </InlineStack>
  );
}

export default function PlanCard({ plan, current, popular, loading, disabled, onChoose, delay = 0 }) {
  const label = current
    ? "Current plan"
    : plan.price === 0
      ? "Switch to Free"
      : `Choose ${plan.name}`;
  const PlanIcon = PLAN_ICONS[plan.key] || Rocket;
  const background = current ? "bg-surface-success" : popular ? "bg-surface-info" : undefined;

  return (
    <AnimatedCard padding="400" delay={delay} background={background}>
      <BlockStack gap="300">
        <InlineStack gap="200" blockAlign="center" wrap>
          <PlanIcon size={20} aria-hidden="true" />
          <Text as="h3" variant="headingMd">{plan.name}</Text>
          {current && <Badge tone="success">Current</Badge>}
          {popular && !current && <Badge tone="info">Most popular</Badge>}
        </InlineStack>

        <Text as="p" variant="headingLg">
          ${plan.price}
          <Text as="span" variant="bodyMd" tone="subdued"> / month</Text>
        </Text>

        <Divider />

        <BlockStack gap="200">
          <Line icon={Coins}>{plan.credits.toLocaleString()} credits included</Line>
          <Line icon={MessageSquare}>
            About {Math.floor(plan.credits / CREDITS.answer).toLocaleString()} normal answers
          </Line>
          {plan.support && <Line icon={Headset}>{plan.support}</Line>}
        </BlockStack>

        <Button
          variant={current ? "secondary" : "primary"}
          disabled={current || disabled || loading}
          loading={loading}
          onClick={onChoose}
          fullWidth
        >
          {label}
        </Button>
      </BlockStack>
    </AnimatedCard>
  );
}