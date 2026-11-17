
import { useEffect, useState } from 'react'

import {
  approveDescriptionProposal,
  sendAgentMessage,
  confirmAgentTask,
  getConversationMessages,
  getDescriptionProposal,
  rejectDescriptionProposal,
  verifyDescriptionProposal,
} from './services/api'

import { formatAgentResponse } from './services/responseFormatter'
import {
  getProposalAction,
  getProposalLifecycleStatus,
} from './services/proposalLifecycle'

import './App.css'


const CONVERSATION_STORAGE_KEY =
  'shopify-agent-conversation-id'

function getProposalActionContext(proposal, taskId) {
  return {
    task_id: taskId,
    product_id: proposal.product_id,
    proposal_version: proposal.proposal_version || 1,
    approved_fields: proposal.proposed_updates || {},
  }
}

async function refreshProposalSummaries(proposals) {
  return Promise.all(
    (proposals || []).map(async (proposal) => {
      if (!proposal.proposal_id) {
        return proposal
      }
      const response = await getDescriptionProposal(proposal.proposal_id)
      return response.proposal
    })
  )
}


function readConversationId() {

  return window.localStorage.getItem(
    CONVERSATION_STORAGE_KEY
  )
}


const initialMessage = {
  role: 'assistant',

  content:
    'I can help review your product catalog, identify missing information, and prepare improvements for your approval.',
}


function getAuditReport(data) {

  const result = data?.result
  const catalogIssueList = [
    'catalog_issue_list',
    'catalog_issue_filter',
  ].includes(result?.task_type)

  if (
    catalogIssueList &&
    result?.audit_summary &&
    Array.isArray(result?.audit_results)
  ) {
    return result
  }

  const readinessRefresh =
    result?.readiness_refresh ||
    result?.approval_result?.readiness_refresh ||
    data?.readiness_refresh

  if (
    readinessRefresh?.status === 'completed' &&
    readinessRefresh.report
  ) {
    return {
      audit_summary: readinessRefresh.report,
      audit_results: readinessRefresh.report.results || [],
    }
  }

  if (
    result?.task_type === 'audit_catalog' &&
    result?.audit_summary
  ) {
    return result
  }

  if (
    data?.audit_summary &&
    Array.isArray(data?.audit_results)
  ) {
    return data
  }

  return null
}


function getFriendlyErrorMessage(
  error,
  action = 'request'
) {

  const status = error?.response?.status
  const backendDetail = error?.response?.data?.detail

  if (
    (status === 409 || status >= 500) &&
    typeof backendDetail === 'string' &&
    backendDetail.trim()
  ) {
    return backendDetail
  }

  if (status === 404) {

    return (
      "I couldn't find that product or resource. " +
      "Check the product ID and try again."
    )
  }

  if (status === 400 || status === 422) {

    return (
      "I couldn't validate that request. " +
      "Please check the details and try again."
    )
  }

  if (status === 401 || status === 403) {

    return (
      'The connected Shopify account needs attention. ' +
      'Please check the store connection and permissions.'
    )
  }

  if (status === 429) {

    return (
      'A connected service is receiving too many requests. ' +
      'Please try again in a little while.'
    )
  }

  if (
    status === 502 ||
    status === 503 ||
    status === 504
  ) {

    return (
      'Shopify or an AI service is temporarily unavailable. ' +
      'Please try again shortly.'
    )
  }

  if (status >= 500) {

    return (
      `I couldn't complete this ${action} because a ` +
      'backend service returned an error. Please try again. ' +
      'If it happens again, check the backend terminal ' +
      'for the technical details.'
    )
  }

  if (!error?.response) {

    return (
      "I couldn't connect to the agent server. " +
      'Check that the backend is running and try again.'
    )
  }

  return `I couldn't complete this ${action}. Please try again.`
}


// --------------------------------------------------
// AUDIT REPORT COMPONENT
// --------------------------------------------------

