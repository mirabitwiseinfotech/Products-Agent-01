import { Box, Divider, IndexTable, InlineStack, Text, useBreakpoints } from "@shopify/polaris";
import AnimatedCard from "./AnimatedCard";
import SectionTitle from "./SectionTitle";

// columns: [{ title: "Requests", numeric: true }]
// rows:    array of arrays, same order as columns (strings, numbers or React nodes)
// totals:  optional array shown as a bold last row
export default function DataCardTable({
  icon,
  title,
  controls,
  resourceName = { singular: "row", plural: "rows" },
  columns,
  rows,
  totals,
  emptyContent,
  delay = 0,
}) {
  const { smDown } = useBreakpoints();
  const all = totals ? [...rows, totals] : rows;

  const renderCell = (value, col, i, bold) => {
    const isPrimitive = typeof value === "string" || typeof value === "number";
    const content = isPrimitive ? (
      <Text
        as="p"
        numeric={Boolean(col.numeric)}
        alignment={col.numeric && !smDown ? "end" : "start"}
        fontWeight={bold ? "bold" : undefined}
      >
        {value}
      </Text>
    ) : (
      value
    );
    if (smDown && i > 0) {
      return (
        <InlineStack gap="100" blockAlign="center" wrap={false}>
          <Text as="span" tone="subdued" variant="bodySm">{col.title}:</Text>
          {content}
        </InlineStack>
      );
    }
    return content;
  };

  return (
    <AnimatedCard padding="0" hover={false} delay={delay}>
      <Box padding="400">
        <InlineStack align="space-between" blockAlign="center" gap="300" wrap>
          <SectionTitle icon={icon} title={title} as="h3" />
          {controls}
        </InlineStack>
      </Box>
      <Divider />
      {rows.length === 0 ? (
        <Box padding="400">{emptyContent}</Box>
      ) : (
        <IndexTable
          condensed={smDown}
          resourceName={resourceName}
          itemCount={all.length}
          selectable={false}
          headings={columns.map((c) => ({
            title: c.title,
            alignment: c.numeric ? "end" : "start",
          }))}
        >
          {all.map((row, r) => {
            const isTotal = Boolean(totals) && r === all.length - 1;
            return (
              <IndexTable.Row id={`${title}-${r}`} key={`${title}-${r}`} position={r}>
                {row.map((value, i) => (
                  <IndexTable.Cell key={i}>
                    {renderCell(value, columns[i], i, isTotal)}
                  </IndexTable.Cell>
                ))}
              </IndexTable.Row>
            );
          })}
        </IndexTable>
      )}
    </AnimatedCard>
  );
}