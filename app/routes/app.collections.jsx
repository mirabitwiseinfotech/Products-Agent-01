import { useState } from "react";
import { useLoaderData, useRevalidator, useSearchParams } from "react-router";
import {
    Page, Layout, Card, Checkbox, TextField, Button, Banner, Text, Badge,
    BlockStack, InlineStack, Thumbnail, IndexTable, useIndexResourceState,
} from "@shopify/polaris";
import { authenticate } from "../shopify.server";
import { getCollections, getCollectionProductsDetailed } from "../src/services/collections.server";
import { sendAgentMessage, confirmAgentTask } from "../src/services/agentService";
import {
    listProposals,
    getDescriptionProposal,
    approveDescriptionProposal,
} from "../src/services/proposalService";

/* Each checkbox = the exact command Agent Chat understands + the data it fixes. */
const FIELD_OPTIONS = [
    { key: "description", label: "Description", command: "improve description", checks: ["description"] },
    { key: "seo", label: "SEO", command: "improve seo", checks: ["seoTitle", "seoDescription"] },
    { key: "images", label: "Image alt text", command: "add alt text", checks: ["alt"] },
    { key: "tags", label: "Tags", command: "improve tags", checks: ["tags"] },
];

/* ---- Server: live collections + full product data ---- */
const stripHtml = (html = "") => html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();

const toProduct = (p) => ({
    id: p.id,
    title: p.title,
    handle: p.handle,
    description: stripHtml(p.descriptionHtml),
    tags: p.tags ?? [],
    seoTitle: p.seo?.title ?? "",
    seoDescription: p.seo?.description ?? "",
    imageUrl: p.featuredMedia?.preview?.image?.url ?? "",
    alt: p.featuredMedia?.preview?.image?.altText ?? "",
});

export const loader = async ({ request }) => {
    const { admin } = await authenticate.admin(request);
    const url = new URL(request.url);
    const ids = (url.searchParams.get("collections") || "").split(",").filter(Boolean);

    const collections = (await getCollections(admin)).nodes;

    const byId = new Map();
    let error = null;
    for (const id of ids) {
        try {
            const items = await getCollectionProductsDetailed(admin, id);
            items.forEach((p) => byId.set(p.id, toProduct(p)));
        } catch (e) {
            error = e.message;
        }
    }

    return { collections, products: [...byId.values()], error };
};

/* ---- Helpers ---- */
const numericId = (gid) => String(gid ?? "").split("/").pop();
const asText = (v) => (typeof v === "string" ? v : v == null ? "" : JSON.stringify(v));
const pick = (o, keys) => keys.map((k) => o?.[k]).find((v) => v != null);
const toList = (res) => (Array.isArray(res) ? res : res?.proposals ?? res?.items ?? []);

const withTimeout = (promise, ms) =>
    Promise.race([
        promise,
        new Promise((_, reject) => setTimeout(() => reject(new Error("TIMEOUT")), ms)),
    ]);

const missingOf = (p) => {
    const description = p?.description ?? "";
    const tags = p?.tags ?? [];
    return {
        description: description.length < 30,
        seoTitle: !p?.seoTitle,
        seoDescription: !p?.seoDescription,
        image: !p?.imageUrl,
        alt: Boolean(p?.imageUrl) && !p?.alt,
        tags: tags.length === 0,
    };
};

const hasAnyMissing = (p) => Object.values(missingOf(p)).some(Boolean);

function liveValue(p, field = "") {
    if (!p) return "";
    const f = field.toLowerCase();
    if (f.includes("tag")) return p.tags.join(", ");
    if (f.includes("alt") || f.includes("image")) return p.alt;
    if (f.includes("seo")) return f.includes("title") ? p.seoTitle : p.seoDescription;
    return p.description;
}

function fieldLabel(field = "") {
    const f = field.toLowerCase();
    if (f.includes("tag")) return "Tags";
    if (f.includes("alt") || f.includes("image")) return "Image alt";
    if (f.includes("seo")) return "SEO";
    return "Description";
}

// Finds the first non-empty string whose key matches, searching nested objects.
const findDeep = (obj, re, depth = 0) => {
    if (!obj || typeof obj !== "object" || depth > 4) return undefined;
    for (const [k, v] of Object.entries(obj)) {
        if (re.test(k) && typeof v === "string" && v.trim()) return v;
    }
    for (const v of Object.values(obj)) {
        const hit = findDeep(v, re, depth + 1);
        if (hit !== undefined) return hit;
    }
    return undefined;
};

