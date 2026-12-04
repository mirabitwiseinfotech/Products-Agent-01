// --- polaris session rows (added) ---
import { useState } from 'react'
import {
  BlockStack,
  Box,
  Button,
  Card,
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

const PAGE_SIZE = 15
const MAX_TITLE = 40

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
  const [visibleCount, setVisibleCount] = useState(PAGE_SIZE)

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
      <Box>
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

  const visible = conversations.slice(0, visibleCount)
  const remaining = conversations.length - visible.length

  return (
    <BlockStack gap="200">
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

      <Card padding="200">
        <BlockStack gap="050">
          {loading && conversations.length === 0 && (
            <Box padding="300">
              <InlineStack align="center" blockAlign="center" gap="200">
                <Spinner size="small" accessibilityLabel="Loading sessions" />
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

          {visible.map((c) => {
            const cid = c.id || c.conversation_id || c._id
            const isSelected = String(cid) === String(currentConversationId)
            const isConfirming = String(confirmingId) === String(cid)
            const isDeleting = String(deletingId) === String(cid)
            const fullTitle =
              c.title ||
              c.last_message?.slice(0, 60) ||
              `Session ${String(cid).slice(-6)}`
            const title =
              fullTitle.length > MAX_TITLE
                ? `${fullTitle.slice(0, MAX_TITLE).trimEnd()}…`
                : fullTitle
            const timeStr = c.updated_at
              ? new Date(c.updated_at).toLocaleDateString(undefined, {
                month: 'short',
                day: 'numeric',
              })
              : ''

            return (
              <Box
                key={cid}
                background={isSelected ? 'bg-surface-selected' : undefined}
                borderRadius="200"
                borderInlineStartWidth={isSelected ? '050' : undefined}
                borderColor={isSelected ? 'border-focus' : undefined}
                padding="100"
              >
                {isConfirming ? (
                  <InlineStack align="space-between" blockAlign="center" gap="200" wrap={false}>
                    <Text variant="bodySm" as="span" fontWeight="semibold" tone="critical">
                      Delete this chat?
                    </Text>
                    <InlineStack gap="150" wrap={false}>
                      <Button
                        size="micro"
                        variant="primary"
                        tone="critical"
                        loading={isDeleting}
                        onClick={() => handleDelete(cid)}
                      >
                        Delete
                      </Button>
                      <Button
                        size="micro"
                        disabled={isDeleting}
                        onClick={() => setConfirmingId(null)}
                      >
                        Cancel
                      </Button>
                    </InlineStack>
                  </InlineStack>
                ) : (
                  <InlineStack align="space-between" blockAlign="center" gap="100" wrap={false}>
                    <Button
                      variant="tertiary"
                      textAlign="start"
                      icon={<MessageSquare size={14} />}
                      pressed={isSelected}
                      onClick={() => onSelectConversation(cid)}
                      accessibilityLabel={`Open chat: ${fullTitle}`}
                    >
                      {timeStr ? `${title} · ${timeStr}` : title}
                    </Button>
                    {typeof onDeleteConversation === 'function' && (
                      <Button
                        variant="tertiary"
                        tone="critical"
                        icon={<Trash2 size={14} />}
                        onClick={() => setConfirmingId(cid)}
                        accessibilityLabel={`Delete chat: ${fullTitle}`}
                      />
                    )}
                  </InlineStack>
                )}
              </Box>
            )
          })}

          {remaining > 0 && (
            <Box padding="100">
              <Button
                fullWidth
                variant="tertiary"
                onClick={() => setVisibleCount((n) => n + PAGE_SIZE)}
              >
                {`Show more (${remaining})`}
              </Button>
            </Box>
          )}
        </BlockStack>
      </Card>
    </BlockStack>
  )
}

export default SessionHistorySidebar