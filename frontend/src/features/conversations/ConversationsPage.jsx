import {
  Card,
  Text,
  Badge,
  Button,
  InlineStack,
  BlockStack,
  EmptyState,
} from '@shopify/polaris'
import LoadingState from '../../components/common/LoadingState'

export function ConversationsPage({
  conversationId,
  messages = [],
  onNewConversation,
  onRefresh,
  loading = false,
}) {
  return (
    <BlockStack gap="400">
      <Card>
        <InlineStack align="space-between" blockAlign="center">
          <BlockStack gap="100">
            <Text variant="headingMd" as="h2">
              Conversation History & Audit Trail
            </Text>
            <InlineStack gap="200" blockAlign="center">
              <Text variant="bodySm" tone="subdued">
                Active Conversation:
              </Text>
              <Badge tone={conversationId ? 'info' : 'subdued'}>
                {conversationId || 'None (New Session)'}
              </Badge>
            </InlineStack>
          </BlockStack>
          <InlineStack gap="200">
            <Button onClick={onRefresh} loading={loading}>
              Refresh Logs
            </Button>
            <Button variant="primary" onClick={onNewConversation}>
              + Start New Conversation
            </Button>
          </InlineStack>
        </InlineStack>
      </Card>

      {loading ? (
        <LoadingState message="Restoring conversation logs..." />
      ) : messages.length === 0 ? (
        <Card>
          <EmptyState
            heading="No Conversation Messages Recorded"
            image="https://cdn.shopify.com/s/files/1/0262/4071/2766/files/emptystate-files.png"
          >
            <p>
              Send instructions to the AI Agent in the Chat tab to start a conversation history trail.
            </p>
          </EmptyState>
        </Card>
      ) : (
        <BlockStack gap="300">
          {messages.map((msg, idx) => {
            const isMerchant = msg.role === 'merchant' || msg.role === 'user'
            return (
              <Card key={idx}>
                <BlockStack gap="200">
                  <InlineStack align="space-between" blockAlign="center">
                    <Badge tone={isMerchant ? 'subdued' : 'info'}>
                      {isMerchant ? 'Merchant Instruction' : 'AI Agent Response'}
                    </Badge>
                    {msg.timestamp && (
                      <Text variant="bodyXs" tone="subdued">
                        {new Date(msg.timestamp).toLocaleString()}
                      </Text>
                    )}
                  </InlineStack>
                  <Text variant="bodyMd" as="div">
                    <div style={{ whiteSpace: 'pre-line', lineHeight: '1.4' }}>
                      {msg.content}
                    </div>
                  </Text>
                </BlockStack>
              </Card>
            )
          })}
        </BlockStack>
      )}
    </BlockStack>
  )
}

export default ConversationsPage
