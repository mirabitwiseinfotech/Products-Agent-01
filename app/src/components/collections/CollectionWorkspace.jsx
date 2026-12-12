import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Badge, Banner, BlockStack, Button, Card, Checkbox, Collapsible, InlineStack, Modal, ProgressBar, Text, TextField } from "@shopify/polaris";
import { useFetcher, useRevalidator } from "../../services/collections/router";
import { COLLECTION_FIELDS, PRODUCT_FIELD_GROUPS } from "../../services/collections/collectionsConstants";
import { expandProductFields, submitIntent, toApprovedPayload } from "../../services/collections/collectionsClient";
import { approveGeneratedProductImage } from "../../services/api";
import ProposalReviewTable from "./ProposalReviewTable";
import ComparisonPanel from "./ComparisonPanel";
import HistoryPanel from "./HistoryPanel";

function useAsyncFetcher(key) {
  const fetcher = useFetcher({ key });
  const pendingRef = useRef(null);
  const sawActiveRef = useRef(false);
  const prevDataRef = useRef(fetcher.data);

  useEffect(() => {
    if (fetcher.state !== "idle") {
      sawActiveRef.current = true;
      return;
    }
    if (sawActiveRef.current && pendingRef.current) {
      sawActiveRef.current = false;
      const { resolve, intent } = pendingRef.current;
      pendingRef.current = null;
      if (fetcher.data === prevDataRef.current) {
        resolve({ intent, gatewayTimeout: true, status: 0, error: "Request failed or timed out." });
      } else {
        prevDataRef.current = fetcher.data;
        resolve(fetcher.data);
      }
    }
  }, [fetcher.state, fetcher.data]);

  return useCallback((intent, payload = {}) => {
    return new Promise((resolve) => {
      if (pendingRef.current) {
        pendingRef.current.resolve({ intent: pendingRef.current.intent, error: "Superseded by newer request." });
      }
      sawActiveRef.current = false;
      prevDataRef.current = fetcher.data;
      pendingRef.current = { resolve, intent };
      fetcher.submit({ intent, payload: JSON.stringify(payload) }, { method: "post" });
    });
  }, [fetcher]);
}

function toggleInSet(setter, key) {
  setter((prev) => {
    const next = new Set(prev);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    return next;
  });
}

