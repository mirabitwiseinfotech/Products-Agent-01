import { BlockStack, InlineStack, Text, Badge, Button, ProgressBar } from "@shopify/polaris";
import { Gauge, Play, Search, RefreshCw, CalendarClock } from "lucide-react";
import AnimatedCard from "../common/AnimatedCard";
import SectionTitle from "../common/SectionTitle";
import { CREDITS } from "../../services/billingplans";

function Label({ icon: Icon, children }) {
  return (
    <InlineStack gap="100" blockAlign="center" wrap={false}>
      <Icon size={14} aria-hidden="true" />
      <span>{children}</span>
    </InlineStack>
  );
}

export default function UsageCard({ credits, disabled, pendingKind, onRun }) {
  const percent = credits.total
    ? Math.max(0, Math.round((credits.remaining / credits.total) * 100))
    : 0;
  const tone = percent > 50 ? "success" : percent > 20 ? "warning" : "critical";
  const barTone = percent > 50 ? "success" : percent > 20 ? "highlight" : "critical";

  return (
    <AnimatedCard padding="400" hover={false}>
      <BlockStack gap="300">
        <SectionTitle icon={Gauge} title="Usage this month" />

        <InlineStack gap="200" blockAlign="center" wrap>
          <Text as="span" variant="headingSm">
            {credits.remaining.toLocaleString()} of {credits.total.toLocaleString()} credits left
          </Text>
          <Badge tone={tone}>{percent}% left</Badge>
        </InlineStack>

        <ProgressBar progress={percent} tone={barTone} size="small" />

        <Text as="p" tone="subdued">
          Normal answer = {CREDITS.answer} credits. Each search adds {CREDITS.search}.
        </Text>
        <InlineStack gap="100" blockAlign="center" wrap={false}>
          <CalendarClock size={14} aria-hidden="true" />
          <Text as="span" tone="subdued">
            Resets on {new Date(credits.periodEnd).toLocaleDateString()}
          </Text>
        </InlineStack>

        <InlineStack gap="200" wrap>
          <Button variant="primary" disabled={disabled} loading={pendingKind === "normal"} onClick={() => onRun("normal")}>
            <Label icon={Play}>Run normal answer</Label>
          </Button>
          <Button disabled={disabled} loading={pendingKind === "search"} onClick={() => onRun("search")}>
            <Label icon={Search}>Run answer with 1 search</Label>
          </Button>
          <Button disabled={disabled} loading={pendingKind === "renew"} onClick={() => onRun("renew")}>
            <Label icon={RefreshCw}>Renew month</Label>
          </Button>
        </InlineStack>
      </BlockStack>
    </AnimatedCard>
  );
}