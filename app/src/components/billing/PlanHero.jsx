import { BlockStack, Box, Badge, InlineGrid, InlineStack, ProgressBar, Text } from "@shopify/polaris";
import { CircleCheck, Coins, Gauge, MessageSquare } from "lucide-react";
import AnimatedCard from "../common/AnimatedCard";
import { CREDITS } from "../../services/billingplans";

export default function PlanHero({ plan, credits }) {
  const used = Math.max(0, credits.total - credits.remaining);
  const percent = credits.total
    ? Math.max(0, Math.round((credits.remaining / credits.total) * 100))
    : 0;
  const barTone = percent > 50 ? "success" : percent > 20 ? "highlight" : "critical";
  const credit = Number(plan.credits ?? credits.total) || 0;

  return (
    <AnimatedCard padding="0" hover={false}>
      <InlineGrid columns={{ xs: 1, md: 2 }}>
        <Box padding="500" background="bg-surface-secondary">
          <BlockStack gap="300">
            <InlineStack gap="100" blockAlign="center" wrap={false}>
              <CircleCheck size={16} aria-hidden="true" />
              <Badge tone="success">{`${plan.name} plan active`}</Badge>
            </InlineStack>
            <Text as="h2" variant="headingXl">{plan.name}</Text>
            <Text as="p" variant="headingLg">
              ${plan.price ?? 0}
              <Text as="span" variant="bodyMd" tone="subdued"> / month</Text>
            </Text>
            <InlineStack gap="400" wrap>
              <InlineStack gap="100" blockAlign="center" wrap={false}>
                <Coins size={16} aria-hidden="true" />
                <Text as="span">{credit.toLocaleString()} credits included</Text>
              </InlineStack>
              <InlineStack gap="100" blockAlign="center" wrap={false}>
                <MessageSquare size={16} aria-hidden="true" />
                <Text as="span">
                  About {Math.floor(credit / CREDITS.answer).toLocaleString()} normal answers
                </Text>
              </InlineStack>
            </InlineStack>
          </BlockStack>
        </Box>

        <Box padding="500">
          <BlockStack gap="300">
            <InlineStack gap="200" blockAlign="center" wrap={false}>
              <Gauge size={18} aria-hidden="true" />
              <Text as="h3" variant="headingMd">Credit usage</Text>
            </InlineStack>
            <Text as="p" variant="heading2xl" tone={percent > 20 ? "success" : "critical"}>
              {percent}% remaining
            </Text>
            <ProgressBar progress={percent} tone={barTone} size="medium" />
            <Text as="p" tone="subdued">
              {used.toLocaleString()} credits used - resets on{" "}
              {new Date(credits.periodEnd).toLocaleDateString()}
            </Text>
          </BlockStack>
        </Box>
      </InlineGrid>
    </AnimatedCard>
  );
}