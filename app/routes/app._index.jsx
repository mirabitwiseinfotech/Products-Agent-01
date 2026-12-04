import { useState, useEffect, useCallback, useRef } from "react";
import { useLoaderData, useRouteError } from "react-router";
import { boundary } from "@shopify/shopify-app-react-router/server";
import {
  Badge,
  BlockStack,
  Box,
  Button,
  InlineStack,
  Modal,
  Page,
  Text,
} from "@shopify/polaris";
import {
  Bot,
  CheckCircle,
  History,
  MessageSquarePlus,
  RefreshCw,
  Store,
} from "lucide-react";
import { authenticate } from "../shopify.server";
import AgentChat from "../src/components/agent/AgentChat";
import SessionHistorySidebar from "../src/components/agent/SessionHistorySidebar";
import PendingProposalsPanel from "../src/components/agent/PendingProposalsPanel";
import {
  sendAgentMessage,
  confirmAgentTask,
  fetchNextBulkBatch,
  getConversationMessages,
  deleteConversationMessage,
  deleteConversation,
  getAgentHealth,
  testShopifyConnection,
  listStoreConversations,
  listProposals,
  approveDescriptionProposal,
  rejectDescriptionProposal,
  isValidMongoId,
  generateProductReport,
  generateBulkReport,
} from "../src/services/api";

const CONVERSATION_STORAGE_KEY = "shopify-agent-conversation-id";

function getConversationStorageKey(shop) {
  return shop ? `${CONVERSATION_STORAGE_KEY}_${shop}` : CONVERSATION_STORAGE_KEY;
}

function generateUniqueConversationId() {
  if (typeof crypto !== "undefined" && crypto.randomUUID) {
    return `conv_${crypto.randomUUID().replace(/-/g, "").slice(0, 16)}`;
  }
  return `conv_${Date.now()}_${Math.random().toString(36).slice(2, 9)}`;
}

function getFriendlyErrorMessage(error, action = "request") {
  const status = error?.response?.status;
  const backendDetail = error?.response?.data?.detail;

  if (
    (status === 409 || status >= 500) &&
    typeof backendDetail === "string" &&
    backendDetail.trim()
  ) {
    return backendDetail;
  }
  if (status === 404) {
    return "I couldn't find that product or resource. Check the product ID and try again.";
  }
  if (status === 400 || status === 422) {
    return "I couldn't validate that request. Please check the details and try again.";
  }
  if (status === 401 || status === 403) {
    return "The connected Shopify account needs attention. Please check the store connection and permissions.";
  }
  if (status === 429) {
    return "A connected service is receiving too many requests. Please try again in a little while.";
  }
  if (status >= 500) {
    return `I couldn't complete this ${action} because a backend service returned an error. Please check backend logs and try again.`;
  }
  if (!error?.response) {
    return error?.friendlyMessage || "Cannot reach the Python backend server. Please ensure it is running and reachable.";
  }
  return `I couldn't complete this ${action}. Please try again.`;
}

export const loader = async ({ request }) => {
  const { session } = await authenticate.admin(request);
  return {
    shop: session?.shop || "",
  };
};