function AuditReport({ report }) {

  const summary =
    report.audit_summary || {}

  const products =
    report.audit_results || []
  const totalCount =
    report.total_count ?? summary.total_count
  const totalCountLabel =
    totalCount !== null && totalCount !== undefined
      ? ` of ${totalCount} products`
      : ' products'

  const issueCounts = {}

  products.forEach((product) => {

    product.issues?.forEach((issue) => {

      issueCounts[issue.field] =
        (issueCounts[issue.field] || 0) + 1

    })
  })

  const topIssues = Object.entries(issueCounts)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 6)


  function ProductItem({ product }) {

    return (
      <div className="audit-product">

        <div className="audit-product-heading">

          <strong>{product.title}</strong>

          <span className="audit-issue-count">

            {product.issue_count ??
              product.issues?.length ??
              0} issues

          </span>

        </div>

        <p className="audit-product-status">

          Shopify product ID: {product.product_gid || product.product_id || 'Unavailable'}
          {product.numeric_product_id
            ? ` · Numeric ID: ${product.numeric_product_id}`
            : ''}
          {' · '}
          Status: {product.status || 'Unknown'}
          {product.readiness_score !== undefined
            ? ` · Readiness: ${product.readiness_score}%`
            : ''}

        </p>

        <ul className="audit-product-issues">

          {(product.issues || []).map((issue, index) => (

            <li key={`${issue.field}-${index}`}>

              <strong>{issue.field}:</strong> {issue.issue}
              {issue.action ? ` Recommended action: ${issue.action}` : ''}

            </li>

          ))}

        </ul>

      </div>
    )
  }


  return (

    <div className="audit-report">

      <div className="audit-report-heading">

        <h3>
          {report.scan_complete === false
            ? 'Partial Shopify Catalog Scan'
            : report.task_type === 'catalog_issue_list' ||
                report.task_type === 'catalog_issue_filter'
              ? 'Products Matching Your Catalog Request'
              : 'Shopify Catalog Audit'}
        </h3>

        <span className="audit-completed">
          {report.scan_complete === false ? 'Partial' : 'Complete'}
        </span>

      </div>

      <p className="audit-description">
        Live scan: {report.scanned_count ?? summary.scanned_count ?? products.length}
        {totalCountLabel}
        {' · '}Pages fetched: {report.pages_fetched ?? summary.pages_fetched ?? 0}
        {report.progress_percent !== null &&
          report.progress_percent !== undefined
          ? ` · ${report.progress_percent}% scanned`
          : ''}
        {report.scan_complete === false
          ? ' · Results cover only the products inspected.'
          : ''}

      </p>


      <div className="audit-summary-grid">

        <div className="audit-stat">

          <strong>
            {summary.total_products ?? 0}
          </strong>

          <span>
            {report.task_type === 'catalog_issue_list' ||
                report.task_type === 'catalog_issue_filter'
              ? 'Matching products'
              : 'Products inspected'}
          </span>

        </div>


        <div className="audit-stat">

          <strong>
            {summary.ready_products ?? 0}
          </strong>

          <span>Ready products</span>

        </div>


        <div className="audit-stat">

          <strong>
            {summary.products_with_issues ?? 0}
          </strong>

          <span>Products with issues</span>

        </div>


        <div className="audit-stat">

          <strong>
            {summary.total_issues ?? 0}
          </strong>

          <span>Total issues</span>

        </div>

      </div>


      {topIssues.length > 0 && (

        <div className="audit-issue-section">

          <h4>Most common issue categories</h4>

          <div className="audit-issue-list">

            {topIssues.map(([field, count]) => (

              <div
                className="audit-issue-item"
                key={field}
              >

                <span>
                  {field.replaceAll('_', ' ')}
                </span>

                <strong>
                  {count} products
                </strong>

              </div>

            ))}

          </div>

        </div>

      )}


      <div className="audit-products-section">

        <h4>Products needing attention</h4>

        {products.length === 0 ? (

          <p>
            No individual product results were returned.
          </p>

        ) : (

          <>

            {products.slice(0, 5).map((product) => (

              <ProductItem
                key={product.product_id}
                product={product}
              />

            ))}


            {products.length > 5 && (

              <details className="full-audit-details">

                <summary>
                  View full audit ({products.length} products)
                </summary>

                <div className="full-audit-products">

                  {products.slice(5).map((product) => (

                    <ProductItem
                      key={product.product_id}
                      product={product}
                    />

                  ))}

                </div>

              </details>

            )}

          </>

        )}

      </div>

    </div>

  )
}


