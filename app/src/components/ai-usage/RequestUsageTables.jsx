import { useEffect, useRef, useState } from "react";
import {
  Badge, Banner, BlockStack, Button, InlineStack, Modal, Pagination, Select, Spinner, Text,
} from "@shopify/polaris";
import { Cpu, ListChecks } from "lucide-react";
import DataCardTable from "../common/DataCardTable";
import SectionTitle from "../common/SectionTitle";
import { fetchUsageJson, getLastUsageEventTime, invalidateUsageCache } from "./usageClient";

const PAGE_SIZE = 25;
const nf = new Intl.NumberFormat("en-US", { maximumFractionDigits: 4 });
const PERIODS = [
  { label: "Today", value: "1" },
  { label: "Last 7 days", value: "7" },
  { label: "Last 30 days", value: "30" },
  { label: "Last 90 days", value: "90" },
];
const TONES = { success: "success", partial: "warning", failed: "critical" };

const when = (iso) => (iso ? new Date(iso).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "-");
const status = (value) => <Badge tone={TONES[value]}>{value}</Badge>;
const short = (text) => (text.length > 35 ? `${text.slice(0, 35)}...` : text);

const CALL_COLUMNS = [
  { title: "Time" }, { title: "Agent" }, { title: "Model" }, { title: "Tokens in / out", numeric: true },
  { title: "Images", numeric: true }, { title: "Credits", numeric: true }, { title: "Status" },
];

const callRow = (c) => [
  when(c.created_at), c.agent.split(".").pop(),
  `${String(c.model).split("/").pop()}${c.key_source === "merchant" ? " (your key)" : ""}`,
  `${nf.format(c.input_tokens)} / ${nf.format(c.output_tokens)}`,
  nf.format(c.images), nf.format(c.credits), status(c.success ? "success" : "failed"),
];

function Pager({ page, total, onChange }) {
  if (total <= PAGE_SIZE) return null;
  return (
    <Pagination
      label={`Page ${page} of ${Math.ceil(total / PAGE_SIZE)}`}
      hasPrevious={page > 1}
      hasNext={page * PAGE_SIZE < total}
      onPrevious={() => onChange(page - 1)}
      onNext={() => onChange(page + 1)}
    />
  );
}

