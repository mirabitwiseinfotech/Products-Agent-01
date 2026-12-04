import { useEffect, useMemo, useState } from "react";
import { Badge, Banner, BlockStack, Button, Card, Checkbox, InlineStack, Modal, Text, TextField } from "@shopify/polaris";
import { useFetcher, useRevalidator } from "../../services/collections/router";
import { COLLECTION_FIELDS, PRODUCT_FIELD_GROUPS, gidToId } from "../../services/collections/collectionsConstants";
import { expandProductFields, submitIntent, toApprovedPayload } from "../../services/collections/collectionsClient";
import ProposalReviewTable from "./ProposalReviewTable";
import ComparisonPanel from "./ComparisonPanel";
import HistoryPanel from "./HistoryPanel";

function toggleInSet(setter, key) {
  setter((prev) => {
    const next = new Set(prev);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    return next;
  });
}

export default function CollectionWorkspace({ workspace, onClose }) {
  const proposeFetcher = useFetcher();
  const applyFetcher = useFetcher();
  const undoFetcher = useFetcher();
  const revalidator = useRevalidator();

  const [collectionFields, setCollectionFields] = useState(() => new Set(["seoTitle", "seoDescription"]));
  const [productGroups, setProductGroups] = useState(() => new Set(PRODUCT_FIELD_GROUPS.map((g) => g.key)));
  const [includeProducts, setIncludeProducts] = useState(true);
  const [onlyMissing, setOnlyMissing] = useState(true);
  const [fillWeak, setFillWeak] = useState(true);
  const [instructions, setInstructions] = useState("");

  const [proposals, setProposals] = useState([]);
  const [selected, setSelected] = useState(() => new Set());
  const [warnings, setWarnings] = useState([]);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [groups, setGroups] = useState([]);
  const [notice, setNotice] = useState(null);

  const { collections, products, history, historyError } = workspace;
  const proposing = proposeFetcher.state !== "idle";
  const applying = applyFetcher.state !== "idle";
  const undoing = undoFetcher.state !== "idle";
  const undoingId = undoing ? undoFetcher.formData && safePayload(undoFetcher.formData).auditId : null;

  // proposals arrived
  useEffect(() => {
    const data = proposeFetcher.data;
    if (!data || data.intent !== "propose") return;
    if (data.error) {
      setNotice({ tone: "critical", title: "Could not generate proposals", text: data.error });
      return;
    }
    setProposals(data.proposals || []);
    setSelected(new Set((data.proposals || []).map((p) => p.id)));
    setWarnings(data.warnings || []);
    setNotice(
      (data.proposals || []).length
        ? null
        : { tone: "info", title: "Nothing to change", text: "No proposals were generated - the selected fields already look good." },
    );
  }, [proposeFetcher.data]);

  // apply finished
  useEffect(() => {
    const data = applyFetcher.data;
    if (!data || data.intent !== "apply") return;
    if (data.error) {
      setNotice({ tone: "critical", title: "Nothing was applied", text: data.error });
      return;
    }
    setGroups(data.groups || []);
    const appliedIds = new Set((data.groups || []).flatMap((g) => g.items.map((i) => i.proposalId)));
    setProposals((prev) => prev.filter((p) => !appliedIds.has(p.id)));
    setSelected(new Set());
    const { verified, verification_required: needsCheck, failed } = data.summary;
    setNotice({
      tone: failed || needsCheck ? "warning" : "success",
      title: "Shopify update finished",
      text: `${verified} saved & verified, ${needsCheck} need verification, ${failed} failed.`,
    });
    revalidator.revalidate(); // reload history + product data from the server so the page matches the database
  }, [applyFetcher.data]);

  // undo finished
  useEffect(() => {
    const data = undoFetcher.data;
    if (!data || data.intent !== "undo") return;
    if (data.error) {
      setNotice({ tone: "critical", title: "Undo failed", text: data.error });
      return;
    }
    const r = data.result;
    const conflicts = r.results.filter((x) => x.status === "conflict").length;
    setGroups((prev) => prev.filter((g) => g.auditId !== r.auditId));
    setNotice({
      tone: r.status === "restored" ? "success" : "warning",
      title: r.status === "restored" ? "Restored original values" : "Undo finished with issues",
      text: `${r.results.filter((x) => x.status === "restored").length} restored, ${conflicts} skipped because they were edited in Shopify, ${r.results.filter((x) => x.status === "failed" || x.status === "verification_required").length} failed or unverified.${r.saveError ? ` History note could not be saved: ${r.saveError}` : ""}`,
    });
    revalidator.revalidate();
  }, [undoFetcher.data]);

  const selectedProposals = useMemo(() => proposals.filter((p) => selected.has(p.id)), [proposals, selected]);
  const counts = useMemo(() => {
    const all = groups.flatMap((g) => g.items);
    return {
      verified: all.filter((i) => i.status === "verified").length,
      failed: all.filter((i) => i.status === "failed").length,
    };
  }, [groups]);

  const generate = () => {
    setNotice(null);
    submitIntent(proposeFetcher, "propose", {
      collectionIds: collections.map((c) => c.id),
      collectionFields: [...collectionFields],
      includeProducts,
      productFields: includeProducts ? expandProductFields(productGroups) : [],
      onlyMissing,
      fillWeak,
      instructions,
    });
  };

  const apply = () => {
    setConfirmOpen(false);
    setNotice(null);
    submitIntent(applyFetcher, "apply", { proposals: toApprovedPayload(selectedProposals) });
  };

  const undo = (auditId) => {
    setNotice(null);
    submitIntent(undoFetcher, "undo", { auditId });
  };

  const nothingChosen = !collectionFields.size && !(includeProducts && productGroups.size);

  return (
    <BlockStack gap="400">
      <Card>
        <BlockStack gap="300">
          <InlineStack align="space-between" blockAlign="center" gap="200">
            <BlockStack gap="050">
              <Text as="h2" variant="headingMd">{`Optimize ${collections.length} collection(s) and ${includeProducts ? `${products.length} product(s)` : "no products"}`}</Text>
              <Text as="span" tone="subdued" variant="bodySm">{collections.map((c) => c.title).join(", ")}</Text>
            </BlockStack>
            <Button onClick={onClose}>Close workspace</Button>
          </InlineStack>

          <Text as="h3" variant="headingSm">Collection SEO</Text>
          <InlineStack gap="400" wrap>
            {COLLECTION_FIELDS.map((f) => (
              <Checkbox key={f.key} label={f.label} checked={collectionFields.has(f.key)} onChange={() => toggleInSet(setCollectionFields, f.key)} />
            ))}
          </InlineStack>

          <Checkbox label={`Also optimize all products in the selected collection(s) (${products.length})`} checked={includeProducts} onChange={setIncludeProducts} />
          {includeProducts ? (
            <BlockStack gap="200">
              <InlineStack gap="400" wrap>
                {PRODUCT_FIELD_GROUPS.map((g) => (
                  <Checkbox key={g.key} label={g.label} checked={productGroups.has(g.key)} onChange={() => toggleInSet(setProductGroups, g.key)} />
                ))}
              </InlineStack>
              <Checkbox label="Only fix what needs it (good existing text is never overwritten)" checked={onlyMissing} onChange={setOnlyMissing} />
              {onlyMissing ? (
                <Checkbox label="Also improve weak text (too short, generic, bad SEO length, few tags), not only missing" checked={fillWeak} onChange={setFillWeak} />
              ) : null}
            </BlockStack>
          ) : null}

          <TextField
            label="Additional instructions (optional)"
            placeholder="e.g. Keep tone concise and include key product benefits"
            value={instructions}
            onChange={setInstructions}
            autoComplete="off"
            maxLength={1000}
          />
          <InlineStack>
            <Button variant="primary" loading={proposing} disabled={nothingChosen || applying} onClick={generate}>
              Generate proposals
            </Button>
          </InlineStack>
        </BlockStack>
      </Card>

      {notice ? <Banner tone={notice.tone} title={notice.title} onDismiss={() => setNotice(null)}>{notice.text}</Banner> : null}
      {warnings.map((w) => <Banner key={w} tone="info">{w}</Banner>)}

      {proposals.length ? (
        <Card>
          <BlockStack gap="300">
            <InlineStack align="space-between" blockAlign="center" gap="200">
              <Text as="h2" variant="headingMd">Review proposals</Text>
              <InlineStack gap="200">
                <Badge tone="info">{`Proposed: ${proposals.length}`}</Badge>
                <Badge tone="attention">{`Selected: ${selected.size}`}</Badge>
                <Badge tone="success">{`Saved & verified: ${counts.verified}`}</Badge>
                <Badge tone={counts.failed ? "critical" : undefined}>{`Failed: ${counts.failed}`}</Badge>
              </InlineStack>
            </InlineStack>
            <Text as="p" tone="subdued" variant="bodySm">
              Nothing is saved to Shopify until you approve. Untick any change you do not want.
            </Text>
            <ProposalReviewTable
              proposals={proposals}
              selected={selected}
              onToggle={(id) => toggleInSet(setSelected, id)}
              onToggleAll={() => setSelected(selected.size === proposals.length ? new Set() : new Set(proposals.map((p) => p.id)))}
            />
            <InlineStack align="space-between">
              <Button onClick={() => { setProposals([]); setSelected(new Set()); }}>Discard</Button>
              <Button variant="primary" loading={applying} disabled={!selected.size} onClick={() => setConfirmOpen(true)}>
                {`Approve & apply ${selected.size} change(s)`}
              </Button>
            </InlineStack>
          </BlockStack>
        </Card>
      ) : null}

      <ComparisonPanel groups={groups} products={products} onUndo={undo} undoingId={undoingId} />
      <HistoryPanel history={history} error={historyError} onUndo={undo} undoingId={undoingId} onRefresh={() => revalidator.revalidate()} refreshing={revalidator.state === "loading"} />

      <Modal
        open={confirmOpen}
        onClose={() => setConfirmOpen(false)}
        title="Approve and apply to your live store?"
        primaryAction={{ content: `Approve & apply ${selected.size}`, onAction: apply }}
        secondaryActions={[{ content: "Cancel", onAction: () => setConfirmOpen(false) }]}
      >
        <Modal.Section>
          <BlockStack gap="200">
            <Text as="p">
              {`${selectedProposals.filter((p) => p.scope === "collection").length} collection change(s) and ${selectedProposals.filter((p) => p.scope === "product").length} product change(s) will be written to Shopify.`}
            </Text>
            <Text as="p" tone="subdued">Each saved value is read back from Shopify to verify it, and you can Undo afterwards.</Text>
          </BlockStack>
        </Modal.Section>
      </Modal>
    </BlockStack>
  );
}

function safePayload(formData) {
  try {
    return JSON.parse(String(formData.get("payload") || "{}"));
  } catch {
    return {};
  }
}
