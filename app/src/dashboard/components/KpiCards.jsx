import { Badge, BlockStack, Box, Card, InlineGrid, InlineStack, Text } from "@shopify/polaris";
import { AppIcon, Icons } from "./AppIcon";
import { Sparkline } from "./charts/Sparkline";
import { fmtDate, fmtDelta, fmtNumber } from "../lib/format";

function Delta({ pct, goodWhen = "up" }) {
  if (pct == null) return <Text as="span" variant="bodySm" tone="subdued">No history yet</Text>;
  const good = goodWhen === "up" ? pct >= 0 : pct <= 0;
  return (
    <InlineStack gap="050" blockAlign="center">
      <AppIcon icon={pct >= 0 ? Icons.ArrowUp : Icons.ArrowDown} tone={good ? "success" : "critical"} size={14} />
      <Text as="span" variant="bodySm" fontWeight="semibold" tone={good ? "success" : "critical"}>{fmtDelta(Math.abs(pct)).replace("+", "")}</Text>
    </InlineStack>
  );
}

function Kpi({ icon, iconTone, bg, title, kpi, sparkTone, goodWhen }) {
  return (
    <Card>
      <InlineStack gap="300" blockAlign="center" wrap={false}>
        <BlockStack gap="200">
          <InlineStack gap="200" blockAlign="center">
            <Box background={bg} padding="200" borderRadius="200"><AppIcon icon={icon} tone={iconTone} size={22} /></Box>
            <Text as="span" tone="subdued">{title}</Text>
          </InlineStack>
          <Text as="p" variant="heading2xl">{fmtNumber(kpi.value)}</Text>
          <Delta pct={kpi.delta_pct} goodWhen={goodWhen} />
        </BlockStack>
        <Box minWidth="90px" width="100%"><Sparkline values={kpi.series} tone={sparkTone} /></Box>
      </InlineStack>
    </Card>
  );
}

export function KpiCards({ kpis }) {
  const plan = kpis.plan;
  return (
    <InlineGrid columns={{ xs: 1, sm: 2, lg: 4 }} gap="400">
      <Kpi icon={Icons.Package} iconTone="magic" bg="bg-surface-magic" title="Total Products" kpi={kpis.total} sparkTone="brand" />
      <Kpi icon={Icons.CircleCheck} iconTone="success" bg="bg-surface-success" title="Upgraded / Improved" kpi={kpis.improved} sparkTone="success" />
      <Kpi icon={Icons.Clock} iconTone="caution" bg="bg-surface-caution" title="Remaining to Improve" kpi={kpis.remaining} sparkTone="critical" goodWhen="down" />
      <Card>
        <BlockStack gap="200">
          <InlineStack align="space-between" blockAlign="center">
            <InlineStack gap="200" blockAlign="center">
              <Box background="bg-surface-info" padding="200" borderRadius="200"><AppIcon icon={Icons.Crown} tone="magic" size={22} /></Box>
              <Text as="span" tone="subdued">Plan Status</Text>
            </InlineStack>
            <Badge tone={plan.status === "ACTIVE" ? "success" : "warning"}>{plan.status === "ACTIVE" ? "Active" : plan.status}</Badge>
          </InlineStack>
          <Text as="p" variant="heading2xl">{plan.name}</Text>
          <InlineStack gap="100" blockAlign="center">
            <AppIcon icon={Icons.CalendarDays} tone="magic" size={14} />
            <Text as="span" variant="bodySm" tone="subdued">{plan.renews_at ? `Renews on ${fmtDate(plan.renews_at)}` : "No renewal date"}</Text>
          </InlineStack>
        </BlockStack>
      </Card>
    </InlineGrid>
  );
}