function normalizeProposal(p) {
    const after =
        pick(p, ["proposed_value", "new_value", "after", "suggested_value", "proposed_description"]) ??
        findDeep(p, /proposed|suggest|after|new_?(value|desc)/i);
    const before =
        pick(p, ["current_value", "original_value", "before", "old_value"]) ??
        findDeep(p, /current|original|before|old_?(value|desc)/i);

    return {
        id: pick(p, ["id", "_id", "proposal_id"]),
        taskId: pick(p, ["task_id"]),
        productId: String(pick(p, ["product_id", "shopify_product_id"]) ?? ""),
        product: pick(p, ["product_title", "title", "product_name"]) ?? "Product",
        field: pick(p, ["field", "updated_field", "target_field"]) ?? "description",
        before: stripHtml(asText(before)),
        after: stripHtml(asText(after)),
        match: pick(p, ["confidence", "match_score"]),
    };
}

function StatusBadge({ ok, partial, label }) {
    if (ok) return <Badge tone="success">OK</Badge>;
    return <Badge tone={partial ? "attention" : "critical"}>{label}</Badge>;
}

/* ---- Diff table styles (reference UI: grey Before, green After) ---- */
const th = {
    textAlign: "left", padding: "10px 14px", fontSize: 13, fontWeight: 600,
    color: "#616161", background: "#f6f6f7", borderBottom: "1px solid #e1e3e5",
};
const td = { padding: "14px", verticalAlign: "top", fontSize: 14, borderTop: "1px solid #e1e3e5" };
const clamp3 = {
    display: "-webkit-box", WebkitLineClamp: 3, WebkitBoxOrient: "vertical", overflow: "hidden",
};

