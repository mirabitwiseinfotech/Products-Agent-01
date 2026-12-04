import { InlineStack, Text } from "@shopify/polaris";

// Heading with a lucide icon. Usage: <SectionTitle icon={CreditCard} title="Plans" />
export default function SectionTitle({ icon: Icon, title, size = 18, as = "h2" }) {
  return (
    <InlineStack gap="200" blockAlign="center" wrap={false}>
      {Icon ? <Icon size={size} aria-hidden="true" /> : null}
      <Text as={as} variant="headingMd">{title}</Text>
    </InlineStack>
  );
}
