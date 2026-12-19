import { useState } from "react";
import { BlockStack, Button, InlineStack, Tag, Text, TextField } from "@shopify/polaris";

export default function EditableTagsCell({ tags, onChange }) {
  const list = Array.isArray(tags) ? tags : [];
  const [text, setText] = useState("");
  const [custom, setCustom] = useState([]);

  const add = () => {
    const incoming = text.split(",").map((t) => t.trim()).filter(Boolean);
    if (!incoming.length) return;
    const seen = new Set(list.map((t) => String(t).toLowerCase()));
    const next = [...list];
    const added = [];
    for (const tag of incoming) {
      const key = tag.toLowerCase();
      if (!seen.has(key)) {
        seen.add(key);
        next.push(tag);
        added.push(tag);
      }
    }
    if (added.length) {
      setCustom((prev) => [...prev, ...added]);
      onChange(next);
    }
    setText("");
  };

  const remove = (tag) => {
    if (list.length <= 1) return;
    setCustom((prev) => prev.filter((t) => t !== tag));
    onChange(list.filter((t) => t !== tag));
  };

  return (
    <BlockStack gap="200">
      <InlineStack gap="100" wrap>
        {list.map((tag) => (
          <Tag key={tag} onRemove={list.length > 1 ? () => remove(tag) : undefined}>
            {custom.includes(tag) ? `${tag} (custom)` : tag}
          </Tag>
        ))}
      </InlineStack>
      <div onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(); } }}>
        <InlineStack gap="200" blockAlign="end" wrap={false}>
          <div style={{ flex: 1 }}>
            <TextField
              label="Add custom tags"
              labelHidden
              value={text}
              onChange={setText}
              placeholder="Add custom tags (comma separated)"
              autoComplete="off"
            />
          </div>
          <Button onClick={add} disabled={!text.trim()}>Add</Button>
        </InlineStack>
      </div>
      {list.length <= 1 ? (
        <Text as="p" variant="bodyXs" tone="subdued">Untick this row to skip the tag change instead of removing the last tag.</Text>
      ) : null}
    </BlockStack>
  );
}