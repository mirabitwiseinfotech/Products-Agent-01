import { BlockStack, Button, Card, Checkbox, InlineStack, Pagination, Text, Badge } from "@shopify/polaris";
import { formatDate, gidToId } from "../../services/collections/collectionsConstants";
import { tableStyle, tableWrapStyle, tdStyle, thStyle, thumbStyle } from "../../services/collections/collectionsStyles";
import { SeoStatusBadge } from "./StatusBadges";

const MISSING = <Text as="span" tone="subdued">Missing</Text>;
const clip = (value, n = 60) => (value && value.length > n ? `${value.slice(0, n)}...` : value);

export default function CollectionsTable({
  rows, checked, onToggle, onToggleAll, onOpen, onOpenChecked, activeIds,
  page, totalPages, totalFiltered, onPage, loading,
}) {
  const allChecked = rows.length > 0 && rows.every((r) => checked.has(gidToId(r.id)));

  return (
    <Card padding="0">
      <BlockStack gap="0">
        <div style={{ padding: 12 }}>
          <InlineStack align="space-between" blockAlign="center" gap="200">
            <Text as="span" tone="subdued">{totalFiltered} collection(s){checked.size ? ` - ${checked.size} checked` : ""}</Text>
            <Button variant="primary" disabled={!checked.size} onClick={onOpenChecked}>
              {`Optimize checked collections (${checked.size})`}
            </Button>
          </InlineStack>
        </div>
        <div style={{ ...tableWrapStyle, opacity: loading ? 0.5 : 1 }}>
          <table style={tableStyle}>
            <thead>
              <tr>
                <th style={thStyle}><Checkbox label="Select all" labelHidden checked={allChecked} onChange={onToggleAll} /></th>
                <th style={thStyle}>Image</th>
                <th style={thStyle}>Collection name</th>
                <th style={thStyle}>Type</th>
                <th style={thStyle}>Products</th>
                <th style={thStyle}>SEO title</th>
                <th style={thStyle}>Meta description</th>
                <th style={thStyle}>SEO status</th>
                <th style={thStyle}>Last updated</th>
                <th style={thStyle}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 ? (
                <tr><td style={tdStyle} colSpan={10}>No collections match your search or filters.</td></tr>
              ) : rows.map((row) => {
                const id = gidToId(row.id);
                return (
                  <tr key={row.id}>
                    <td style={tdStyle}>
                      <Checkbox label={`Select ${row.title}`} labelHidden checked={checked.has(id)} onChange={() => onToggle(id)} />
                    </td>
                    <td style={tdStyle}>
                      {row.imageUrl ? <img src={row.imageUrl} alt="" style={thumbStyle} /> : <div style={thumbStyle} />}
                    </td>
                    <td style={tdStyle}>
                      <Text as="span" fontWeight="semibold">{row.title}</Text>
                      <div><Text as="span" variant="bodySm" tone="subdued">/{row.handle}</Text></div>
                    </td>
                    <td style={tdStyle}><Badge>{row.type === "automated" ? "Automated" : "Manual"}</Badge></td>
                    <td style={tdStyle}>
                      {row.productsCount} {row.productsCount === 0 ? <Badge tone="warning">Empty</Badge> : null}
                    </td>
                    <td style={tdStyle}>{row.seoTitle ? clip(row.seoTitle) : MISSING}</td>
                    <td style={tdStyle}>{row.seoDescription ? clip(row.seoDescription, 70) : MISSING}</td>
                    <td style={tdStyle}><SeoStatusBadge status={row.seoStatus} /></td>
                    <td style={tdStyle}>{formatDate(row.updatedAt)}</td>
                    <td style={tdStyle}>
                      <Button size="slim" variant={activeIds.has(id) ? "primary" : "secondary"} onClick={() => onOpen(id)}>
                        {activeIds.has(id) ? "Loaded" : "Optimize"}
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div style={{ padding: 12 }}>
          <InlineStack align="center" gap="200" blockAlign="center">
            <Pagination
              hasPrevious={page > 1}
              hasNext={page < totalPages}
              onPrevious={() => onPage(page - 1)}
              onNext={() => onPage(page + 1)}
              label={`Page ${page} of ${totalPages}`}
            />
          </InlineStack>
        </div>
      </BlockStack>
    </Card>
  );
}
