// Small shared style objects for the plain HTML tables (Polaris tokens used where possible).

export const tableWrapStyle = { overflowX: "auto", width: "100%" };

export const tableStyle = {
  width: "100%",
  borderCollapse: "collapse",
  fontSize: "13px",
  color: "var(--p-color-text, #303030)",
};

export const thStyle = {
  textAlign: "left",
  padding: "8px 10px",
  background: "var(--p-color-bg-surface-secondary, #f7f7f7)",
  borderBottom: "1px solid var(--p-color-border, #e1e1e1)",
  fontWeight: 600,
  whiteSpace: "nowrap",
};

export const tdStyle = {
  padding: "8px 10px",
  borderBottom: "1px solid var(--p-color-border-secondary, #ebebeb)",
  verticalAlign: "top",
};

export const beforeCellStyle = { ...tdStyle, background: "var(--p-color-bg-surface-secondary, #f6f6f6)" };
export const afterCellStyle = { ...tdStyle, background: "var(--p-color-bg-surface-success, #e3f1df)" };

export const thumbStyle = {
  width: 32,
  height: 32,
  objectFit: "cover",
  borderRadius: 6,
  border: "1px solid var(--p-color-border, #e1e1e1)",
  background: "var(--p-color-bg-surface-secondary, #f1f1f1)",
  display: "block",
};