export default function AgentChatPage() {
  const { shop } = useLoaderData();

  const [conversationId, setConversationId] = useState("");
  const [recentConversations, setRecentConversations] = useState([]);
  const [messages, setMessages] = useState([]);
  const [loading, setLoading] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [nextBatchLoading, setNextBatchLoading] = useState(false);
  const [error, setError] = useState(null);
  const [isHealthy, setIsHealthy] = useState(true);
  const [shopifyStatus, setShopifyStatus] = useState("connected");
  const [shopifyError, setShopifyError] = useState(null);

  // 3-Column sidebar states
  const [leftSidebarCollapsed, setLeftSidebarCollapsed] = useState(false);
  const [pendingProposals, setPendingProposals] = useState([]);
  const [proposalsLoading, setProposalsLoading] = useState(false);
  const [proposalsTotal, setProposalsTotal] = useState(0);
  const [proposalsError, setProposalsError] = useState(null);
  const [proposalActionLoading, setProposalActionLoading] = useState(false);
  const [messageToDelete, setMessageToDelete] = useState(null);
  const [deletingMessage, setDeletingMessage] = useState(false);

  // Responsive layout state
  const [viewportWidth, setViewportWidth] = useState(
    1400,
  );
  const [mobilePanel, setMobilePanel] = useState("chat"); // 'history' | 'chat' | 'proposals'

  useEffect(() => {
    if (typeof window === "undefined") return;
    const handleResize = () => setViewportWidth(window.innerWidth);
    handleResize();
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, []);

  // Breakpoints: mobile < 768, tablet 768–1199, desktop >= 1200
  const isMobile = viewportWidth < 768;
  const isTablet = viewportWidth >= 768 && viewportWidth < 1200;
  const isDesktop = viewportWidth >= 1200;

  const historyRequestIdRef = useRef(0);
  const activeAbortRef = useRef(null);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const saved = window.localStorage.getItem(getConversationStorageKey(shop));
    if (saved) {
      setConversationId(saved);
    } else {
      const fresh = generateUniqueConversationId();
      window.localStorage.setItem(getConversationStorageKey(shop), fresh);
      setConversationId(fresh);
    }
  }, [shop]);

  const checkHealthAndStore = useCallback(async () => {
    try {
      await getAgentHealth();
      setIsHealthy(true);
    } catch {
      setIsHealthy(false);
      return;
    }

    try {
      const res = await testShopifyConnection(shop || null);
      if (res?.connected === false) {
        setShopifyStatus("attention_needed");
        setShopifyError(res?.error || res?.message || "Store connection requires attention.");
      } else {
        setShopifyStatus("connected");
        setShopifyError(null);
      }
    } catch (err) {
      setShopifyStatus("attention_needed");
      setShopifyError(err?.response?.data?.detail || "Could not verify Shopify store connection.");
    }
  }, [shop]);

  const loadConversations = useCallback(async () => {
    try {
      const data = await listStoreConversations(30);
      if (Array.isArray(data?.conversations)) {
        setRecentConversations(data.conversations);
      }
    } catch {
      // Ignore if backend is offline or no conversations exist yet
    }
  }, []);

  const loadProposals = useCallback(async () => {
    try {
      setProposalsLoading(true);
      setProposalsError(null);
      const data = await listProposals({ status: "pending", limit: 50 });
      const list = Array.isArray(data?.proposals)
        ? data.proposals
        : Array.isArray(data)
          ? data
          : null;
      if (list === null) {
        throw new Error("Unexpected response from the proposals endpoint.");
      }
      setPendingProposals(list);
      setProposalsTotal(typeof data?.total === "number" ? data.total : list.length);
    } catch (err) {
      // Keep the last known list, but tell the merchant the load failed instead
      // of silently showing "No Pending Proposals".
      setProposalsError(getFriendlyErrorMessage(err, "loading pending proposals"));
    } finally {
      setProposalsLoading(false);
    }
  }, []);

  const loadHistory = useCallback(async (targetId) => {
    if (!isValidMongoId(targetId)) {
      setMessages([]);
      return;
    }
    if (activeAbortRef.current) {
      activeAbortRef.current.abort();
    }
    const controller = new AbortController();
    activeAbortRef.current = controller;
    const reqId = ++historyRequestIdRef.current;

    try {
      const data = await getConversationMessages(targetId, 50, { signal: controller.signal });
      if (reqId !== historyRequestIdRef.current) return;
      if (Array.isArray(data?.messages)) {
        setMessages(
          data.messages.map((m, idx) => {
            const resolvedResult = m.result || m.data || null;
            return {
              id: m.id || m._id || `${targetId}_${idx}`,
              role: m.role || "agent",
              content: m.content || m.message || "",
              result: resolvedResult,
              taskId: m.task_id || m.taskId || null,
              status: m.status || resolvedResult?.status || null,
              timestamp: m.created_at || m.timestamp || null,
            };
          })
        );
      }
    } catch (err) {
      if (err?.name !== "AbortError") {
        setError(getFriendlyErrorMessage(err, "conversation load"));
      }
    }
  }, []);

  useEffect(() => {
    checkHealthAndStore();
    loadConversations();
    loadProposals();
  }, [checkHealthAndStore, loadConversations, loadProposals]);

  useEffect(() => {
    if (conversationId) {
      loadHistory(conversationId);
    }
  }, [conversationId, loadHistory]);

  const handleNewChat = () => {
    const fresh = generateUniqueConversationId();
    if (typeof window !== "undefined") {
      window.localStorage.setItem(getConversationStorageKey(shop), fresh);
    }
    setConversationId(fresh);
    setMessages([]);
    setError(null);
  };

  const handleSelectConversation = (nextId) => {
    if (!nextId || nextId === conversationId) return;
    if (typeof window !== "undefined") {
      window.localStorage.setItem(getConversationStorageKey(shop), nextId);
    }
    setConversationId(nextId);
    setError(null);
  };
  const handleDeleteConversation = async (targetId) => {
    if (!targetId) return;
    try {
      await deleteConversation(targetId);
      setRecentConversations((prev) =>
        prev.filter((c) => String(c.id || c.conversation_id || c._id) !== String(targetId)),
      );
      if (String(targetId) === String(conversationId)) {
        handleNewChat();
      }
      await loadConversations();
    } catch (err) {
      setError(getFriendlyErrorMessage(err, "delete conversation"));
    }
  };
  const handleConfirmDeleteMessage = async () => {
    if (!messageToDelete) return;
    try {
      setDeletingMessage(true);
      const targetId = messageToDelete.id;
      let deletedIds = [targetId];
      let conversationEmpty = false;

      if (conversationId && targetId && !String(targetId).startsWith("local_")) {
        const res = await deleteConversationMessage(conversationId, targetId);
        if (res?.deleted_ids && Array.isArray(res.deleted_ids)) {
          deletedIds = res.deleted_ids;
        }
        if (res?.conversation_empty) {
          conversationEmpty = true;
        }
      } else {
        const targetIdx = messages.findIndex((m) => m.id === targetId);
        if (targetIdx !== -1 && messages[targetIdx]?.role === "merchant" && messages[targetIdx + 1]?.role === "agent") {
          deletedIds.push(messages[targetIdx + 1].id);
        }
      }

      // Remove both merchant request and agent response immediately from the chat UI
      const remainingMessages = messages.filter((m) => !deletedIds.includes(m.id));
      setMessages(remainingMessages);

      // Refresh Session History sidebar
      await loadConversations();

      // If conversation has no remaining messages, start a fresh new chat; otherwise reload history
      if (conversationEmpty || remainingMessages.length === 0) {
        handleNewChat();
      } else if (conversationId) {
        await loadHistory(conversationId);
      }

      setMessageToDelete(null);
    } catch (err) {
      setError(getFriendlyErrorMessage(err, "delete message"));
    } finally {
      setDeletingMessage(false);
    }
  };

  const handleSendMessage = async (text, options = {}) => {
    if (!text?.trim() || loading) return;
    setError(null);

    const userMsg = {
      id: `local_user_${Date.now()}`,
      role: "merchant",
      content: text.trim(),
      timestamp: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, userMsg]);
    setLoading(true);

    try {
      const data = await sendAgentMessage(text.trim(), conversationId, options);
      if (data?.conversation_id && data.conversation_id !== conversationId) {
        setConversationId(data.conversation_id);
        if (typeof window !== "undefined") {
          window.localStorage.setItem(getConversationStorageKey(shop), data.conversation_id);
        }
      }

      const agentMsg = {
        id: data?.message_id || `agent_${Date.now()}`,
        role: "agent",
        content:
          data?.response ||
          data?.message ||
          data?.result?.message ||
          (typeof data?.result?.summary === "string" ? data.result.summary : "") ||
          "",
        result: data?.result || data || null,
        taskId: data?.task_id || data?.result?.task_id || null,
        status: data?.status || data?.result?.status || null,
        timestamp: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, agentMsg]);
      loadConversations();
      loadProposals();
    } catch (err) {
      setError(getFriendlyErrorMessage(err, "chat request"));
    } finally {
      setLoading(false);
    }
  };

  const handleBulkReport = async (productIds) => {
    if (!productIds || productIds.length === 0 || loading) return;
    setError(null);

    const userMsg = {
      id: `local_user_${Date.now()}`,
      role: "merchant",
      content: "Improve all issues for all incomplete products",
      timestamp: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, userMsg]);
    setLoading(true);

    try {
      const data = await generateBulkReport(productIds, conversationId);
      const agentMsg = {
        id: `bulk_report_${Date.now()}`,
        role: "agent",
        content: data?.report_markdown || `Bulk inspection report generated for ${productIds.length} products.`,
        result: data,
        timestamp: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, agentMsg]);
      loadConversations();
    } catch (err) {
      setError(getFriendlyErrorMessage(err, "bulk report"));
    } finally {
      setLoading(false);
    }
  };

  const handleViewReport = async (productId, productTitle) => {
    if (!productId || loading) return;
    setError(null);

    const title = productTitle || "product";
    const userMsg = {
      id: `local_user_${Date.now()}`,
      role: "merchant",
      content: `Inspect all issues for ${title}`,
      timestamp: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, userMsg]);
    setLoading(true);

    try {
      const data = await generateProductReport(productId, conversationId);
      const agentMsg = {
        id: `prod_report_${Date.now()}`,
        role: "agent",
        content: data?.report_markdown || `Inspection report for ${title}.`,
        result: data,
        timestamp: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, agentMsg]);
      loadConversations();
    } catch (err) {
      setError(getFriendlyErrorMessage(err, "product report"));
    } finally {
      setLoading(false);
    }
  };

  const handleConfirmTask = async (taskId, approved, proposalId = null, proposalIds = null) => {
    if (confirming) return;
    setConfirming(true);
    setError(null);

    let autoContinue = null;
    try {
      const data = await confirmAgentTask(taskId, approved, proposalId, proposalIds);
      const targetIds = new Set(
        [
          ...(proposalId ? [String(proposalId)] : []),
          ...(Array.isArray(proposalIds) ? proposalIds.map((id) => String(id)) : []),
        ]
      );
      const bulkResult = data?.result?.bulk_approval_result || {};
      const approvedMap = new Map(
        (bulkResult.approved_proposals || bulkResult.approved || [])
          .filter((a) => a?.proposal_id)
          .map((a) => [String(a.proposal_id), a])
      );
      const failedMap = new Map(
        (bulkResult.failed_proposals || bulkResult.failed || [])
          .filter((f) => f?.proposal_id)
          .map((f) => [String(f.proposal_id), f])
      );
      const singleVerified = data?.result?.verified === true || data?.status === "approved";
      const returnedMap = new Map(
        (Array.isArray(data?.result?.proposals) ? data.result.proposals : [])
          .filter((r) => r?.proposal_id)
          .map((r) => [String(r.proposal_id), r])
      );
      const nextFallbackStatus = approved
        ? (singleVerified ? "approved" : (data?.result?.approval_status || "failed"))
        : "declined";

      const confirmMsg = {
        id: `confirm_${Date.now()}`,
        role: "agent",
        content: data?.response || data?.message || (approved ? "Proposal decision recorded." : "Proposal rejected."),
        result: data?.result || data || null,
        taskId: data?.task_id || taskId || null,
        status: data?.status || null,
        timestamp: new Date().toISOString(),
      };
      setMessages((prev) => [
        ...prev.map((msg) => {
          const existingProposals = msg?.result?.proposals;
          if (!Array.isArray(existingProposals) || existingProposals.length === 0) {
            return msg;
          }
          const matchesTask = !taskId || msg.taskId === taskId;
          if (!matchesTask && targetIds.size === 0) {
            return msg;
          }
          const updatedProposals = existingProposals.map((p) => {
            const pid = String(p?.proposal_id || p?.id || "");
            if (returnedMap.has(pid) && !failedMap.has(pid)) {
              const returned = returnedMap.get(pid);
              const returnedState = String(returned?.status || returned?.lifecycle_status || returned?.approval_status || "").toLowerCase();
              if (["verified", "approved", "applied", "declined", "rejected"].includes(returnedState)) {
                return { ...p, ...returned };
              }
            }
            if (approvedMap.has(pid)) {
              const info = approvedMap.get(pid);
              return { ...p, approval_status: "approved", status: "verified", verified: info?.verified !== false };
            }
            if (failedMap.has(pid)) {
              const info = failedMap.get(pid);
              return { ...p, approval_status: "failed", status: "failed", verified: false, error: info?.error };
            }
            if (targetIds.size > 0 ? targetIds.has(pid) : matchesTask && (p?.approval_status === "pending" || !p?.approval_status)) {
              return { ...p, approval_status: nextFallbackStatus, lifecycle_status: approved && singleVerified ? "verified" : nextFallbackStatus, status: approved && singleVerified ? "verified" : nextFallbackStatus, verified: nextFallbackStatus === "approved" };
            }
            return p;
          });
          return {
            ...msg,
            result: {
              ...msg.result,
              proposals: updatedProposals,
            },
          };
        }),
        (() => {
          const hasOriginalCard = prev.some(
            (m) => Array.isArray(m?.result?.proposals) && m.result.proposals.length > 0 && (!taskId || m.taskId === taskId)
          );
          if (!hasOriginalCard || !confirmMsg.result) return confirmMsg;
          const { proposals: _omitProposals, current_proposal_id: _omitCurrent, requires_merchant_approval: _omitReq, ...compactResult } = confirmMsg.result;
          return { ...confirmMsg, result: compactResult };
        })(),
      ]);
      loadConversations();
      loadProposals();
      if (approved && proposalId === "all" && Number(bulkResult.remaining_pending || 0) > 0) {
        const done = new Set([...approvedMap.keys(), ...failedMap.keys()]);
        const startIds = Array.isArray(proposalIds) ? proposalIds : [];
        const nextIds = startIds.filter((id) => !done.has(String(id)));
        if (nextIds.length > 0 && nextIds.length < startIds.length) {
          autoContinue = { taskId, nextIds };
        }
      }
    } catch (err) {
      setError(getFriendlyErrorMessage(err, "proposal confirmation"));
    } finally {
      setConfirming(false);
      if (autoContinue) {
        setTimeout(() => handleConfirmTask(autoContinue.taskId, true, "all", autoContinue.nextIds), 300);
      }
    }
  };

  const handleNextBatch = async (taskId, jobId = null) => {
    if (nextBatchLoading || loading) return;
    setNextBatchLoading(true);
    setError(null);

    try {
      const data = await fetchNextBulkBatch(taskId, jobId, conversationId);
      const nextResult = data?.result || data || null;
      if (!nextResult) return;

      const resolvedTaskId = data?.task_id || taskId;
      const resolvedJobId = data?.job_id || nextResult?.job_id || jobId;

      setMessages((prev) => {
        let updatedAny = false;
        const nextMessages = prev.map((msg) => {
          const matchesTask = resolvedTaskId && msg.taskId === resolvedTaskId;
          const matchesJob = resolvedJobId && msg?.result?.job_id === resolvedJobId;
          if ((matchesTask || matchesJob) && Array.isArray(msg?.result?.proposals)) {
            updatedAny = true;
            return {
              ...msg,
              content: nextResult.message || msg.content,
              status: data?.status || msg.status,
              result: {
                ...msg.result,
                ...nextResult,
              },
            };
          }
          return msg;
        });

        if (!updatedAny) {
          return [
            ...nextMessages,
            {
              id: `next_batch_${Date.now()}`,
              role: "agent",
              content: nextResult.message || "Next batch generated.",
              result: nextResult,
              taskId: resolvedTaskId || null,
              status: data?.status || null,
              timestamp: new Date().toISOString(),
            },
          ];
        }
        return nextMessages;
      });
      loadConversations();
      loadProposals();
    } catch (err) {
      setError(getFriendlyErrorMessage(err, "next batch request"));
    } finally {
      setNextBatchLoading(false);
    }
  };

  // Right sidebar handlers for live proposal approve & reject
  const updateProposalStatusInMessages = (proposalIds, patch) => {
    const ids = new Set((proposalIds || []).map((x) => String(x)));
    if (ids.size === 0) return;
    const idOf = (p) => String(p?.proposal_id || p?._id || p?.id || "");
    setMessages((prev) =>
      prev.map((msg) => {
        const r = msg?.result;
        if (!r) return msg;
        const list = Array.isArray(r.proposals) ? r.proposals : null;
        const listHit = list && list.some((p) => ids.has(idOf(p)));
        const selfHit =
          ids.has(String(r.current_proposal_id || "")) || ids.has(String(r.proposal_id || ""));
        if (!listHit && !selfHit) return msg;
        return {
          ...msg,
          result: {
            ...r,
            ...(selfHit ? patch : {}),
            ...(list
              ? { proposals: list.map((p) => (ids.has(idOf(p)) ? { ...p, ...patch } : p)) }
              : {}),
          },
        };
      })
    );
  };

  const handleApproveProposal = async (proposal) => {
    const pid = proposal._id || proposal.proposal_id || proposal.id;
    if (!pid || proposalActionLoading) return;

    setProposalActionLoading(true);
    setError(null);

    try {
      const actionContext = {
        product_id: proposal.product_id,
        proposal_version: proposal.proposal_version || 1,
        approved_fields: proposal.proposed_updates || (proposal.proposed_description ? { descriptionHtml: proposal.proposed_description } : {}),
        task_id: proposal.task_id || null,
      };

      const res = await approveDescriptionProposal(pid, actionContext);
      if (res?.verified !== false) {
        updateProposalStatusInMessages([pid], {
          approval_status: "approved",
          lifecycle_status: "verified",
          status: "verified",
          verified: true,
        });
      }

      // Add feedback message in conversation
      const successMsg = {
        id: `approved_${Date.now()}`,
        role: "agent",
        content: `Successfully approved and pushed changes for "${proposal.product_title || 'product'}" to Shopify. Verified in live store.`,
        result: res,
        timestamp: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, successMsg]);

      await loadProposals();
      loadConversations();
    } catch (err) {
      setError(getFriendlyErrorMessage(err, "proposal approval and push to Shopify"));
      // A 409 usually means the proposal was already processed; resync the list.
      await loadProposals();
    } finally {
      setProposalActionLoading(false);
    }
  };

  const handleRejectProposal = async (proposal) => {
    const pid = proposal._id || proposal.proposal_id || proposal.id;
    if (!pid || proposalActionLoading) return;

    setProposalActionLoading(true);
    setError(null);

    try {
      const actionContext = {
        product_id: proposal.product_id,
        proposal_version: proposal.proposal_version || 1,
        approved_fields: proposal.proposed_updates || {},
        task_id: proposal.task_id || null,
      };

      await rejectDescriptionProposal(pid, actionContext);
      updateProposalStatusInMessages([pid], {
        approval_status: "declined",
        lifecycle_status: "declined",
        status: "declined",
      });

      const rejectMsg = {
        id: `rejected_${Date.now()}`,
        role: "agent",
        content: `Proposal for "${proposal.product_title || 'product'}" was rejected.`,
        timestamp: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, rejectMsg]);

      await loadProposals();
      loadConversations();
    } catch (err) {
      setError(getFriendlyErrorMessage(err, "proposal rejection"));
      // A 409 usually means the proposal was already processed; resync the list.
      await loadProposals();
    } finally {
      setProposalActionLoading(false);
    }
  };

  const handleBulkApproveProposals = async (proposalsToApprove) => {
    if (proposalActionLoading || !Array.isArray(proposalsToApprove) || proposalsToApprove.length === 0) return;

    setProposalActionLoading(true);
    setError(null);

    let approvedCount = 0;
    let failedCount = 0;
    const approvedIds = [];

    for (const prop of proposalsToApprove) {
      const pid = prop._id || prop.proposal_id || prop.id;
      if (!pid) continue;
      try {
        const actionContext = {
          product_id: prop.product_id,
          proposal_version: prop.proposal_version || 1,
          approved_fields: prop.proposed_updates || (prop.proposed_description ? { descriptionHtml: prop.proposed_description } : {}),
          task_id: prop.task_id || null,
        };
        await approveDescriptionProposal(pid, actionContext);
        approvedCount++;
        approvedIds.push(pid);
      } catch {
        failedCount++;
      }
    }

    updateProposalStatusInMessages(approvedIds, {
      approval_status: "approved",
      lifecycle_status: "verified",
      status: "verified",
      verified: true,
    });

    const bulkMsg = {
      id: `bulk_approve_${Date.now()}`,
      role: "agent",
      content: `Bulk push completed: ${approvedCount} proposal(s) pushed to live Shopify store.${failedCount > 0 ? ` ${failedCount} proposal(s) failed or require attention.` : ''}`,
      timestamp: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, bulkMsg]);

    await loadProposals();
    loadConversations();
    setProposalActionLoading(false);
  };

  // Shared panel components
  const sessionPanel = (
    <SessionHistorySidebar
      conversations={recentConversations}
      currentConversationId={conversationId}
      onSelectConversation={(cid) => {
        handleSelectConversation(cid);
        if (isMobile) setMobilePanel("chat");
      }}
      onNewChat={() => {
        handleNewChat();
        if (isMobile) setMobilePanel("chat");
      }}
      collapsed={isDesktop ? leftSidebarCollapsed : false}
      onToggleCollapse={isDesktop ? () => setLeftSidebarCollapsed((prev) => !prev) : undefined}
      activeShop={shop}
      onDeleteConversation={handleDeleteConversation}
    />
  );

  const chatPanel = (
    <AgentChat
      messages={messages}
      onSendMessage={handleSendMessage}
      onConfirmTask={handleConfirmTask}
      onNextBatch={handleNextBatch}
      onBulkReport={handleBulkReport}
      onViewReport={handleViewReport}
      loading={loading}
      confirming={confirming}
      nextBatchLoading={nextBatchLoading}
      error={error}
      isHealthy={isHealthy}
      onRetryHealth={checkHealthAndStore}
      shopifyStatus={shopifyStatus}
      shopifyError={shopifyError}
      activeShop={shop}
      onCheckShopify={checkHealthAndStore}
      onDeleteMessage={(msg) => setMessageToDelete(msg)}
    />
  );

  const proposalsPanel = (
    <PendingProposalsPanel
      proposals={pendingProposals}
      total={proposalsTotal}
      error={proposalsError}
      onRefresh={loadProposals}
      loading={proposalsLoading}
      onApproveProposal={handleApproveProposal}
      onRejectProposal={handleRejectProposal}
      onBulkApprove={handleBulkApproveProposals}
      actionLoading={proposalActionLoading}
    />
  );

  // --- MOBILE LAYOUT: single panel with tab navigation ---
  if (isMobile) {
    return (
      <Page fullWidth title="Product Growth Agent">
        <Box
          style={{
            height: "calc(100vh - 60px)",
            display: "flex",
            flexDirection: "column",
            overflow: "hidden",
          }}
        >
          {/* Mobile Tab Navigation */}
          <Box
            style={{
              flexShrink: 0,
              borderBottom: "1px solid var(--p-color-border-subdued)",
              background: "var(--p-color-bg-surface)",
            }}
          >
            <InlineStack align="center" gap="0" blockAlign="center">
              <Box style={{ flex: 1 }}>
                <Button
                  fullWidth
                  variant={mobilePanel === "history" ? "primary" : "tertiary"}
                  icon={<History size={16} />}
                  onClick={() => setMobilePanel("history")}
                  size="large"
                >
                  Sessions
                </Button>
              </Box>
              <Box style={{ flex: 1 }}>
                <Button
                  fullWidth
                  variant={mobilePanel === "chat" ? "primary" : "tertiary"}
                  icon={<Bot size={16} />}
                  onClick={() => setMobilePanel("chat")}
                  size="large"
                >
                  Chat
                </Button>
              </Box>
              <Box style={{ flex: 1 }}>
                <Button
                  fullWidth
                  variant={mobilePanel === "proposals" ? "primary" : "tertiary"}
                  icon={<CheckCircle size={16} />}
                  onClick={() => {
                    setMobilePanel("proposals");
                    loadProposals();
                  }}
                  size="large"
                >
                  Proposals
                </Button>
              </Box>
            </InlineStack>
          </Box>

          {/* Active Panel */}
          <Box style={{ flex: 1, minHeight: 0, overflow: "hidden" }}>
            {mobilePanel === "history" && sessionPanel}
            {mobilePanel === "chat" && chatPanel}
            {mobilePanel === "proposals" && proposalsPanel}
          </Box>
        </Box>
      </Page>
    );
  }

  // --- TABLET LAYOUT: narrower sidebars, center chat takes remaining space ---
  if (isTablet) {
    return (
      <Page
        fullWidth
        title="Product Growth Agent"
        titleMetadata={
          <InlineStack gap="200" blockAlign="center" wrap>
            <Store size={16} />
            {shop ? <Badge tone="info">{shop}</Badge> : null}
            <Badge tone={isHealthy ? "success" : "critical"}>
              {isHealthy ? "Backend Online" : "Backend Offline"}
            </Badge>
            {isHealthy ? (
              <Badge tone={shopifyStatus === "connected" ? "success" : "warning"}>
                {shopifyStatus === "connected" ? "Shopify Connected" : "Connection Attention"}
              </Badge>
            ) : null}
          </InlineStack>
        }
        primaryAction={
          <Button
            variant="primary"
            icon={<MessageSquarePlus size={14} />}
            onClick={handleNewChat}
          >
            New Chat
          </Button>
        }
        secondaryActions={
          <Button
            icon={<RefreshCw size={14} />}
            onClick={() => {
              checkHealthAndStore();
              loadConversations();
              loadProposals();
            }}
          >
            Verify
          </Button>
        }
      >
        <Box
          style={{
            height: "calc(100vh - 120px)",
            minHeight: "400px",
            display: "flex",
            flexDirection: "row",
            gap: "12px",
            overflow: "hidden",
          }}
        >
          {/* Left sidebar — collapsible on tablet */}
          <Box
            style={{
              width: leftSidebarCollapsed ? "48px" : "240px",
              minWidth: leftSidebarCollapsed ? "48px" : "200px",
              maxWidth: leftSidebarCollapsed ? "48px" : "260px",
              height: "100%",
              display: "flex",
              flexDirection: "column",
              overflow: "hidden",
              flexShrink: 0,
              transition: "width 0.2s ease, min-width 0.2s ease",
            }}
          >
            {sessionPanel}
          </Box>

          {/* Center chat — takes remaining space */}
          <Box
            style={{
              flex: 1,
              minWidth: 0,
              height: "100%",
              display: "flex",
              flexDirection: "column",
              overflow: "hidden",
            }}
          >
            {chatPanel}
          </Box>

          {/* Right sidebar — narrower on tablet */}
          <Box
            style={{
              width: "280px",
              minWidth: "240px",
              maxWidth: "320px",
              height: "100%",
              display: "flex",
              flexDirection: "column",
              overflow: "hidden",
              flexShrink: 0,
            }}
          >
            {proposalsPanel}
          </Box>
        </Box>
      </Page>
    );
  }

  // --- DESKTOP LAYOUT: full three-column ---
  return (
    <Page
      fullWidth
      title="Product Growth Agent"
      titleMetadata={
        <InlineStack gap="200" blockAlign="center" wrap>
          <Store size={16} />
          {shop ? <Badge tone="info">{shop}</Badge> : null}
          <Badge tone={isHealthy ? "success" : "critical"}>
            {isHealthy ? "Backend Online" : "Backend Offline"}
          </Badge>
          {isHealthy ? (
            <Badge tone={shopifyStatus === "connected" ? "success" : "warning"}>
              {shopifyStatus === "connected" ? "Shopify Connected" : "Connection Attention"}
            </Badge>
          ) : null}
        </InlineStack>
      }
      primaryAction={
        <Button
          variant="primary"
          icon={<MessageSquarePlus size={14} />}
          onClick={handleNewChat}
        >
          New Chat
        </Button>
      }
      secondaryActions={
        <Button
          icon={<RefreshCw size={14} />}
          onClick={() => {
            checkHealthAndStore();
            loadConversations();
            loadProposals();
          }}
        >
          Verify
        </Button>
      }
    >
      <Box
        style={{
          height: "calc(100vh - 120px)",
          minHeight: "480px",
          display: "flex",
          flexDirection: "row",
          gap: "16px",
          overflow: "hidden",
        }}
      >
        {/* 1. Left Sidebar */}
        <Box
          style={{
            width: leftSidebarCollapsed ? "56px" : "clamp(220px, 18vw, 300px)",
            minWidth: leftSidebarCollapsed ? "56px" : "220px",
            height: "100%",
            display: "flex",
            flexDirection: "column",
            overflow: "hidden",
            flexShrink: 0,
            transition: "width 0.2s ease, min-width 0.2s ease",
          }}
        >
          {sessionPanel}
        </Box>

        {/* 2. Center Chat */}
        <Box
          style={{
            flex: 1,
            minWidth: 0,
            height: "100%",
            display: "flex",
            flexDirection: "column",
            overflow: "hidden",
          }}
        >
          {chatPanel}
        </Box>

        {/* 3. Right Sidebar */}
        <Box
          style={{
            width: "clamp(280px, 22vw, 400px)",
            minWidth: "280px",
            height: "100%",
            display: "flex",
            flexDirection: "column",
            overflow: "hidden",
            flexShrink: 0,
          }}
        >
          {proposalsPanel}
        </Box>
      </Box>

      {/* Message Delete Confirmation Modal */}
      {messageToDelete && (
        <Modal
          open={Boolean(messageToDelete)}
          onClose={() => !deletingMessage && setMessageToDelete(null)}
          title="Delete Chat Message"
          primaryAction={{
            content: "Delete",
            destructive: true,
            loading: deletingMessage,
            onAction: handleConfirmDeleteMessage,
          }}
          secondaryActions={[
            {
              content: "Cancel",
              disabled: deletingMessage,
              onAction: () => setMessageToDelete(null),
            },
          ]}
        >
          <Modal.Section>
            <BlockStack gap="300">
              <Text as="p" variant="bodyMd">
                Are you sure you want to delete this message? This action cannot be undone.
              </Text>
              <Box
                background="bg-surface-secondary"
                padding="300"
                borderRadius="200"
                borderWidth="025"
                borderColor="border-subdued"
              >
                <Text as="p" variant="bodySm" tone="subdued" breakWord>
                  {messageToDelete?.content || "(No text content)"}
                </Text>
              </Box>
            </BlockStack>
          </Modal.Section>
        </Modal>
      )}
    </Page>
  );
}

export function ErrorBoundary() {
  return boundary.error(useRouteError());
}

export const headers = (headersArgs) => {
  return boundary.headers(headersArgs);
};