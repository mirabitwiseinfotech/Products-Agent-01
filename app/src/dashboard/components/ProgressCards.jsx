import { Badge, Banner, BlockStack, Box, Card, InlineStack, Text } from "@shopify/polaris";
import { AppIcon, Icons } from "./AppIcon";
import { DonutChart } from "./charts/DonutChart";
import { TrendChart } from "./charts/TrendChart";
import { fmtCompact, fmtNumber } from "../lib/format";

function CardTitle({ icon, children }) {
  return (
    <InlineStack gap="200" blockAlign="center">
      <AppIcon icon={icon} tone="magic" size={18} />
      <Text as="h3" variant="headingMd">{children}</Text>
    </InlineStack>
  );
}

function Legend({ tone, value, label }) {
  return (
    <InlineStack gap="200" blockAlign="center">
      <Badge tone={tone} progress="complete">{`${fmtNumber(value)}`}</Badge>
      <Text as="span" tone="subdued">{label}</Text>
    </InlineStack>
  );
}

export function ImprovementProgressCard({ progress }) {
  return (
    <Card>
      <BlockStack gap="400">
        <CardTitle icon={Icons.ChartPie}>Improvement Progress</CardTitle>
        <InlineStack align="space-around" blockAlign="center" gap="400" wrap>
          <DonutChart percent={progress.pct} tone="brand" label="Improved" />
          <BlockStack gap="300">
            <Legend tone="info" value={progress.improved} label="Improved Products" />
            <Legend tone="new" value={progress.remaining} label="Remaining" />
          </BlockStack>
        </InlineStack>
        <Banner tone="success">
          {progress.pct >= 50
            ? `Great job! You've improved ${progress.pct}% of your catalog with the Product Growth Agent.`
            : `${progress.pct}% of your catalog is improved. Keep going to raise your readiness.`}
        </Banner>
      </BlockStack>
    </Card>
  );
}

export function PlanUsageCard({ usage }) {
  const tone = usage.pct >= 90 ? "critical" : usage.pct >= 70 ? "warning" : "success";
  return (
    <Card>
      <BlockStack gap="400">
        <CardTitle icon={Icons.Gauge}>Plan Usage Overview</CardTitle>
        <InlineStack align="space-around" blockAlign="center" gap="400" wrap>
          <DonutChart percent={usage.pct} tone={tone} label="Used" />
          <BlockStack gap="300">
            <BlockStack gap="050">
              <Text as="p" variant="headingXl">{fmtCompact(usage.used)} / {fmtCompact(usage.limit)}</Text>
              <Text as="span" tone="subdued">Credits Used</Text>
            </BlockStack>
            <Legend tone="success" value={usage.left} label="Left" />
          </BlockStack>
        </InlineStack>
        <Banner tone="info">
          You have {fmtNumber(usage.left)} credits remaining in your {usage.plan_name} this billing period.
        </Banner>
      </BlockStack>
    </Card>
  );
}

export function ReadinessTrendCard({ trend }) {
  return (
    <Card>
      <BlockStack gap="300">
        <InlineStack align="space-between" blockAlign="center" wrap>
          <CardTitle icon={Icons.TrendingUp}>Product Readiness Trend</CardTitle>
          <InlineStack gap="300">
            <Badge tone="info" progress="complete">Your Store</Badge>
            {trend.benchmark && <Badge progress="complete">Platform Avg</Badge>}
          </InlineStack>
        </InlineStack>
        <Box minHeight="220px"><TrendChart labels={trend.labels} store={trend.store} benchmark={trend.benchmark} /></Box>
        {trend.labels.length < 2 && (
          <Text as="p" variant="bodySm" tone="subdued">The line grows as daily snapshots are recorded.</Text>
        )}
      </BlockStack>
    </Card>
  );
}
