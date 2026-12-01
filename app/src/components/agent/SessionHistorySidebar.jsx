import { useState } from 'react'
import {
  Badge,
  BlockStack,
  Box,
  Button,
  Card,
  Divider,
  EmptyState,
  InlineStack,
  Spinner,
  Text,
} from '@shopify/polaris'
import {
  History,
  MessageSquare,
  MessageSquarePlus,
  ChevronLeft,
  ChevronRight,
  Store,
  Trash2,
} from 'lucide-react'

const SIDEBAR_CSS = `
.sh-row{display:flex;align-items:center;gap:4px;padding:2px 4px 2px 0;border-radius:8px;border-left:3px solid transparent;transition:background .15s ease}
.sh-row:hover{background:var(--p-color-bg-surface-hover,#f1f1f1)}
.sh-row--active{background:var(--p-color-bg-surface-selected,#eaf3ff);border-left-color:var(--p-color-bg-fill-info,#005bd3)}
.sh-row__main{flex:1;min-width:0;display:flex;align-items:center;gap:10px;padding:8px 6px 8px 8px;background:none;border:0;cursor:pointer;text-align:left;font:inherit;color:inherit}
.sh-row__icon{flex-shrink:0;color:var(--p-color-icon-secondary,#616161)}
.sh-row--active .sh-row__icon{color:var(--p-color-bg-fill-info,#005bd3)}
.sh-row__text{display:flex;flex-direction:column;min-width:0}
.sh-row__title{font-size:13px;line-height:18px;color:var(--p-color-text,#303030);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sh-row--active .sh-row__title{font-weight:600}
.sh-row__date{font-size:11px;line-height:14px;color:var(--p-color-text-secondary,#616161)}
.sh-del{flex-shrink:0;width:28px;height:28px;display:flex;align-items:center;justify-content:center;border:0;border-radius:6px;background:none;cursor:pointer;color:var(--p-color-icon-critical,#8e1f0b);opacity:.7;transition:opacity .15s ease,background .15s ease}
.sh-row:hover .sh-del,.sh-del:focus-visible{opacity:1}
.sh-del:hover{background:var(--p-color-bg-surface-critical,#fee9e8)}
@media (hover:none){.sh-del{opacity:1}}
.sh-confirm{flex:1;display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 8px}
.sh-confirm__text{font-size:12px;font-weight:600;color:var(--p-color-text-critical,#8e1f0b)}
.sh-confirm__actions{display:flex;gap:6px}
`

