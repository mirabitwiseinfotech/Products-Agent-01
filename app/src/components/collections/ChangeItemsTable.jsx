import { Text } from "@shopify/polaris";
import { FIELD_LABELS, displayValue } from "../../services/collections/collectionsConstants";
import { afterCellStyle, beforeCellStyle, tableStyle, tableWrapStyle, tdStyle, thStyle } from "../../services/collections/collectionsStyles";
import { ItemStatusBadge } from "./StatusBadges";

// Before (original) / After (verified Shopify value) table shared by Comparison and History.
// restoration (optional): audit.restoration_results. A row that was undone shows the original value + "Restored".
export default function ChangeItemsTable({ items, restoration = [] }) {
  const restoredKeys = new Set(
    (restoration || [])
      .filter((r) => r.status === "restored")
      .map((r) => `${r.resourceId}|${r.field}|${r.mediaId || ""}`),
  );
  return (
    <div style={tableWrapStyle}>
      <table style={tableStyle}>
        <thead>
          <tr>
            <th style={thStyle}>Field</th>
            <th style={thStyle}>Before (Original)</th>
            <th style={thStyle}>After (Verified)</th>
            <th style={thStyle}>Status</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => {
            const undone = restoredKeys.has(`${item.resourceId}|${item.field}|${item.mediaId || ""}`);
            const failed = item.status === "failed";
            return (
              <tr key={`${item.resourceId}-${item.field}-${item.mediaId || ""}`}>
                <td style={tdStyle}><Text as="span" fontWeight="semibold">{FIELD_LABELS[item.field] || item.field}</Text></td>
                <td style={beforeCellStyle}>{displayValue(item.field, item.original)}</td>
                <td style={failed ? tdStyle : undone ? beforeCellStyle : afterCellStyle}>
                  {failed ? "-" : undone ? displayValue(item.field, item.original) : displayValue(item.field, item.saved ?? item.applied)}
                  {undone ? <div><Text as="span" tone="subdued" variant="bodySm">Undone - back to the original value</Text></div> : null}
                  {item.error ? <div><Text as="span" tone="critical" variant="bodySm">{item.error}</Text></div> : null}
                </td>
                <td style={tdStyle}><ItemStatusBadge status={undone ? "restored" : item.status} /></td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
