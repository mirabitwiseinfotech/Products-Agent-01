import { Badge, Checkbox, Text } from "@shopify/polaris";
import { FIELD_LABELS, displayValue } from "../../services/collections/collectionsConstants";
import { afterCellStyle, beforeCellStyle, tableStyle, tableWrapStyle, tdStyle, thStyle } from "../../services/collections/collectionsStyles";
import GeneratedImagePreview from "../agent/GeneratedImagePreview";
import EditableTagsCell from "./EditableTagsCell";

export default function ProposalReviewTable({ proposals, selected, onToggle, onToggleAll, onEditTags }) {
  const allSelected = proposals.length > 0 && proposals.every((p) => selected.has(p.id));
  return (
    <div style={tableWrapStyle}>
      <table style={tableStyle}>
        <thead>
          <tr>
            <th style={thStyle}><Checkbox label="Select all proposals" labelHidden checked={allSelected} onChange={onToggleAll} /></th>
            <th style={thStyle}>Item</th>
            <th style={thStyle}>Field</th>
            <th style={thStyle}>Before (Original)</th>
            <th style={thStyle}>Proposed (not saved yet)</th>
          </tr>
        </thead>
        <tbody>
          {proposals.map((p) => (
            <tr key={p.id}>
              <td style={tdStyle}>
                <Checkbox label={`Select ${FIELD_LABELS[p.field]} for ${p.resourceTitle}`} labelHidden checked={selected.has(p.id)} onChange={() => onToggle(p.id)} />
              </td>
              <td style={tdStyle}>
                <Text as="span" fontWeight="semibold">{p.resourceTitle}</Text>
                <div><Badge tone={p.scope === "collection" ? "info" : undefined}>{p.scope === "collection" ? "Collection" : "Product"}</Badge></div>
              </td>
              <td style={tdStyle}>
                <Badge tone="success">{FIELD_LABELS[p.field] || p.field}</Badge>
                {p.reason ? <div><Text as="span" tone="subdued" variant="bodySm">{p.reason}</Text></div> : null}
              </td>
              <td style={beforeCellStyle}>{displayValue(p.field, p.original)}</td>
              <td style={afterCellStyle}>
                {p.field === "generatedImage" ? (
                  <GeneratedImagePreview
                    imageId={p.proposed?.imageId}
                    imageUrl={p.proposed?.imageUrl}
                    productId={p.resourceId}
                    productTitle={p.resourceTitle}
                    altText={p.proposed?.altText}
                    status={p.proposed?.status}
                    showActions={false}
                  />
                ) : p.field === "tags" && onEditTags ? (
                  <EditableTagsCell tags={p.proposed} onChange={(next) => onEditTags(p.id, next)} />
                ) : displayValue(p.field, p.proposed)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