/* ---- Page ---- */
export default function CollectionsAgentPage() {
    const { collections, products, error } = useLoaderData();
    const [searchParams, setSearchParams] = useSearchParams();
    const revalidator = useRevalidator();

    const selectedCollections = (searchParams.get("collections") || "").split(",").filter(Boolean);
    const [fields, setFields] = useState(["description"]);
    const [onlyMissing, setOnlyMissing] = useState(true);
    const [prompt, setPrompt] = useState("");
    const [rows, setRows] = useState([]);
    const [approved, setApproved] = useState(new Set());
    const [expanded, setExpanded] = useState(new Set());
    const [busy, setBusy] = useState(false);
    const [applying, setApplying] = useState(false);
    const [progress, setProgress] = useState("");
    const [message, setMessage] = useState(null);

    const visibleProducts = onlyMissing ? products.filter(hasAnyMissing) : products;
    const byNumeric = new Map(products.map((p) => [numericId(p.id), p]));
    const byTitle = new Map(products.map((p) => [p.title.toLowerCase(), p]));
    const findLive = (r) => byNumeric.get(numericId(r.productId)) ?? byTitle.get(String(r.product).toLowerCase());

    const productSel = useIndexResourceState(visibleProducts);

    const toggleCollection = (id) => {
        const next = selectedCollections.includes(id)
            ? selectedCollections.filter((c) => c !== id)
            : [...selectedCollections, id];
        setSearchParams(next.length ? { collections: next.join(",") } : {});
        setRows([]);
        setApproved(new Set());
        productSel.clearSelection();
    };

    const toggleField = (key) =>
        setFields((prev) => (prev.includes(key) ? prev.filter((f) => f !== key) : [...prev, key]));

    const toggleApproved = (id) =>
        setApproved((prev) => {
            const next = new Set(prev);
            next.has(id) ? next.delete(id) : next.add(id);
            return next;
        });

    const toggleAllApproved = () =>
        setApproved(approved.size === rows.length ? new Set() : new Set(rows.map((r) => r.id)));

    const toggleExpanded = (id) =>
        setExpanded((prev) => {
            const next = new Set(prev);
            next.has(id) ? next.delete(id) : next.add(id);
            return next;
        });

    const discard = () => {
        setRows([]);
        setApproved(new Set());
    };
    const runPreview = async () => {
        const extra = prompt.trim();

        // One job = one product + one ticked field that is actually missing.
        const jobs = products
            .filter((p) => productSel.selectedResources.includes(p.id))
            .flatMap((p) => {
                const missing = missingOf(p);
                return FIELD_OPTIONS.filter((f) => fields.includes(f.key) && f.checks.some((c) => missing[c]))
                    .map((f) => ({ p, f }));
            });

        if (!jobs.length) {
            setMessage({ tone: "info", text: "Select products that have missing data in the ticked fields." });
            return;
        }

        setBusy(true);
        setMessage(null);
        discard();
        const failed = [];

        try {
            for (let i = 0; i < jobs.length; i += 1) {
                const { p, f } = jobs[i];
                setProgress(`Agent ${i + 1} / ${jobs.length}: ${f.command} - ${p.title}`);

                // Exactly what Agent Chat sends: ONE command, then (optional) a short note.
                const text = `${f.command} for this plant ${p.title}.${extra ? ` Note: ${extra}` : ""}`;

                // Fresh conversation per product, so context never mixes between products.
                const reply = await sendAgentMessage(text, null);
                console.log("AGENT REPLY", text, JSON.stringify(reply));

                const status = String(reply?.status ?? "");
                if (/not_found|error|fail/i.test(status)) {
                    failed.push(`${p.title} (${status})`);
                } else if (!reply || (!reply.conversation_id && !reply.task_id && !reply.reply && !reply.message)) {
                    failed.push(`${p.title} (empty reply)`);
                }
            }

            const wantedIds = new Set(jobs.map((j) => numericId(j.p.id)));
            const wantedTitles = new Set(jobs.map((j) => j.p.title.toLowerCase()));

            const fetchPending = async () => {
                const raw = await listProposals({ status: "pending" });
                return toList(raw)
                    .map(normalizeProposal)
                    .filter(
                        (r) =>
                            r.id &&
                            (wantedIds.has(numericId(r.productId)) || wantedTitles.has(String(r.product).toLowerCase())),
                    );
            };

            // Proposals may be saved a moment after the agent replies: retry up to 5 times.
            let list = [];
            for (let attempt = 0; attempt < 5; attempt += 1) {
                setProgress(`Loading proposals... (${attempt + 1}/5)`);
                list = await fetchPending();
                if (list.length) break;
                await new Promise((r) => setTimeout(r, 2000));
            }
            console.log("PROPOSALS FOUND", list);

            // The list endpoint may return a summary, so load each proposal's full details.
            const detailed = await Promise.all(
                list.map(async (r) => {
                    try {
                        const detail = await getDescriptionProposal(r.id);
                        return {
                            ...r,
                            ...Object.fromEntries(
                                Object.entries(normalizeProposal(detail?.proposal ?? detail)).filter(([, v]) => v),
                            ),
                        };
                    } catch {
                        return r;
                    }
                }),
            );

            setRows(detailed);
            setApproved(new Set(detailed.map((r) => r.id)));

            if (failed.length) {
                setMessage({ tone: "warning", text: `The agent could not handle: ${failed.join(", ")}` });
            } else if (!list.length) {
                setMessage({
                    tone: "info",
                    text: "The agent replied but no pending proposal was found. Check Agent Chat > Pending Proposals.",
                });
            }
        } catch (e) {
            setMessage({ tone: "critical", text: e.friendlyMessage || e.message });
        } finally {
            setProgress("");
            setBusy(false);
        }
    };

    const applyApproved = async () => {
        const chosen = rows.filter((r) => approved.has(r.id));
        if (!chosen.length) return;

        setApplying(true);
        setMessage(null);

        const push = async () => {
            const byTask = new Map();
            for (const r of chosen) {
                const key = r.taskId ?? "";
                byTask.set(key, [...(byTask.get(key) ?? []), r.id]);
            }
            for (const [taskId, ids] of byTask) {
                if (taskId) await confirmAgentTask(taskId, true, null, ids);
                else for (const id of ids) await approveDescriptionProposal(id, {});
            }
        };

        try {
            await withTimeout(push(), 90000);
            setMessage({ tone: "success", text: `${chosen.length} changes applied to Shopify.` });
        } catch (e) {
            if (e.message === "TIMEOUT") {
                setMessage({
                    tone: "warning",
                    text: "The backend is still working. Live data was refreshed - check the Missing badges to confirm.",
                });
            } else {
                setMessage({ tone: "critical", text: e.friendlyMessage || e.message });
                setApplying(false);
                return;
            }
        }

        setRows((prev) => prev.filter((r) => !approved.has(r.id)));
        setApproved(new Set());
        setApplying(false);
        revalidator.revalidate(); // reload live data so Missing flags update
    };

    return (
        <Page title="AI Bulk Field Enrichment Agent">
            <Layout>
                {error && (
                    <Layout.Section>
                        <Banner tone="critical" title="Could not load some collections">{error}</Banner>
                    </Layout.Section>
                )}
                {message && (
                    <Layout.Section>
                        <Banner tone={message.tone} onDismiss={() => setMessage(null)}>{message.text}</Banner>
                    </Layout.Section>
                )}

                <Layout.Section variant="oneThird">
                    <BlockStack gap="400">
                        <Card>
                            <BlockStack gap="200">
                                <Text as="h3" fontWeight="semibold">Target Collections</Text>
                                {collections.map((c) => (
                                    <Checkbox
                                        key={c.id}
                                        label={`${c.title} (${c.productsCount.count})`}
                                        checked={selectedCollections.includes(c.id)}
                                        onChange={() => toggleCollection(c.id)}
                                    />
                                ))}
                                <Text tone="subdued">
                                    {products.length} products loaded, {products.filter(hasAnyMissing).length} with missing data
                                </Text>
                            </BlockStack>
                        </Card>

                        <Card>
                            <BlockStack gap="200">
                                <Text as="h3" fontWeight="semibold">Fields to Auto-Fill</Text>
                                {FIELD_OPTIONS.map((f) => (
                                    <Checkbox
                                        key={f.key}
                                        label={f.label}
                                        checked={fields.includes(f.key)}
                                        onChange={() => toggleField(f.key)}
                                    />
                                ))}
                            </BlockStack>
                        </Card>

                        <Card>
                            <BlockStack gap="300">
                                <TextField
                                    label="Extra instructions (optional)"
                                    value={prompt}
                                    onChange={setPrompt}
                                    multiline={3}
                                    autoComplete="off"
                                    placeholder="e.g. keep it short and friendly"
                                />
                                <Button
                                    variant="primary"
                                    loading={busy}
                                    disabled={!productSel.selectedResources.length || !fields.length || applying}
                                    onClick={runPreview}
                                >
                                    {`Run Agent Preview (${productSel.selectedResources.length})`}
                                </Button>
                                {progress && <Text tone="subdued">{progress}</Text>}
                            </BlockStack>
                        </Card>
                    </BlockStack>
                </Layout.Section>

                <Layout.Section>
                    <BlockStack gap="400">
                        {/* ---- Live products ---- */}
                        <Card padding="0">
                            <BlockStack gap="200">
                                <div style={{ padding: "12px 16px 0" }}>
                                    <InlineStack align="space-between" blockAlign="center">
                                        <Text as="h3" fontWeight="semibold">Live products from Shopify</Text>
                                        <Checkbox
                                            label="Only products with missing data"
                                            checked={onlyMissing}
                                            onChange={(v) => { setOnlyMissing(v); productSel.clearSelection(); }}
                                        />
                                    </InlineStack>
                                </div>
                                <IndexTable
                                    resourceName={{ singular: "product", plural: "products" }}
                                    itemCount={visibleProducts.length}
                                    selectedItemsCount={productSel.allResourcesSelected ? "All" : productSel.selectedResources.length}
                                    onSelectionChange={productSel.handleSelectionChange}
                                    headings={[
                                        { title: "Product" }, { title: "Description" }, { title: "SEO" },
                                        { title: "Image" }, { title: "Tags" },
                                    ]}
                                    emptyState={
                                        <Text tone="subdued">
                                            {selectedCollections.length ? "No products with missing data." : "Tick one or more collections."}
                                        </Text>
                                    }
                                >
                                    {visibleProducts.map((p, index) => {
                                        const m = missingOf(p);
                                        return (
                                            <IndexTable.Row
                                                id={p.id}
                                                key={p.id}
                                                position={index}
                                                selected={productSel.selectedResources.includes(p.id)}
                                            >
                                                <IndexTable.Cell>
                                                    <InlineStack gap="200" blockAlign="center" wrap={false}>
                                                        <Thumbnail source={p.imageUrl || ""} alt={p.title} size="extraSmall" />
                                                        <Text fontWeight="semibold">{p.title}</Text>
                                                    </InlineStack>
                                                </IndexTable.Cell>
                                                <IndexTable.Cell><StatusBadge ok={!m.description} label="Missing" /></IndexTable.Cell>
                                                <IndexTable.Cell>
                                                    <StatusBadge
                                                        ok={!m.seoTitle && !m.seoDescription}
                                                        partial={!(m.seoTitle && m.seoDescription)}
                                                        label="Missing"
                                                    />
                                                </IndexTable.Cell>
                                                <IndexTable.Cell>
                                                    <StatusBadge ok={!m.image && !m.alt} partial={m.alt} label={m.alt ? "No alt" : "Missing"} />
                                                </IndexTable.Cell>
                                                <IndexTable.Cell><StatusBadge ok={!m.tags} label="Missing" /></IndexTable.Cell>
                                            </IndexTable.Row>
                                        );
                                    })}
                                </IndexTable>
                            </BlockStack>
                        </Card>

                        {/* ---- Before vs. After review ---- */}
                        <Card padding="0">
                            <div style={{ padding: "14px 16px" }}>
                                <Text as="h3" variant="headingMd">“Before vs. After” Review</Text>
                            </div>

                            {rows.length === 0 ? (
                                <div style={{ padding: "0 16px 16px" }}>
                                    <Text tone="subdued">Select products, then click Run Agent Preview.</Text>
                                </div>
                            ) : (
                                <div style={{ overflowX: "auto" }}>
                                    <table style={{ width: "100%", borderCollapse: "collapse", tableLayout: "fixed", minWidth: 720 }}>
                                        <thead>
                                            <tr>
                                                <th style={{ ...th, width: 44 }}>
                                                    <input
                                                        type="checkbox"
                                                        checked={approved.size === rows.length}
                                                        onChange={toggleAllApproved}
                                                        aria-label="Select all"
                                                    />
                                                </th>
                                                <th style={{ ...th, width: "22%" }}>Product</th>
                                                <th style={{ ...th, width: "30%" }}>Before</th>
                                                <th style={th}>After</th>
                                                <th style={{ ...th, width: 110 }}>Field</th>
                                            </tr>
                                        </thead>
                                        <tbody>
                                            {rows.map((r) => {
                                                const live = findLive(r);
                                                const before = r.before || liveValue(live, r.field);
                                                const isOpen = expanded.has(r.id);
                                                const isLong = (r.after ?? "").length > 160;
                                                return (
                                                    <tr key={r.id}>
                                                        <td style={td}>
                                                            <input
                                                                type="checkbox"
                                                                checked={approved.has(r.id)}
                                                                onChange={() => toggleApproved(r.id)}
                                                                aria-label={`Approve ${r.product}`}
                                                            />
                                                        </td>
                                                        <td style={td}>
                                                            <InlineStack gap="200" blockAlign="start" wrap={false}>
                                                                <Thumbnail source={live?.imageUrl || ""} alt={r.product} size="small" />
                                                                <Text fontWeight="semibold">{live?.title ?? r.product}</Text>
                                                            </InlineStack>
                                                        </td>
                                                        <td style={{ ...td, background: "#f6f6f7", color: before ? "inherit" : "#8a8a8a" }}>
                                                            <div style={isOpen ? undefined : clamp3}>{before || "(empty)"}</div>
                                                        </td>
                                                        <td style={{ ...td, background: "#e3f1df" }}>
                                                            <div style={isOpen ? undefined : clamp3}>{r.after || "(no text returned)"}</div>
                                                            {isLong && (
                                                                <Button variant="plain" onClick={() => toggleExpanded(r.id)}>
                                                                    {isOpen ? "Show less" : "Show more"}
                                                                </Button>
                                                            )}
                                                        </td>
                                                        <td style={td}>
                                                            <Badge tone="success">{fieldLabel(r.field)}</Badge>
                                                        </td>
                                                    </tr>
                                                );
                                            })}
                                        </tbody>
                                    </table>
                                </div>
                            )}

                            {/* Footer bar */}
                            <div style={{ padding: "12px 16px", borderTop: "1px solid #e1e3e5" }}>
                                <InlineStack align="space-between" blockAlign="center">
                                    <Button onClick={discard} disabled={!rows.length || applying}>Discard</Button>
                                    <InlineStack gap="300" blockAlign="center">
                                        {applying && <Text tone="subdued">Applying to Shopify...</Text>}
                                        <Button
                                            variant="primary"
                                            loading={applying}
                                            disabled={approved.size === 0}
                                            onClick={applyApproved}
                                        >
                                            {`Apply ${approved.size} Approved Changes`}
                                        </Button>
                                    </InlineStack>
                                </InlineStack>
                            </div>
                        </Card>
                    </BlockStack>
                </Layout.Section>
            </Layout>
        </Page>
    );
}