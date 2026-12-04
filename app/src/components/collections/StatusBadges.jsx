import { Badge } from "@shopify/polaris";

const ITEM_STATUS = {
  verified: { tone: "success", label: "Verified" },
  verification_required: { tone: "warning", label: "Verification required" },
  failed: { tone: "critical", label: "Failed" },
  conflict: { tone: "attention", label: "Conflict - skipped" },
  restored: { tone: "success", label: "Restored" },
  not_modified: { tone: undefined, label: "Not modified" },
};

export function ItemStatusBadge({ status }) {
  const config = ITEM_STATUS[status] || { tone: undefined, label: status || "-" };
  return <Badge tone={config.tone}>{config.label}</Badge>;
}

export function SeoStatusBadge({ status }) {
  return status === "optimized" ? <Badge tone="success">Optimized</Badge> : <Badge tone="critical">Missing SEO</Badge>;
}

export function RestorationBadge({ status }) {
  if (status === "available") return <Badge tone="info">Available to Undo</Badge>;
  if (status === "restored") return <Badge tone="success">Undone</Badge>;
  if (status === "partial") return <Badge tone="warning">Partly undone</Badge>;
  return <Badge>Undo unavailable</Badge>;
}

export function VerificationBadge({ status }) {
  if (status === "verified") return <Badge tone="success">Saved &amp; verified</Badge>;
  if (status === "failed") return <Badge tone="critical">Failed</Badge>;
  if (status === "partial") return <Badge tone="warning">Partly failed</Badge>;
  return <Badge tone="warning">Verification required</Badge>;
}