export function SessionHistorySidebar({
  conversations = [],
  currentConversationId = '',
  onSelectConversation,
  onNewChat,
  onDeleteConversation,
  collapsed = false,
  onToggleCollapse,
  loading = false,
  activeShop = '',
}) {
  const [confirmingId, setConfirmingId] = useState(null)
  const [deletingId, setDeletingId] = useState(null)

  const handleDelete = async (cid) => {
    if (!onDeleteConversation) return
    setDeletingId(cid)
    try {
      await onDeleteConversation(cid)
    } finally {
      setDeletingId(null)
      setConfirmingId(null)
    }
  }

  if (collapsed) {
    return (
      <Box
        style={{
          height: '100%',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          overflow: 'hidden',
        }}
      >
        <Card padding="200">
          <BlockStack gap="200" inlineAlign="center">
            <Button
              variant="plain"
              icon={<ChevronRight size={16} />}
              onClick={onToggleCollapse}
              accessibilityLabel="Expand session history"
            />
            <Button
              variant="primary"
              icon={<MessageSquarePlus size={16} />}
              onClick={onNewChat}
              accessibilityLabel="New Chat"
            />
            <Button
              variant="plain"
              icon={<History size={16} />}
              onClick={onToggleCollapse}
              accessibilityLabel="View sessions"
            />
          </BlockStack>
        </Card>
      </Box>
    )
  }

  return (
    <Box
      style={{
        height: '100%',
        display: 'flex',
        flexDirection: 'column',
        gap: '8px',
        overflow: 'hidden',
      }}
    >
      <style>{SIDEBAR_CSS}</style>

      {/* Top Header Card (Fixed) */}
      <Box style={{ flexShrink: 0 }}>
        <Card padding="300">
          <BlockStack gap="300">
            <InlineStack align="space-between" blockAlign="center">
              <InlineStack gap="150" blockAlign="center">
                <History size={18} />
                <Text variant="headingSm" as="h3">
                  Session History
                </Text>
              </InlineStack>
              {onToggleCollapse && (
                <Button
                  variant="plain"
                  icon={<ChevronLeft size={16} />}
                  onClick={onToggleCollapse}
                  accessibilityLabel="Collapse sidebar"
                />
              )}
            </InlineStack>

            <Button
              variant="primary"
              fullWidth
              icon={<MessageSquarePlus size={16} />}
              onClick={onNewChat}
            >
              New Chat
            </Button>

            {activeShop && (
              <InlineStack gap="100" blockAlign="center">
                <Store size={12} />
                <Text variant="bodyXs" tone="subdued" truncate>
                  {activeShop}
                </Text>
              </InlineStack>
            )}
          </BlockStack>
        </Card>
      </Box>

      {/* Conversations List (Independently Scrollable) */}
      <Box
        style={{
          flex: 1,
          minHeight: 0,
          overflowY: 'auto',
          display: 'flex',
          flexDirection: 'column',
        }}
      >
        <Card padding="200">
          <BlockStack gap="050">
            {loading && conversations.length === 0 && (
              <Box padding="300">
                <InlineStack align="center" blockAlign="center" gap="200">
                  <Spinner size="small" />
                  <Text variant="bodySm" tone="subdued">
                    Loading sessions...
                  </Text>
                </InlineStack>
              </Box>
            )}

            {!loading && conversations.length === 0 && (
              <Box padding="300">
                <EmptyState heading="No Past Sessions">
                  <Text variant="bodyXs" tone="subdued">
                    Start a new chat to see your conversation history saved here.
                  </Text>
                </EmptyState>
              </Box>
            )}

            {conversations.map((c) => {
              const cid = c.id || c.conversation_id || c._id
              const isSelected = String(cid) === String(currentConversationId)
              const isConfirming = String(confirmingId) === String(cid)
              const title =
                c.title ||
                c.last_message?.slice(0, 60) ||
                `Session ${String(cid).slice(-6)}`

              const timeStr = c.updated_at
                ? new Date(c.updated_at).toLocaleDateString(undefined, {
                  month: 'short',
                  day: 'numeric',
                })
                : ''

              return (
                <div
                  key={cid}
                  className={`sh-row${isSelected ? ' sh-row--active' : ''}`}
                >
                  {isConfirming ? (
                    <div className="sh-confirm">
                      <span className="sh-confirm__text">Delete this chat?</span>
                      <div className="sh-confirm__actions">
                        <Button
                          size="micro"
                          variant="primary"
                          tone="critical"
                          loading={String(deletingId) === String(cid)}
                          onClick={() => handleDelete(cid)}
                        >
                          Delete
                        </Button>
                        <Button
                          size="micro"
                          disabled={String(deletingId) === String(cid)}
                          onClick={() => setConfirmingId(null)}
                        >
                          Cancel
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <button
                        type="button"
                        className="sh-row__main"
                        onClick={() => onSelectConversation(cid)}
                        title={title}
                      >
                        <MessageSquare size={14} className="sh-row__icon" />
                        <span className="sh-row__text">
                          <span className="sh-row__title">{title}</span>
                          {timeStr ? <span className="sh-row__date">{timeStr}</span> : null}
                        </span>
                      </button>
                      {typeof onDeleteConversation === 'function' && (
                        <button
                          type="button"
                          className="sh-del"
                          aria-label="Delete conversation"
                          title="Delete conversation"
                          onClick={(e) => {
                            e.stopPropagation()
                            setConfirmingId(cid)
                          }}
                        >
                          <Trash2 size={14} />
                        </button>
                      )}
                    </>
                  )}
                </div>
              )
            })}
          </BlockStack>
        </Card>
      </Box>
    </Box>
  )
}

export default SessionHistorySidebar