export default function CollectionWorkspace({ workspace, shop, onClose }) {
  const proposeFetcher = useFetcher();
  const applyFetcher = useFetcher();
  const undoFetcher = useFetcher();
  const catSubmit0 = useAsyncFetcher("cat-prepare-0");
  const catSubmit1 = useAsyncFetcher("cat-prepare-1");
  const startSubmit = useAsyncFetcher("propose-start");
  const statusSubmit = useAsyncFetcher("propose-status");
  const resultSubmit = useAsyncFetcher("propose-result");
  const revalidator = useRevalidator();

  const [collectionFields, setCollectionFields] = useState(() => new Set(["seoTitle", "seoDescription"]));
  const [productGroups, setProductGroups] = useState(
    () => new Set(PRODUCT_FIELD_GROUPS.filter((g) => g.key !== "generateImage" && g.key !== "category").map((g) => g.key)),
  );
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
  const [imageApplying, setImageApplying] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [prepareProgress, setPrepareProgress] = useState(null);
  const [jobId, setJobId] = useState(null);
  const [jobProgress, setJobProgress] = useState(null);
  const [slowNotice, setSlowNotice] = useState(false);
  const [categorySkipInfo, setCategorySkipInfo] = useState(null);
  const [skipDetailOpen, setSkipDetailOpen] = useState(false);
  const [auditSummary, setAuditSummary] = useState(null);
  const [needsCategoryRetry, setNeedsCategoryRetry] = useState(false);
  const lastPayloadRef = useRef(null);
  const pollRetriesRef = useRef(0);
  const abortRef = useRef(null);
  const generatingRef = useRef(false);

  const storageKey = shop ? `collection_seo_job_${shop}` : null;
  const { collections, products, history, historyError } = workspace;
  const proposing = proposeFetcher.state !== "idle" || preparing || Boolean(jobId);
  const applying = applyFetcher.state !== "idle" || imageApplying;
  const undoing = undoFetcher.state !== "idle";
  const undoingId = undoing ? undoFetcher.formData && safePayload(undoFetcher.formData).auditId : null;

  const applyProposalResult = (data) => {
    setProposals(data.proposals || []);
    setSelected(new Set((data.proposals || []).map((p) => p.id)));
    const hasProviderFailures = Boolean(data.auditSummary?.failedCount) || (data.statuses || []).some(
      (s) => s.statusCode === "generation_failed",
    );
    const filteredWarnings = (data.warnings || []).filter(
      (w) => hasProviderFailures || !String(w || "").startsWith("No AI text was produced"),
    );
    setWarnings((prev) => [...new Set([...prev, ...filteredWarnings])]);
    setAuditSummary(data.auditSummary || null);
    const hasCatLookupErr = (data.statuses || []).some(
      (s) => s.statusCode === "lookup_failed" || (s.kept || []).some((k) => k.field === "category" && String(k.reason || "").toLowerCase().includes("lookup failed")),
    );
    setNeedsCategoryRetry(hasCatLookupErr);
    const count = (data.proposals || []).length;
    const alreadyGoodCount = data.auditSummary?.alreadyCompleteCount ?? 0;
    setNotice(
      count
        ? { tone: "success", title: `Done: ${count} proposals ready` }
        : !hasProviderFailures
          ? { tone: "info", title: `Nothing to change - ${alreadyGoodCount} products already look good` }
          : { tone: "info", title: "Nothing to change", text: "No proposals were generated - check the warnings below for details." },
    );
  };

  const clearSavedJob = () => {
    if (storageKey && typeof window !== "undefined") {
      try { window.sessionStorage.removeItem(storageKey); } catch { }
    }
  };

  const fetchAllJobResults = async (targetJobId, signal) => {
    const allProposals = [];
    let firstPage = null;
    let offset = 0;
    const limit = 200;
    while (true) {
      const page = await resultSubmit("propose_result", { jobId: targetJobId, offset, limit });
      if (signal?.aborted) return null;
      if (!page || page.gatewayTimeout || page.error) return page;
      if (!firstPage) firstPage = page;
      allProposals.push(...(page.proposals || []));
      if (!page.hasMore) break;
      offset = page.nextOffset ?? (offset + limit);
    }
    return { ...(firstPage || {}), proposals: allProposals };
  };

  // cleanup on unmount
  useEffect(() => () => { abortRef.current?.abort(); }, []);

  // resume saved jobId from sessionStorage on load
  useEffect(() => {
    if (!storageKey || typeof window === "undefined") return;
    let saved = null;
    try { saved = window.sessionStorage.getItem(storageKey); } catch { }
    if (!saved) return;
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    (async () => {
      const st = await statusSubmit("propose_status", { jobId: saved });
      if (ctrl.signal.aborted) return;
      if (st?.status === "queued" || st?.status === "running") {
        setJobId(saved);
        setJobProgress(st.progress || { totalCollections: collections.length, completedCollections: 0, totalProducts: products.length, completedProducts: 0, currentCollection: "" });
      } else if (st?.status === "completed") {
        const res = await fetchAllJobResults(saved, ctrl.signal);
        if (!ctrl.signal.aborted && res && !res.error && !res.gatewayTimeout) {
          applyProposalResult(res);
          clearSavedJob();
        }
      } else if (!st?.gatewayTimeout) {
        clearSavedJob();
      }
    })().catch(() => { });
    return () => ctrl.abort();
  }, [storageKey]);

  // legacy sync fallback result
  useEffect(() => {
    const data = proposeFetcher.data;
    if (!data || data.intent !== "propose") return;
    if (data.error) {
      setNotice({ tone: "critical", title: "Could not generate proposals", text: data.error });
      return;
    }
    applyProposalResult(data);
  }, [proposeFetcher.data]);

  // poll background job every 2.5 s using 524-safe postIntent
  useEffect(() => {
    if (!jobId) return undefined;
    let active = true;
    let fetchingResults = false;
    const ctrl = new AbortController();

    const tick = async () => {
      if (!active || fetchingResults) return;
      try {
        const data = await statusSubmit("propose_status", { jobId });
        if (!active || fetchingResults) return;
        if (data?.gatewayTimeout) {
          setSlowNotice(true);
          return;
        }
        setSlowNotice(false);
        if (data?.error && !data?.status) {
          pollRetriesRef.current += 1;
          if (pollRetriesRef.current > 3) {
            setJobId(null);
            setJobProgress(null);
            clearSavedJob();
            setNotice({ tone: "critical", title: "Could not check job progress", text: data.error });
          }
          return;
        }
        pollRetriesRef.current = 0;
        if (data?.progress) setJobProgress(data.progress);

        if (data?.status === "completed") {
          fetchingResults = true;
          clearInterval(timer);
          const result = await fetchAllJobResults(jobId, ctrl.signal);
          if (!active) return;
          setJobId(null);
          setJobProgress(null);
          if (result?.gatewayTimeout || result?.error) {
            setNotice({ tone: "critical", title: "Could not load proposals", text: result?.error || "Temporary gateway timeout. Reload page to retry." });
          } else {
            applyProposalResult(result);
            clearSavedJob();
          }
        } else if (data?.status === "failed") {
          setJobId(null);
          setJobProgress(null);
          clearSavedJob();
          setNotice({ tone: "critical", title: "Could not generate proposals", text: data.error || "Background job failed." });
        }
      } catch (err) {
        if (err?.name === "AbortError" || !active) return;
        pollRetriesRef.current += 1;
        if (pollRetriesRef.current > 3) {
          setJobId(null);
          setJobProgress(null);
          setNotice({ tone: "critical", title: "Could not check job progress", text: err?.message || "Polling failed." });
        }
      }
    };

    const timer = setInterval(tick, 2500);
    return () => {
      active = false;
      ctrl.abort();
      clearInterval(timer);
    };
  }, [jobId]);

  // apply finished
  useEffect(() => {
    const data = applyFetcher.data;
    if (!data || data.intent !== "apply") return;
    if (data.error) {
      setNotice({ tone: "critical", title: "Nothing was applied", text: data.error });
      return;
    }
    setGroups(data.groups || []);
    const verifiedIds = new Set(
      (data.groups || []).flatMap((g) => g.items.filter((item) => item.status === "verified").map((item) => item.proposalId)),
    );
    setProposals((prev) => prev.filter((p) => !verifiedIds.has(p.id)));
    setSelected(new Set());
    const { verified, verification_required: needsCheck, failed } = data.summary;
    setNotice({
      tone: failed || needsCheck ? "success" : "success",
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

  const generate = async () => {
    if (generatingRef.current) return;
    generatingRef.current = true;
    try {
      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      setNotice(null);
      setSlowNotice(false);
      setWarnings([]);
      setCategorySkipInfo(null);
      setSkipDetailOpen(false);
      setAuditSummary(null);
      setNeedsCategoryRetry(false);
      setJobId(null);
      setJobProgress(null);

      const selectedProductFields = includeProducts ? expandProductFields(productGroups) : [];
      const candidatesById = {};
      const isMissingCat = (p) => !p.category || !p.category.id || String(p.category.id).endsWith("/na") || String(p.category.name || "").trim().toLowerCase() === "uncategorized";

      if (includeProducts && selectedProductFields.includes("category") && products.length > 0) {
        const eligibleCatProducts = products.filter(isMissingCat);
        if (eligibleCatProducts.length > 0) {
          setPreparing(true);
          setPrepareProgress({ done: 0, total: eligibleCatProducts.length });
          const chunks = [];
          for (let i = 0; i < eligibleCatProducts.length; i += 8) {
            chunks.push(eligibleCatProducts.slice(i, i + 8));
          }
          let cursor = 0;
          let doneCount = 0;
          let skippedCount = 0;
          let firstError = "";

          const runChunk = async (chunk, submitCat) => {
            const slim = chunk.map((p) => ({
              id: p.id, title: p.title, productType: p.productType, vendor: p.vendor,
              tags: p.tags, descriptionHtml: p.descriptionHtml, category: p.category,
            }));
            let lastErr = "";
            for (let attempt = 0; attempt < 3; attempt += 1) {
              if (ctrl.signal.aborted) return;
              const res = await submitCat("category_prepare", { products: slim });
              if (ctrl.signal.aborted) return;
              if (res?.candidatesById) {
                Object.assign(candidatesById, res.candidatesById);
                if (Array.isArray(res.warnings) && res.warnings.length && !firstError) {
                  firstError = res.warnings[0];
                }
                return;
              }
              lastErr = res?.error || (res?.gatewayTimeout ? `Gateway timeout (${res?.status || 524})` : `HTTP ${res?.status || "error"}`);
            }
            skippedCount += chunk.length;
            if (!firstError && lastErr) firstError = lastErr;
          };

          const catSubmitters = [catSubmit0, catSubmit1];
          const workers = Array.from({ length: Math.min(2, chunks.length) }, async (_, workerIdx) => {
            const submitCat = catSubmitters[workerIdx];
            while (cursor < chunks.length && !ctrl.signal.aborted) {
              const idx = cursor;
              cursor += 1;
              try {
                await runChunk(chunks[idx], submitCat);
              } catch (err) {
                if (err?.name === "AbortError") return;
                skippedCount += chunks[idx].length;
                if (!firstError) firstError = err?.message || "Category chunk failed.";
              }
              doneCount += chunks[idx].length;
              if (!ctrl.signal.aborted) {
                setPrepareProgress({ done: Math.min(doneCount, eligibleCatProducts.length), total: eligibleCatProducts.length });
              }
            }
          });
          await Promise.all(workers);
          setPreparing(false);
          setPrepareProgress(null);
          if (ctrl.signal.aborted) return;
          if (skippedCount > 0) {
            setCategorySkipInfo({ count: skippedCount, detail: firstError || "Category lookup timed out." });
          }
        }
      }

      const needDesc = selectedProductFields.includes("descriptionHtml") || selectedProductFields.includes("generateImage") || selectedProductFields.includes("category");
      const needAlt = selectedProductFields.includes("altText");
      const slimProducts = includeProducts
        ? products.map((p) => ({
          id: p.id,
          title: p.title,
          handle: p.handle,
          productType: p.productType,
          vendor: p.vendor,
          tags: p.tags,
          descriptionHtml: needDesc ? p.descriptionHtml : "",
          seoTitle: p.seoTitle,
          seoDescription: p.seoDescription,
          category: p.category,
          hasImages: p.hasImages,
          imageMediaId: p.imageMediaId,
          altText: p.altText,
          media: needAlt
            ? (p.media || [])
            : (p.media || []).slice(0, 3).map((m) => ({ mediaId: m.mediaId, url: "", alt: m.alt || "", position: m.position || 1 })),
          collectionIds: p.collectionIds,
          collectionTitles: p.collectionTitles,
        }))
        : [];

      const clientRequestId = (typeof crypto !== "undefined" && crypto.randomUUID)
        ? crypto.randomUUID()
        : `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

      const payload = {
        clientRequestId,
        collectionIds: collections.map((c) => c.id),
        collections: collections.map((c) => ({
          id: c.id, title: c.title, handle: c.handle, descriptionHtml: c.descriptionHtml,
          seoTitle: c.seoTitle, seoDescription: c.seoDescription,
        })),
        products: slimProducts,
        candidatesById,
        collectionFields: [...collectionFields],
        includeProducts,
        productFields: selectedProductFields,
        onlyMissing,
        fillWeak,
        instructions,
      };
      lastPayloadRef.current = payload;

      let startRes = await startSubmit("propose_start", payload);
      if (!ctrl.signal.aborted && startRes?.gatewayTimeout) {
        setSlowNotice(true);
        startRes = await startSubmit("propose_start", payload);
      }
      setSlowNotice(false);
      if (ctrl.signal.aborted) return;
      if (startRes?.fallbackSync) {
        submitIntent(proposeFetcher, "propose", {
          collectionIds: payload.collectionIds,
          collectionFields: payload.collectionFields,
          includeProducts: payload.includeProducts,
          productFields: payload.productFields,
          onlyMissing: payload.onlyMissing,
          fillWeak: payload.fillWeak,
          instructions: payload.instructions,
        });
        return;
      }
      if (startRes?.gatewayTimeout) {
        setNotice({ tone: "warning", title: "Could not start proposal job", text: "Request timed out while starting. Please try again." });
        return;
      }
      if (startRes?.error) {
        setNotice({ tone: "critical", title: "Could not start proposal job", text: startRes.error });
        return;
      }
      if (startRes?.jobId) {
        pollRetriesRef.current = 0;
        if (storageKey && typeof window !== "undefined") {
          try { window.sessionStorage.setItem(storageKey, startRes.jobId); } catch { }
        }
        setJobId(startRes.jobId);
        setJobProgress({
          totalCollections: collections.length,
          completedCollections: 0,
          totalProducts: includeProducts ? products.length : 0,
          completedProducts: 0,
          currentCollection: "",
        });
      }
    } finally {
      generatingRef.current = false;
    }
  };

  const apply = async () => {
    setConfirmOpen(false);
    setNotice(null);
    const imageProposals = selectedProposals.filter((proposal) => proposal.field === "generatedImage");
    const productProposals = selectedProposals.filter((proposal) => proposal.field !== "generatedImage");
    const imageResults = [];

    if (imageProposals.length) {
      setImageApplying(true);
      let cursor = 0;
      const results = new Array(imageProposals.length);
      const workers = Array.from({ length: Math.min(3, imageProposals.length) }, async () => {
        while (cursor < imageProposals.length) {
          const index = cursor;
          cursor += 1;
          const proposal = imageProposals[index];
          try {
            const result = await approveGeneratedProductImage(
              proposal.proposed?.imageId,
              proposal.resourceId,
              { requireEmptyProduct: true, altText: proposal.proposed?.altText },
            );
            results[index] = { proposal, result, error: null };
          } catch (error) {
            results[index] = { proposal, result: null, error: error.message || "Image upload failed." };
          }
        }
      });
      await Promise.all(workers);
      setImageApplying(false);
      imageResults.push(...results.map(({ proposal, result, error }) => ({
        ...toApprovedPayload([proposal])[0],
        result,
        error,
      })));
    }

    submitIntent(applyFetcher, "apply", {
      proposals: toApprovedPayload(productProposals),
      imageResults,
    });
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
          {preparing && prepareProgress ? (
            <BlockStack gap="150">
              <ProgressBar
                progress={prepareProgress.total > 0 ? Math.min(100, Math.round((prepareProgress.done / prepareProgress.total) * 100)) : 0}
                size="small"
              />
              <Text as="span" tone="subdued" variant="bodySm">
                {`Preparing categories ${prepareProgress.done} / ${prepareProgress.total}`}
              </Text>
            </BlockStack>
          ) : null}
          {jobId && jobProgress ? (
            <BlockStack gap="150">
              <ProgressBar
                progress={
                  jobProgress.totalProducts > 0
                    ? Math.min(100, Math.round((jobProgress.completedProducts / jobProgress.totalProducts) * 100))
                    : jobProgress.totalCollections > 0
                      ? Math.min(100, Math.round((jobProgress.completedCollections / jobProgress.totalCollections) * 100))
                      : 0
                }
                size="small"
              />
              <Text as="span" tone="subdued" variant="bodySm">
                {`Collection ${Math.min(jobProgress.completedCollections + 1, Math.max(1, jobProgress.totalCollections))} of ${jobProgress.totalCollections}, products ${jobProgress.completedProducts}/${jobProgress.totalProducts}${jobProgress.currentCollection ? ` (${jobProgress.currentCollection})` : ""}`}
              </Text>
              <Text as="span" tone="subdued" variant="bodySm">
                {`Working on ${collections.length} collections... you can keep this page open`}
              </Text>
            </BlockStack>
          ) : null}
          {slowNotice ? (
            <Banner tone="info" title="Taking longer than expected, still working">
              Your job is still running in the background. Waiting for the next status update.
            </Banner>
          ) : null}
        </BlockStack>
      </Card>

      {categorySkipInfo ? (
        <Banner
          tone="warning"
          title={`Category lookup was partly skipped for ${categorySkipInfo.count} product(s) - the backend will check them itself`}
          onDismiss={() => setCategorySkipInfo(null)}
        >
          <BlockStack gap="150">
            <Button variant="plain" onClick={() => setSkipDetailOpen((v) => !v)}>
              {skipDetailOpen ? "Hide details" : "Show details"}
            </Button>
            <Collapsible open={skipDetailOpen} id="category-skip-details">
              <Text as="p" variant="bodySm" tone="subdued">{categorySkipInfo.detail}</Text>
            </Collapsible>
          </BlockStack>
        </Banner>
      ) : null}
      {needsCategoryRetry ? (
        <Banner
          tone="warning"
          title="Some products still had category lookup errors"
          action={{ content: "Retry category check", onAction: generate }}
          onDismiss={() => setNeedsCategoryRetry(false)}
        />
      ) : null}
      {auditSummary ? (
        <Card>
          <InlineStack gap="200" wrap>
            <Badge>{`Unique products: ${auditSummary.totalUniqueProducts ?? 0}`}</Badge>
            <Badge>{`Memberships: ${auditSummary.totalCollectionMemberships ?? 0}`}</Badge>
            <Badge tone="info">{`Proposals: ${auditSummary.totalProposalsGenerated ?? proposals.length}`}</Badge>
            <Badge tone="success">{`Already complete: ${auditSummary.alreadyCompleteCount ?? 0}`}</Badge>
            {auditSummary.failedCount ? <Badge tone="critical">{`Failed: ${auditSummary.failedCount}`}</Badge> : null}
          </InlineStack>
        </Card>
      ) : null}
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