// --------------------------------------------------
// MAIN APP
// --------------------------------------------------

function App() {

  const [messages, setMessages] =
    useState([initialMessage])

  const [input, setInput] =
    useState('')

  const [loading, setLoading] =
    useState(false)

  const [pendingTask, setPendingTask] =
    useState(null)

  const [conversationId, setConversationId] =
    useState(() => readConversationId())

  const [historyLoaded, setHistoryLoaded] =
    useState(() => !readConversationId())


  // ------------------------------------------------
  // RESTORE CONVERSATION HISTORY
  // ------------------------------------------------

  useEffect(() => {

    if (!conversationId || historyLoaded) {
      return undefined
    }

    let cancelled = false

    getConversationMessages(conversationId)

      .then(({ messages: history = [] }) => {

        if (cancelled || !history.length) {
          return
        }

        setMessages([

          initialMessage,

          ...history.map((item) => ({

            role:
              item.role === 'merchant'
                ? 'user'
                : 'assistant',

            content: item.data
              ? formatAgentResponse({ result: item.data })
              : item.content,

          })),

        ])

      })

      .catch((error) => {

        if (error.response?.status === 404) {

          window.localStorage.removeItem(
            CONVERSATION_STORAGE_KEY
          )

          setConversationId(null)

          setHistoryLoaded(true)
        }

      })

      .finally(() => {

        if (!cancelled) {
          setHistoryLoaded(true)
        }

      })


    return () => {
      cancelled = true
    }

  }, [conversationId, historyLoaded])


  // ------------------------------------------------
  // SEND MERCHANT MESSAGE
  // ------------------------------------------------

  const sendMessage = async (event) => {

    event.preventDefault()

    const message = input.trim()

    if (
      !message ||
      loading ||
      !historyLoaded
    ) {
      return
    }

    setMessages((previous) => [

      ...previous,

      {
        role: 'user',
        content: message,
      },

    ])

    setInput('')
    setLoading(true)

    try {

      // Always use the existing conversation ID.

      const data = await sendAgentMessage(
        message,
        conversationId
      )


      if (data.conversation_id) {

        setConversationId(data.conversation_id)

        window.localStorage.setItem(
          CONVERSATION_STORAGE_KEY,
          data.conversation_id
        )

      }


      const audit = getAuditReport(data)
      const result = data.result || {}
      const proposals = await refreshProposalSummaries(result.proposals)
   

      // console.log('FULL BACKEND RESPONSE:', data)
      // console.log('PRODUCT RESULT:', data.result?.product)
      // console.log('FORMATTED CHAT RESPONSE:', formatAgentResponse(data))

      setMessages((previous) => [

        ...previous,

        {
          role: 'assistant',
          content: formatAgentResponse(data),
          audit,
          proposals,
          taskId: data.task_id,

        },

      ])


      if (
        (
          data.status === 'awaiting_confirmation' ||
          data.status === 'awaiting_research_permission'
        ) &&
        data.task_id
      ) {

        setPendingTask({
          taskId: data.task_id,
        })

      } else {

        setPendingTask(null)

      }

    } catch (error) {

      console.error(
        'Agent message failed:',
        error
      )

      setMessages((previous) => [

        ...previous,

        {
          role: 'assistant',
          content: getFriendlyErrorMessage(error),
          isError: true,
        },

      ])

    } finally {

      setLoading(false)

    }

  }


  // ------------------------------------------------
  // MERCHANT APPROVAL / REJECTION
  // ------------------------------------------------

  const handleConfirmation = async (approved) => {

    if (!pendingTask || loading) {
      return
    }

    setLoading(true)

    try {

      const data = await confirmAgentTask(
        pendingTask.taskId,
        approved
      )
      const result = data.result || {}
      const proposals = await refreshProposalSummaries(result.proposals)

      setMessages((previous) => [

        ...previous,

        {
          role: 'assistant',
          content: formatAgentResponse(data),
          audit: getAuditReport(data),
          proposals,
          taskId: data.task_id,

        },

      ])

      setPendingTask(null)

    } catch (error) {

      console.error(
        'Agent confirmation failed:',
        error
      )

      setMessages((previous) => [

        ...previous,

        {
          role: 'assistant',
          content: getFriendlyErrorMessage(
            error,
            'confirmation'
          ),
          isError: true,
        },

      ])

    } finally {

      setLoading(false)

    }

  }

  const refreshProposalCard = async (proposalId, taskId) => {
    const response = await getDescriptionProposal(proposalId)
    const refreshedProposal = response.proposal
    setMessages((previous) =>
      previous.map((message) => {
        if (
          message.taskId !== taskId ||
          !message.proposals?.some(
            (proposal) => proposal.proposal_id === proposalId
          )
        ) {
          return message
        }
        return {
          ...message,
          proposals: message.proposals.map((proposal) =>
            proposal.proposal_id === proposalId
              ? refreshedProposal
              : proposal
          ),
        }
      })
    )
    return refreshedProposal
  }

  const handleProposalDecision = async (
    proposalId,
    taskId,
    approved,
    proposal,
  ) => {
    const hasPendingProposal = messages.some((message) =>
      message.taskId === taskId &&
      message.proposals?.some(
        (item) =>
          item.proposal_id === proposalId &&
          getProposalLifecycleStatus(item) === 'pending'
      )
    )
    if (
      loading ||
      !proposalId ||
      !taskId ||
      !proposal ||
      !hasPendingProposal
    ) {
      return
    }

    setLoading(true)
    try {
      const actionContext = getProposalActionContext(proposal, taskId)
      const data = approved
        ? await approveDescriptionProposal(proposalId, actionContext)
        : await rejectDescriptionProposal(proposalId, actionContext)
      const refreshedProposal = await refreshProposalCard(proposalId, taskId)

      setMessages((previous) => [
        ...previous,
        {
          role: 'assistant',
          content: formatAgentResponse({
            ...data,
            result: {
              ...(data.result || {}),
              lifecycle_status: getProposalLifecycleStatus(refreshedProposal),
              proposal: refreshedProposal,
            },
          }),
          audit: getAuditReport(data),
          taskId,
        },
      ])
    } catch (error) {
      console.error('Proposal decision failed:', error)
      try {
        await refreshProposalCard(proposalId, taskId)
      } catch (refreshError) {
        console.error('Proposal refresh failed:', refreshError)
      }
      setMessages((previous) => [
        ...previous,
        {
          role: 'assistant',
          content: getFriendlyErrorMessage(error, 'proposal decision'),
          isError: true,
        },
      ])
    } finally {
      setLoading(false)
    }
  }

  const handleProposalVerification = async (proposalId, taskId, proposal) => {
    const isReconciliationRequired = messages.some((message) =>
      message.taskId === taskId &&
      message.proposals?.some(
        (item) =>
          item.proposal_id === proposalId &&
          getProposalAction(item) === 'verify'
      )
    )
    if (
      loading ||
      !proposalId ||
      !taskId ||
      !proposal ||
      !isReconciliationRequired
    ) {
      return
    }

    setLoading(true)
    try {
      const data = await verifyDescriptionProposal(
        proposalId,
        getProposalActionContext(proposal, taskId)
      )
      const refreshedProposal = await refreshProposalCard(proposalId, taskId)
      setMessages((previous) => [
        ...previous,
        {
          role: 'assistant',
          content: formatAgentResponse({
            ...data,
            result: {
              ...(data.result || {}),
              lifecycle_status: getProposalLifecycleStatus(refreshedProposal),
              proposal: refreshedProposal,
            },
          }),
          audit: getAuditReport(data),
          taskId,
        },
      ])
    } catch (error) {
      console.error('Proposal verification failed:', error)
      try {
        await refreshProposalCard(proposalId, taskId)
      } catch (refreshError) {
        console.error('Proposal refresh failed:', refreshError)
      }
      setMessages((previous) => [
        ...previous,
        {
          role: 'assistant',
          content: getFriendlyErrorMessage(error, 'proposal verification'),
          isError: true,
        },
      ])
    } finally {
      setLoading(false)
    }
  }


  // ------------------------------------------------
  // UI
  // ------------------------------------------------

  return (

    <main className="chat-app">

      <header className="chat-header">

        <div className="agent-brand">

          <div className="agent-logo">
            G
          </div>

          <div>

            <h1>Shopify AI Agent</h1>

            <p>
              Commerce Readiness Assistant
            </p>

          </div>

        </div>


        <div className="connection-status">

          <span className="status-dot"></span>

          AI Assistant

        </div>

      </header>


      <section className="chat-container">

        <div className="chat-intro">

          <h2>Your Shopify store assistant</h2>

          <p>

            Ask questions about your products,
            catalog readiness, missing information,
            and product improvements.

          </p>

        </div>


        <div className="messages-area">


          {messages.map((message, index) => (

            <div
              key={index}
              className={`message-row ${message.role}`}
            >

              {message.role === 'assistant' && (

                <div className="message-avatar">
                  G
                </div>

              )}


              <div
                className={`message-bubble ${
                  message.isError
                    ? 'error-message'
                    : ''
                }`}
              >

                {message.audit && !message.proposals?.length ? (

                  <>

                    <pre>{message.content}</pre>
                    <AuditReport report={message.audit} />

                  </>

                ) : (

                  <>
                    <pre>{message.content}</pre>
                    {message.proposals?.filter(
                      (proposal) => proposal.proposal_id
                    ).map((proposal) => (
                        <div
                          className="proposal-actions"
                          key={proposal.proposal_id}
                        >
                          <p>
                            Task {message.taskId} | Proposal {proposal.proposal_id}:{' '}
                            <strong>{proposal.product_title || 'this product'}</strong>.
                          </p>
                          <p>
                            Proposal status: {getProposalLifecycleStatus(proposal)}
                          </p>
                          {getProposalAction(proposal) === 'approve_or_reject' ? (
                            <>
                              <button
                                type="button"
                                className="approve-button"
                                disabled={loading}
                                onClick={() =>
                                  handleProposalDecision(
                                    proposal.proposal_id,
                                    message.taskId,
                                    true,
                                    proposal
                                  )
                                }
                              >
                                Approve Shopify changes
                              </button>
                              <button
                                type="button"
                                className="reject-button"
                                disabled={loading}
                                onClick={() =>
                                  handleProposalDecision(
                                    proposal.proposal_id,
                                    message.taskId,
                                    false,
                                    proposal
                                  )
                                }
                              >
                                Reject proposal
                              </button>
                            </>
                          ) : getProposalAction(proposal) === 'verify' ? (
                            <>
                              <p>
                                This approved mutation needs read-only reconciliation.
                              </p>
                            <button
                              type="button"
                              className="approve-button"
                              disabled={loading}
                              onClick={() =>
                                handleProposalVerification(
                                  proposal.proposal_id,
                                  message.taskId,
                                  proposal
                                )
                              }
                            >
                              Verify Shopify update
                            </button>
                            </>
                          ) : getProposalLifecycleStatus(proposal) === 'verified' ? (
                            <>
                              <p>Updated and verified from Shopify read-back.</p>
                              {Object.entries(proposal.field_results || {}).map(
                                ([field, result]) => (
                                  <p key={field}>
                                    {field}: {result.actual == null
                                      ? 'null'
                                      : String(result.actual)}
                                  </p>
                                )
                              )}
                            </>
                          ) : getProposalLifecycleStatus(proposal) === 'verification_failed' ? (
                            <>
                              <p>
                                Verification failed: {proposal.verification_error ||
                                  'Shopify values did not match the approved proposal.'}
                              </p>
                              {proposal.mutation_error ? (
                                <p>Mutation response: {proposal.mutation_error}</p>
                              ) : null}
                              {proposal.mutation_errors?.map((error, index) => (
                                <p key={`${Array.isArray(error.field) ? error.field.join('.') : error.field || 'error'}-${index}`}>
                                  Shopify error {Array.isArray(error.field)
                                    ? error.field.join('.')
                                    : error.field || 'unknown field'}:{' '}
                                  {error.message}
                                </p>
                              ))}
                              {Object.entries(proposal.field_results || {}).map(
                                ([field, result]) => (
                                  <p key={field}>
                                    {field}: expected {String(result.expected)}; actual{' '}
                                    {result.actual == null ? 'null' : String(result.actual)}
                                  </p>
                                )
                              )}
                              <p>No automatic retry was performed. Create a new proposal for any further change.</p>
                            </>
                          ) : getProposalLifecycleStatus(proposal) === 'rejected' ? (
                            <p>This proposal was rejected. Shopify was not updated by this proposal.</p>
                          ) : getProposalLifecycleStatus(proposal) === 'stale' ? (
                            <p>Product fields changed after this proposal was created. Create a new proposal before approving any changes.</p>
                          ) : getProposalLifecycleStatus(proposal) === 'approved' ? (
                            <p>This proposal was approved. Shopify is not reported updated until verification succeeds.</p>
                          ) : getProposalLifecycleStatus(proposal) === 'mutation_in_progress' ? (
                            <p>The approved Shopify mutation is in progress. Do not submit another approval.</p>
                          ) : (
                            <p>No action is available for this proposal status.</p>
                          )}
                        </div>
                      ))}
                  </>

                )}

              </div>

            </div>

          ))}


          {(loading || !historyLoaded) && (

            <div className="message-row assistant">

              <div className="message-avatar">
                G
              </div>

              <div className="message-bubble typing">

                {!historyLoaded
                  ? 'Loading conversation...'
                  : 'Checking your request...'}

              </div>

            </div>

          )}


          {pendingTask && (

            <div className="confirmation-panel">

              <h3>
                Merchant confirmation required
              </h3>

              <p>

                The agent is waiting for your decision
                before continuing with this task.

              </p>


              <div className="confirmation-actions">

                <button
                  className="approve-button"
                  onClick={() => handleConfirmation(true)}
                  disabled={loading}
                >
                  Approve
                </button>


                <button
                  className="reject-button"
                  onClick={() => handleConfirmation(false)}
                  disabled={loading}
                >
                  Reject
                </button>

              </div>

            </div>

          )}

        </div>


        <form
          className="chat-input-area"
          onSubmit={sendMessage}
        >

          <textarea
            value={input}
            onChange={(event) => setInput(event.target.value)}
            placeholder="Ask your Shopify AI agent something..."
            rows={1}
            disabled={loading || !historyLoaded}
            onKeyDown={(event) => {

              if (
                event.key === 'Enter' &&
                !event.shiftKey
              ) {

                event.preventDefault()

                event.currentTarget.form.requestSubmit()

              }

            }}
          />


          <button
            type="submit"
            disabled={
              !input.trim() ||
              loading ||
              !historyLoaded
            }
          >

            {loading ? 'Sending...' : 'Send'}

          </button>

        </form>


        <p className="chat-disclaimer">

          The agent asks for your approval before
          applying proposed product changes.

        </p>

      </section>

    </main>

  )
}


export default App