export default function RequestUsageTables() {
  const [days, setDays] = useState("30");
  const [requestPage, setRequestPage] = useState(1);
  const [callPage, setCallPage] = useState(1);
  const [refresh, setRefresh] = useState(0);
  const [open, setOpen] = useState(null);
  const [reqState, setReqState] = useState({ data: null, loading: true, error: null });
  const [callState, setCallState] = useState({ data: null, loading: true, error: null });
  const lastLoadedAtRef = useRef(0);

  useEffect(() => {
    let cancelled = false;
    const qs = new URLSearchParams({
      only: "requests",
      days,
      tz_offset: String(new Date().getTimezoneOffset()),
      request_page: String(requestPage),
    });
    const url = `/app/ai-requests?${qs}`;

    setReqState((prev) => ({ ...prev, loading: true, error: null }));
    fetchUsageJson(url, { force: false })
      .then((res) => {
        if (!cancelled) {
          lastLoadedAtRef.current = Date.now();
          setReqState({ data: res?.requests || null, loading: false, error: res?.error || null });
        }
      })
      .catch(() => {
        if (!cancelled) {
          setReqState((prev) => ({ ...prev, loading: false, error: "Could not load request usage. Please try again." }));
        }
      });

    return () => {
      cancelled = true;
    };
  }, [days, requestPage, refresh]);

  useEffect(() => {
    let cancelled = false;
    const qs = new URLSearchParams({
      only: "calls",
      days,
      tz_offset: String(new Date().getTimezoneOffset()),
      call_page: String(callPage),
    });
    const url = `/app/ai-requests?${qs}`;

    setCallState((prev) => ({ ...prev, loading: true, error: null }));
    fetchUsageJson(url, { force: false })
      .then((res) => {
        if (!cancelled) {
          lastLoadedAtRef.current = Date.now();
          setCallState({ data: res?.calls || null, loading: false, error: res?.error || null });
        }
      })
      .catch(() => {
        if (!cancelled) {
          setCallState((prev) => ({ ...prev, loading: false, error: "Could not load AI call usage. Please try again." }));
        }
      });

    return () => {
      cancelled = true;
    };
  }, [days, callPage, refresh]);

  useEffect(() => {
    const triggerRefresh = () => {
      invalidateUsageCache("/app/ai-requests");
      setRefresh((n) => n + 1);
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible" && getLastUsageEventTime() > lastLoadedAtRef.current) {
        triggerRefresh();
      }
    };
    const onStorage = (e) => {
      if (e.key === "ai_usage_last_updated") triggerRefresh();
    };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("ai-usage-updated", triggerRefresh);
    window.addEventListener("storage", onStorage);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("ai-usage-updated", triggerRefresh);
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  const requestsData = reqState.data;
  const callsData = callState.data;
  const error = reqState.error || callState.error;
  const loading = reqState.loading || callState.loading;
  const totals = requestsData?.totals;
  const changeDays = (value) => {
    setDays(value);
    setRequestPage(1);
    setCallPage(1);
  };

  const requestRows = (requestsData?.rows || []).map((r) => [
    when(r.created_at),
    <Button variant="plain" textAlign="start" onClick={() => setOpen(r)}>{short(r.request)}</Button>,
    r.agents.map((a) => a.split(".").pop()).join(", ") || "-",
    nf.format(r.ai_calls),
    nf.format(r.total_tokens),
    nf.format(r.images),
    nf.format(r.credits),
    status(r.status),
  ]);

  return (
    <BlockStack gap="400">
      <InlineStack align="space-between" blockAlign="center" wrap>
        <SectionTitle icon={ListChecks} title="Request usage" />
        <InlineStack gap="200" blockAlign="center">
          {loading && <Spinner size="small" accessibilityLabel="Loading request usage" />}
          <Select label="Period" labelInline options={PERIODS} value={days} onChange={changeDays} />
          <Button onClick={() => { invalidateUsageCache("/app/ai-requests"); setRefresh((n) => n + 1); }}>Refresh</Button>
        </InlineStack>
      </InlineStack>

      {error && <Banner tone="warning">{error}</Banner>}

      {totals && (
        <>
          <Text as="p" tone="subdued">
            {nf.format(totals.requests)} requests, {nf.format(totals.ai_calls)} AI calls, {nf.format(totals.images)} images,{" "}
            {nf.format(totals.total_tokens)} tokens, {nf.format(totals.credits)} credits
          </Text>
          <DataCardTable
            icon={ListChecks}
            title="Agent request summary"
            controls={<Pager page={requestPage} total={requestsData.total} onChange={setRequestPage} />}
            resourceName={{ singular: "request", plural: "requests" }}
            columns={[
              { title: "Time" }, { title: "Request" }, { title: "Agents" },
              { title: "AI calls", numeric: true }, { title: "Tokens", numeric: true },
              { title: "Images", numeric: true }, { title: "Credits", numeric: true }, { title: "Status" },
            ]}
            rows={requestRows}
            emptyContent={<Text as="p" tone="subdued">No requests in this period.</Text>}
          />
          <DataCardTable
            icon={Cpu}
            title="Individual AI and image usage"
            controls={<Pager page={callPage} total={callsData?.total || 0} onChange={setCallPage} />}
            resourceName={{ singular: "call", plural: "calls" }}
            columns={CALL_COLUMNS}
            rows={(callsData?.rows || []).map(callRow)}
            emptyContent={<Text as="p" tone="subdued">No AI or image calls in this period.</Text>}
          />
        </>
      )}

      <Modal size="large" open={Boolean(open)} onClose={() => setOpen(null)} title="Request details">
        {open && (
          <Modal.Section>
            <BlockStack gap="300">
              <Text as="p" fontWeight="semibold">{open.request}</Text>
              <Text as="p" tone="subdued">
                {nf.format(open.total_tokens)} tokens, {nf.format(open.images)} images, {nf.format(open.credits)} credits
              </Text>
              <DataCardTable
                title="Calls in this request"
                icon={Cpu}
                columns={CALL_COLUMNS}
                rows={open.calls.map(callRow)}
                emptyContent={<Text as="p" tone="subdued">This request used no AI.</Text>}
              />
            </BlockStack>
          </Modal.Section>
        )}
      </Modal>
    </BlockStack>
  );
}
