import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Box, Badge, Banner, BlockStack, Button, Card, Checkbox, Collapsible, InlineStack, Modal, ProgressBar, Text, TextField } from "@shopify/polaris";
import { useFetcher, useRevalidator } from "../../services/collections/router";
import { COLLECTION_FIELDS, COLLECTION_PRODUCT_BATCH_SIZE, PRODUCT_FIELD_GROUPS } from "../../services/collections/collectionsConstants";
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
  const proposalsRef = useRef([]);
  useEffect(() => { proposalsRef.current = proposals; }, [proposals]);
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

  const batchStorageKey = shop ? `collection_seo_batch_${shop}` : null;
  const retryStorageKey = shop ? `collection_seo_retry_${shop}` : null;
  const storageKey = shop ? `collection_seo_job_${shop}` : null;
  const { collections, products, history, historyError } = workspace;
  const batchSize = COLLECTION_PRODUCT_BATCH_SIZE;
  const collectionKey = useMemo(() => collections.map((c) => c.id).sort().join(","), [collections]);
  const isBatched = includeProducts && products.length > batchSize;
  const totalBatches = isBatched ? Math.ceil(products.length / batchSize) : 1;

  const [batchState, setBatchState] = useState(null);
  const batchStateRef = useRef(null);
  const [skippedNoticesOpen, setSkippedNoticesOpen] = useState(false);
  const [failureDetailsOpen, setFailureDetailsOpen] = useState(false);
  const [failedRetryState, setFailedRetryState] = useState({ failedProductIds: [], failedFieldsByProduct: {} });
  const failedRetryRef = useRef({ failedProductIds: [], failedFieldsByProduct: {} });

  const updateFailedRetryState = useCallback((next) => {
    const normalized = next || { failedProductIds: [], failedFieldsByProduct: {} };
    failedRetryRef.current = normalized;
    setFailedRetryState(normalized);
    if (retryStorageKey && typeof window !== "undefined") {
      try {
        if ((normalized.failedProductIds || []).length > 0) {
          window.sessionStorage.setItem(retryStorageKey, JSON.stringify({ ...normalized, collectionKey }));
        } else {
          window.sessionStorage.removeItem(retryStorageKey);
        }
      } catch { }
    }
  }, [retryStorageKey, collectionKey]);

  const updateBatchState = useCallback((updater) => {
    setBatchState((prev) => {
      const next = typeof updater === "function" ? updater(prev) : updater;
      batchStateRef.current = next;
      if (batchStorageKey && typeof window !== "undefined") {
        try {
          if (next) window.sessionStorage.setItem(batchStorageKey, JSON.stringify(next));
          else window.sessionStorage.removeItem(batchStorageKey);
        } catch { }
      }
      return next;
    });
  }, [batchStorageKey]);

  const proposing = proposeFetcher.state !== "idle" || preparing || Boolean(jobId);
  const applying = applyFetcher.state !== "idle" || imageApplying;
  const undoing = undoFetcher.state !== "idle";
  const undoingId = undoing ? undoFetcher.formData && safePayload(undoFetcher.formData).auditId : null;

  const clearSavedJob = useCallback(() => {
    if (storageKey && typeof window !== "undefined") {
      try { window.sessionStorage.removeItem(storageKey); } catch { }
    }
  }, [storageKey]);

  const applyProposalResult = (data, { isRetry = false, resolvedIds = [] } = {}) => {
    const resolvedSet = new Set(resolvedIds || []);
    const incomingProposals = (data.proposals || []).filter((p) => !resolvedSet.has(p.id));
    const curBatch = batchStateRef.current;
    const retryMode = isRetry || Boolean(curBatch?.isRetry);
    const batchIds = curBatch?.currentBatchProductIds || [];
    const batchIdSet = new Set(batchIds);

    let nextProposalCount = incomingProposals.length;
    if (retryMode) {
      const incomingIdSet = new Set(incomingProposals.map((p) => p.id));
      const kept = (proposalsRef.current || []).filter((p) => !incomingIdSet.has(p.id));
      const merged = [...kept, ...incomingProposals];
      nextProposalCount = merged.length;
      setProposals(merged);
      setSelected((prev) => {
        const next = new Set(prev);
        for (const p of incomingProposals) next.add(p.id);
        return next;
      });
    } else {
      setProposals(incomingProposals);
      setSelected(new Set(incomingProposals.map((p) => p.id)));
    }

    const failedIds = extractFailedProductIds(data, batchIdSet);
    const failedFieldsMap = extractFailedFieldsByProduct(data, batchIdSet);
    const unresolvedCount = Number(data.auditSummary?.unresolvedFailureCount ?? ((data.auditSummary?.failedCount || 0) + (data.auditSummary?.partialCount || 0))) || failedIds.length;
    const hasProviderFailures = Boolean(unresolvedCount) || Boolean(failedIds.length) || data.status === "partial_success" || (data.statuses || []).some(
      (s) => s.statusCode === "generation_failed" || s.statusCode === "lookup_failed" || s.statusCode === "partial",
    );
    const filteredWarnings = (data.warnings || []).filter(
      (w) => hasProviderFailures || !String(w || "").startsWith("No AI text was produced"),
    );
    setWarnings((prev) => (retryMode ? [...new Set([...(prev || []).filter((w) => !String(w).startsWith("No AI text")), ...filteredWarnings])] : [...new Set(filteredWarnings)]));
    setAuditSummary(data.auditSummary || null);
    const hasCatLookupErr = (data.statuses || []).some(
      (s) => s.statusCode === "lookup_failed" || (s.kept || []).some((k) => k.field === "category" && String(k.reason || "").toLowerCase().includes("lookup failed")),
    );
    setNeedsCategoryRetry(hasCatLookupErr);

    const retriedIds = batchIds.length
      ? batchIds
      : Object.keys(lastPayloadRef.current?.retryFieldsByProduct || failedRetryRef.current?.failedFieldsByProduct || {});
    if (retryMode) {
      const mergedRetry = mergeRetryFailureState(
        failedRetryRef.current,
        retriedIds,
        lastPayloadRef.current?.retryFieldsByProduct || curBatch?.retryFieldsByProduct || null,
        failedIds,
        failedFieldsMap,
        incomingProposals,
      );
      updateFailedRetryState(mergedRetry);
    } else {
      updateFailedRetryState({ failedProductIds: failedIds, failedFieldsByProduct: failedFieldsMap });
    }

    if (isBatched && curBatch) {
      const effectiveFailedIds = failedRetryRef.current?.failedProductIds || failedIds;
      const failedSet = new Set(effectiveFailedIds);
      const prevProcessed = new Set(curBatch.processedProductIds || []);
      for (const pid of batchIds) {
        if (!failedSet.has(pid)) prevProcessed.add(pid);
      }
      const nextStatus = nextProposalCount > 0
        ? "awaiting_approval"
        : effectiveFailedIds.length > 0
          ? "failed"
          : (curBatch.batchIndex + 1 < totalBatches ? "ready_for_next" : "completed");
      updateBatchState({
        ...curBatch,
        status: nextStatus,
        isRetry: false,
        retryFieldsByProduct: null,
        failedProductIds: effectiveFailedIds,
        processedProductIds: Array.from(prevProcessed),
        activeJobId: nextStatus === "awaiting_approval" ? curBatch.activeJobId : null,
      });
      if (nextStatus !== "awaiting_approval") {
        clearSavedJob();
      }
    }

    const count = retryMode ? nextProposalCount : incomingProposals.length;
    const displayFailedCount = (failedRetryRef.current?.failedProductIds || []).length;
    const actualFailedCount = displayFailedCount || unresolvedCount || failedIds.length;
    const stillHasFailures = actualFailedCount > 0;
    const alreadyGoodCount = data.auditSummary?.alreadyCompleteCount ?? 0;
    if (data.status === "waiting_for_ai_provider") {
      setNotice({
        tone: "warning",
        title: "Waiting for AI provider",
        text: data.estimatedResumeAt
          ? `All AI models are cooling down. Estimated resume: ${new Date(data.estimatedResumeAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}.`
          : "All AI models are cooling down. You can resume when ready.",
      });
    } else {
      setNotice(
        count && stillHasFailures
          ? {
              tone: "warning",
              title: `Partial completion: ${count} proposal(s) ready, ${actualFailedCount} product(s) failed`,
              text: "Review ready proposals or retry only the failed products/fields below.",
            }
          : count
            ? { tone: "success", title: `Done: ${count} proposals ready` }
            : !stillHasFailures
              ? { tone: "info", title: `Nothing to change - ${alreadyGoodCount} products already look good` }
              : {
                  tone: "critical",
                  title: `Generation failed for ${displayFailedCount || unresolvedCount || "selected"} product(s)`,
                  text: "No proposals were generated - check the details below and retry failed products.",
                },
      );
    }
    if (!stillHasFailures && data.status !== "waiting_for_ai_provider") {
      setCategorySkipInfo(null);
      setNeedsCategoryRetry(false);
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

  // resume saved jobId and batchState from sessionStorage on load
  useEffect(() => {
    if ((!storageKey && !batchStorageKey) || typeof window === "undefined") return;
    let saved = null;
    let savedBatch = null;
    try { saved = storageKey ? window.sessionStorage.getItem(storageKey) : null; } catch { }
    try {
      const rawBatch = batchStorageKey ? window.sessionStorage.getItem(batchStorageKey) : null;
      if (rawBatch) savedBatch = JSON.parse(rawBatch);
    } catch { }

    if (savedBatch && savedBatch.collectionKey === collectionKey) {
      setBatchState(savedBatch);
      batchStateRef.current = savedBatch;
    } else if (savedBatch && savedBatch.collectionKey !== collectionKey) {
      updateBatchState(null);
      savedBatch = null;
    }

    try {
      const rawRetry = retryStorageKey ? window.sessionStorage.getItem(retryStorageKey) : null;
      if (rawRetry) {
        const parsedRetry = JSON.parse(rawRetry);
        if (parsedRetry && parsedRetry.collectionKey === collectionKey) {
          updateFailedRetryState({
            failedProductIds: parsedRetry.failedProductIds || [],
            failedFieldsByProduct: parsedRetry.failedFieldsByProduct || {},
          });
        } else {
          updateFailedRetryState({ failedProductIds: [], failedFieldsByProduct: {} });
        }
      }
    } catch { }

    const targetJobId = saved || savedBatch?.activeJobId;
    if (!targetJobId) return;
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    (async () => {
      const st = await statusSubmit("propose_status", { jobId: targetJobId });
      if (ctrl.signal.aborted) return;
      if (st?.status === "queued" || st?.status === "running") {
        setJobId(targetJobId);
        setJobProgress(st.progress || { totalCollections: collections.length, completedCollections: 0, totalProducts: products.length, completedProducts: 0, currentCollection: "" });
      } else if (st?.status === "completed" || st?.status === "partial_success") {
        const res = await fetchAllJobResults(targetJobId, ctrl.signal);
        if (!ctrl.signal.aborted && res && !res.error && !res.gatewayTimeout) {
          applyProposalResult(res, {
            isRetry: Boolean(savedBatch?.isRetry),
            resolvedIds: savedBatch?.resolvedProposalIds || [],
          });
          if (!isBatched) clearSavedJob();
        }
      } else if (!st?.gatewayTimeout) {
        if (savedBatch && isBatched && savedBatch.status === "running") {
          updateBatchState({ ...savedBatch, status: "failed", activeJobId: null });
        }
        clearSavedJob();
      }
    })().catch(() => { });
    return () => ctrl.abort();
  }, [storageKey, batchStorageKey, collectionKey]);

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

        if (data?.status === "completed" || data?.status === "partial_success") {
          fetchingResults = true;
          clearInterval(timer);
          const result = await fetchAllJobResults(jobId, ctrl.signal);
          if (!active) return;
          setJobId(null);
          setJobProgress(null);
          if (result?.gatewayTimeout || result?.error) {
            setNotice({ tone: "critical", title: "Could not load proposals", text: result?.error || "Temporary gateway timeout. Reload page to retry." });
          } else {
            applyProposalResult(result, { isRetry: Boolean(lastPayloadRef.current?.retryFieldsByProduct) });
            if (!isBatched) clearSavedJob();
          }
        } else if (data?.status === "failed") {
          setJobId(null);
          setJobProgress(null);
          clearSavedJob();
          if (isBatched && batchStateRef.current) {
            updateBatchState({ ...batchStateRef.current, status: "failed", activeJobId: null });
          }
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
    setProposals((prev) => {
      const remaining = prev.filter((p) => !verifiedIds.has(p.id));
      if (isBatched && batchStateRef.current) {
        const cur = batchStateRef.current;
        const resolved = Array.from(new Set([...(cur.resolvedProposalIds || []), ...verifiedIds]));
        const hasUnresolvedFailures = (cur.failedProductIds || []).length > 0;
        const nextStatus = remaining.length === 0
          ? (hasUnresolvedFailures ? "failed" : (cur.batchIndex + 1 < totalBatches ? "ready_for_next" : "completed"))
          : cur.status;
        updateBatchState({
          ...cur,
          status: nextStatus,
          resolvedProposalIds: resolved,
          activeJobId: nextStatus === "awaiting_approval" ? cur.activeJobId : null,
        });
        if (nextStatus !== "awaiting_approval") clearSavedJob();
      }
      return remaining;
    });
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

  const runBatch = async (targetProducts, batchIndex = 0, { isRetry = false, resetProcessed = false, retryFieldsByProduct = null } = {}) => {
    if (generatingRef.current) return;
    if (isBatched && !isRetry && proposals.length > 0) return;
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

      const targetIds = targetProducts.map((p) => p.id);
      if (isBatched) {
        const prev = resetProcessed ? null : batchStateRef.current;
        updateBatchState({
          collectionKey,
          batchIndex,
          totalBatches,
          totalProducts: products.length,
          status: "running",
          processedProductIds: prev?.processedProductIds || [],
          failedProductIds: isRetry ? (prev?.failedProductIds || []) : [],
          resolvedProposalIds: isRetry ? (prev?.resolvedProposalIds || []) : [],
          currentBatchProductIds: targetIds,
          activeJobId: null,
          isRetry,
          retryFieldsByProduct: isRetry ? retryFieldsByProduct : null,
        });
      }

      const rawSelectedProductFields = includeProducts ? expandProductFields(productGroups) : [];
      const retryFieldUnion = retryFieldsByProduct
        ? Array.from(new Set(Object.values(retryFieldsByProduct).flat())).filter((f) => rawSelectedProductFields.includes(f))
        : null;
      const selectedProductFields = retryFieldUnion && retryFieldUnion.length ? retryFieldUnion : rawSelectedProductFields;
      const candidatesById = {};
      const isMissingCat = (p) => !p.category || !p.category.id || String(p.category.id).endsWith("/na") || String(p.category.name || "").trim().toLowerCase() === "uncategorized";

      if (includeProducts && selectedProductFields.includes("category") && targetProducts.length > 0) {
        const eligibleCatProducts = targetProducts.filter(isMissingCat);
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
        ? targetProducts.map((p) => ({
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

      const effectiveCollectionFields = (!isRetry && (!isBatched || batchIndex === 0)) ? [...collectionFields] : [];
      const payload = {
        clientRequestId,
        collectionIds: collections.map((c) => c.id),
        collections: collections.map((c) => ({
          id: c.id, title: c.title, handle: c.handle, descriptionHtml: c.descriptionHtml,
          seoTitle: c.seoTitle, seoDescription: c.seoDescription,
        })),
        products: slimProducts,
        candidatesById,
        collectionFields: effectiveCollectionFields,
        includeProducts,
        productFields: selectedProductFields,
        ...(retryFieldsByProduct ? { retryFieldsByProduct } : {}),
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
        if (isBatched && batchStateRef.current) {
          updateBatchState({ ...batchStateRef.current, status: "failed", activeJobId: null });
        }
        setNotice({ tone: "warning", title: "Could not start proposal job", text: "Request timed out while starting. Please try again." });
        return;
      }
      if (startRes?.error) {
        if (isBatched && batchStateRef.current) {
          updateBatchState({ ...batchStateRef.current, status: "failed", activeJobId: null });
        }
        setNotice({ tone: "critical", title: "Could not start proposal job", text: startRes.error });
        return;
      }
      if (startRes?.jobId) {
        pollRetriesRef.current = 0;
        if (storageKey && typeof window !== "undefined") {
          try { window.sessionStorage.setItem(storageKey, startRes.jobId); } catch { }
        }
        if (isBatched && batchStateRef.current) {
          updateBatchState({ ...batchStateRef.current, activeJobId: startRes.jobId });
        }
        setJobId(startRes.jobId);
        setJobProgress({
          totalCollections: collections.length,
          completedCollections: 0,
          totalProducts: includeProducts ? targetProducts.length : 0,
          completedProducts: 0,
          currentCollection: "",
        });
      }
    } finally {
      generatingRef.current = false;
    }
  };

  const generate = async () => {
    if (isBatched && proposals.length > 0) return;
    const firstBatch = isBatched ? products.slice(0, batchSize) : products;
    await runBatch(firstBatch, 0, { isRetry: false, resetProcessed: true });
  };

  const nextBatch = async () => {
    if (!isBatched || proposals.length > 0 || proposing || applying) return;
    const cur = batchStateRef.current;
    const nextIdx = (cur?.batchIndex ?? 0) + 1;
    if (nextIdx >= totalBatches) return;
    const processedSet = new Set(cur?.processedProductIds || []);
    const slice = products
      .slice(nextIdx * batchSize, (nextIdx + 1) * batchSize)
      .filter((p) => !processedSet.has(p.id));
    if (!slice.length) {
      const nextStatus = nextIdx + 1 < totalBatches ? "ready_for_next" : "completed";
      updateBatchState({ ...cur, batchIndex: nextIdx, status: nextStatus, activeJobId: null });
      return;
    }
    await runBatch(slice, nextIdx, { isRetry: false });
  };

  const retryCurrentBatch = async () => {
    if (!isBatched || proposing || applying) return;
    const cur = batchStateRef.current;
    const idx = cur?.batchIndex ?? 0;
    const processedSet = new Set(cur?.processedProductIds || []);
    const slice = products
      .slice(idx * batchSize, (idx + 1) * batchSize)
      .filter((p) => !processedSet.has(p.id));
    if (!slice.length) return;
    await runBatch(slice, idx, { isRetry: false });
  };

  const categoryFailedIds = useMemo(
    () => Object.entries(failedRetryState.failedFieldsByProduct || {})
      .filter(([, fields]) => Array.isArray(fields) && fields.includes("category"))
      .map(([pid]) => pid),
    [failedRetryState],
  );

  const retryCategoryFailed = async () => {
    if (!categoryFailedIds.length || proposing || applying) return;
    const catSet = new Set(categoryFailedIds);
    const catProducts = products.filter((p) => catSet.has(p.id));
    if (!catProducts.length) return;
    const retryFieldsByProduct = Object.fromEntries(catProducts.map((p) => [p.id, ["category"]]));
    await runBatch(catProducts, batchStateRef.current?.batchIndex ?? 0, { isRetry: true, retryFieldsByProduct });
  };

  const retryFailed = async () => {
    const failedIds = (failedRetryRef.current?.failedProductIds?.length
      ? failedRetryRef.current.failedProductIds
      : batchStateRef.current?.failedProductIds) || [];
    if (!failedIds.length || proposing || applying) return;
    const failedSet = new Set(failedIds);
    const failedProducts = products.filter((p) => failedSet.has(p.id));
    if (!failedProducts.length) return;
    const fieldsByProduct = failedRetryRef.current?.failedFieldsByProduct || {};
    const retryFieldsByProduct = Object.keys(fieldsByProduct).length ? fieldsByProduct : null;
    await runBatch(failedProducts, batchStateRef.current?.batchIndex ?? 0, { isRetry: true, retryFieldsByProduct });
  };

  const editProposalTags = (id, tags) => {
    setProposals((prev) => prev.map((p) => (p.id === id && p.field === "tags" ? { ...p, proposed: tags } : p)));
  };

  const discardProposals = () => {
    setProposals([]);
    setSelected(new Set());
    if (isBatched && batchStateRef.current) {
      const cur = batchStateRef.current;
      const hasUnresolvedFailures = (cur.failedProductIds || []).length > 0;
      const nextStatus = hasUnresolvedFailures ? "failed" : (cur.batchIndex + 1 < totalBatches ? "ready_for_next" : "completed");
      updateBatchState({ ...cur, status: nextStatus, activeJobId: null });
      clearSavedJob();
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
          <InlineStack gap="200">
            {proposing ? (
              <Button variant="primary" loading disabled>
                {isBatched
                  ? `Running batch ${(batchState?.batchIndex ?? 0) + 1} of ${totalBatches}...`
                  : "Generating proposals..."}
              </Button>
            ) : !isBatched ? (
              <Button variant="primary" disabled={nothingChosen || applying} onClick={generate}>
                Generate proposals
              </Button>
            ) : !batchState ? (
              <Button variant="primary" disabled={nothingChosen || applying} onClick={generate}>
                {`Generate batch 1 of ${totalBatches}`}
              </Button>
            ) : batchState.status === "ready_for_next" && (batchState.batchIndex ?? 0) + 1 < totalBatches ? (
              <Button variant="primary" disabled={applying || proposals.length > 0} onClick={nextBatch}>
                {`Continue to batch ${batchState.batchIndex + 2} of ${totalBatches}`}
              </Button>
            ) : batchState.status === "failed" ? (
              <Button variant="primary" disabled={applying} onClick={retryCurrentBatch}>
                {`Retry batch ${batchState.batchIndex + 1}`}
              </Button>
            ) : null}
            {!proposing && (failedRetryState.failedProductIds.length > 0 || (batchState?.failedProductIds?.length || 0) > 0) ? (
              <Button disabled={proposing || applying} onClick={retryFailed}>
                {`Retry ${failedRetryState.failedProductIds.length || batchState?.failedProductIds?.length || 0} failed product(s)`}
              </Button>
            ) : null}
          </InlineStack>
          {!proposing && isBatched && batchState && !["running", "awaiting_approval", "failed"].includes(batchState.status) && !(batchState.status === "ready_for_next" && (batchState.batchIndex ?? 0) + 1 < totalBatches) ? (
            <Button onClick={() => updateBatchState(null)}>Start new run</Button>
          ) : null}
          {isBatched && batchState ? (() => {
            const bIdx = batchState.batchIndex ?? 0;
            const startNum = bIdx * batchSize + 1;
            const endNum = Math.min((bIdx + 1) * batchSize, products.length);
            const remainingProducts = Math.max(0, products.length - endNum);
            const hasBatchFailures = (batchState.failedProductIds?.length || 0) > 0 || failedRetryState.failedProductIds.length > 0;
            const statusText = batchState.status === "running"
              ? "Batch running"
              : batchState.status === "awaiting_approval"
                ? (hasBatchFailures
                  ? "Batch partially completed — Waiting for approval and failed-product retry"
                  : "Batch completed - Waiting for approval")
                : batchState.status === "ready_for_next"
                  ? "Batch completed - Ready for next batch"
                  : batchState.status === "failed"
                    ? "Batch failed"
                    : "All batches completed";
            return (
              <BlockStack gap="100">
                <InlineStack gap="200" wrap>
                  <Badge tone="info">{`Batch ${bIdx + 1} of ${totalBatches}`}</Badge>
                  <Badge>{`Products ${startNum}-${endNum} of ${products.length}`}</Badge>
                  <Badge tone={batchState.status === "failed" ? "critical" : batchState.status === "awaiting_approval" ? "attention" : "success"}>
                    {statusText}
                  </Badge>
                  {remainingProducts > 0 ? <Badge>{`Products remaining: ${remainingProducts}`}</Badge> : null}
                </InlineStack>
              </BlockStack>
            );
          })() : null}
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

      {auditSummary ? (() => {
        const completedCount = auditSummary.completedCount ?? 0;
        const alreadyCompleteCount = auditSummary.alreadyCompleteCount ?? 0;
        const partialCount = auditSummary.partialCount ?? 0;
        const failedCount = auditSummary.failedCount ?? 0;
        const unresolvedCount = auditSummary.unresolvedFailureCount ?? (failedCount + partialCount);
        return (
          <Card>
            <InlineStack gap="200" wrap>
              <Badge>{`Unique products: ${auditSummary.totalUniqueProducts ?? 0}`}</Badge>
              <Badge>{`Memberships: ${auditSummary.totalCollectionMemberships ?? 0}`}</Badge>
              <Badge tone="info">{`Proposals: ${auditSummary.totalProposalsGenerated ?? proposals.length}`}</Badge>
              {completedCount > 0 ? <Badge tone="success">{`Completed: ${completedCount}`}</Badge> : null}
              <Badge tone="success">{`Already complete: ${alreadyCompleteCount}`}</Badge>
              {partialCount > 0 ? <Badge tone="attention">{`Partial: ${partialCount}`}</Badge> : null}
              {failedCount > 0 ? <Badge tone="critical">{`Failed: ${failedCount}`}</Badge> : null}
              {unresolvedCount > 0 && (partialCount > 0 || unresolvedCount !== failedCount) ? (
                <Badge tone="warning">{`Unresolved: ${unresolvedCount} (${failedCount} failed + ${partialCount} partial)`}</Badge>
              ) : null}
            </InlineStack>
          </Card>
        );
      })() : null}
      {notice ? <Banner tone={notice.tone} title={notice.title} onDismiss={() => setNotice(null)}>{notice.text}</Banner> : null}
      {(() => {
        const isSkippedMsg = (w) =>
          /\b(skipped|no safe title|left unchanged|already complete|already good|nothing to fix)\b/i.test(String(w || ""));
        const isRealFailure = (w) =>
          !isSkippedMsg(w) && /\b(fail|error|unable|timed out|timeout|unavailable|exception|429|500|502|503|504)\b/i.test(String(w || ""));
        const realFailures = warnings.filter(isRealFailure);
        const skippedNotices = warnings.filter((w) => !isRealFailure(w));
        const hasRealFailureBanner = Boolean(realFailures.length || (needsCategoryRetry && categoryFailedIds.length) || categorySkipInfo);
        const failureCountLabel = realFailures.length || categoryFailedIds.length || categorySkipInfo?.count || 0;
        const retryHandler = needsCategoryRetry && categoryFailedIds.length && !realFailures.length ? retryCategoryFailed : retryFailed;
        return (
          <>
            {hasRealFailureBanner && failureCountLabel > 0 ? (
              <Banner
                tone="critical"
                title={`${failureCountLabel} item(s) encountered issues`}
                action={{
                  content: "Retry failed",
                  disabled: proposing || applying,
                  onAction: retryHandler,
                }}
              >
                <BlockStack gap="150">
                  <Button variant="plain" onClick={() => setFailureDetailsOpen((v) => !v)}>
                    {failureDetailsOpen ? "Hide details" : "Show details"}
                  </Button>
                  <Collapsible open={failureDetailsOpen} id="collection-failure-details">
                    <BlockStack gap="100">
                      {categorySkipInfo?.detail ? (
                        <Text as="p" variant="bodySm" tone="subdued">{categorySkipInfo.detail}</Text>
                      ) : null}
                      {realFailures.map((w) => (
                        <Text key={w} as="p" variant="bodySm" tone="subdued">{w}</Text>
                      ))}
                    </BlockStack>
                  </Collapsible>
                </BlockStack>
              </Banner>
            ) : null}
            {skippedNotices.length > 0 ? (
              <Box>
                <Button variant="plain" onClick={() => setSkippedNoticesOpen((v) => !v)}>
                  {skippedNoticesOpen ? "Hide skipped details" : `View skipped details (${skippedNotices.length})`}
                </Button>
                <Collapsible open={skippedNoticesOpen} id="collection-skipped-notices">
                  <BlockStack gap="150">
                    {skippedNotices.map((w) => (
                      <Text key={w} as="p" variant="bodySm" tone="subdued">{w}</Text>
                    ))}
                  </BlockStack>
                </Collapsible>
              </Box>
            ) : null}
          </>
        );
      })()}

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
              onEditTags={editProposalTags}
            />
            <InlineStack align="space-between">
              <Button onClick={discardProposals}>Discard</Button>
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

function extractFailedProductIds(data, batchIdSet) {
  const ids = new Set();
  for (const cs of data?.collectionStats || []) {
    for (const fp of cs?.failedProducts || []) {
      if (fp?.productId && (!batchIdSet?.size || batchIdSet.has(fp.productId))) {
        ids.add(fp.productId);
      }
    }
  }
  for (const s of data?.statuses || []) {
    const pid = s?.productId || s?.resourceId;
    if ((s?.statusCode === "generation_failed" || s?.statusCode === "lookup_failed" || s?.statusCode === "partial") && pid) {
      if (!batchIdSet?.size || batchIdSet.has(pid)) {
        ids.add(pid);
      }
    }
  }
  return Array.from(ids);
}

function extractFailedFieldsByProduct(data, batchIdSet) {
  const map = {};
  const normalizeField = (f) => (f === "generatedImage" ? "generateImage" : f);
  for (const cs of data?.collectionStats || []) {
    for (const fp of cs?.failedProducts || []) {
      const pid = fp?.productId;
      if (pid && Array.isArray(fp?.failedFields) && fp.failedFields.length && (!batchIdSet?.size || batchIdSet.has(pid))) {
        map[pid] = Array.from(new Set([...(map[pid] || []), ...fp.failedFields.map(normalizeField)]));
      }
    }
  }
  for (const s of data?.statuses || []) {
    const pid = s?.productId || s?.resourceId;
    if ((s?.statusCode === "generation_failed" || s?.statusCode === "lookup_failed" || s?.statusCode === "partial") && pid) {
      if (!batchIdSet?.size || batchIdSet.has(pid)) {
        const fields = Array.isArray(s?.failedFields) && s.failedFields.length
          ? s.failedFields
          : (s?.statusCode === "lookup_failed" ? ["category"] : []);
        if (fields.length) {
          map[pid] = Array.from(new Set([...(map[pid] || []), ...fields.map(normalizeField)]));
        }
      }
    }
  }
  return map;
}

function mergeRetryFailureState(prevState, retriedIds, retriedFieldsByProduct, newFailedIds, newFailedFieldsMap, incomingProposals) {
  const normalizeField = (f) => (f === "generatedImage" ? "generateImage" : f);
  const retriedSet = new Set(retriedIds || []);
  const prevMap = { ...(prevState?.failedFieldsByProduct || {}) };
  const generatedByProduct = {};
  for (const p of incomingProposals || []) {
    if (p?.resourceId && p?.field) {
      if (!generatedByProduct[p.resourceId]) generatedByProduct[p.resourceId] = new Set();
      generatedByProduct[p.resourceId].add(normalizeField(p.field));
    }
  }

  const nextMap = {};
  for (const [pid, fields] of Object.entries(prevMap)) {
    if (!retriedSet.has(pid)) {
      if (Array.isArray(fields) && fields.length) nextMap[pid] = [...fields];
      continue;
    }
    const attemptedRaw = retriedFieldsByProduct?.[pid];
    const attempted = new Set(
      (Array.isArray(attemptedRaw) && attemptedRaw.length ? attemptedRaw : (fields || [])).map(normalizeField),
    );
    const genSet = generatedByProduct[pid] || new Set();
    const keptUnretried = (fields || [])
      .map(normalizeField)
      .filter((f) => !attempted.has(f) && !genSet.has(f));
    const stillFailed = (newFailedFieldsMap?.[pid] || []).map(normalizeField);
    const mergedFields = Array.from(new Set([...keptUnretried, ...stillFailed]));
    if (mergedFields.length) {
      nextMap[pid] = mergedFields;
    }
  }

  for (const [pid, fields] of Object.entries(newFailedFieldsMap || {})) {
    if (!retriedSet.has(pid) && Array.isArray(fields) && fields.length) {
      nextMap[pid] = Array.from(new Set([...(nextMap[pid] || []), ...fields.map(normalizeField)]));
    }
  }

  const prevIds = (prevState?.failedProductIds || []).filter((id) => !retriedSet.has(id) || Boolean(nextMap[id]?.length));
  const mergedIds = Array.from(new Set([...prevIds, ...Object.keys(nextMap), ...(newFailedIds || [])]));
  return { failedProductIds: mergedIds, failedFieldsByProduct: nextMap };
}

function safePayload(formData) {
  try {
    return JSON.parse(String(formData.get("payload") || "{}"));
  } catch {
    return {};
  }
}
