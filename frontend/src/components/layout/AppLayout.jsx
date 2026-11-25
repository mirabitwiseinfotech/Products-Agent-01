import { Box, Button, InlineStack, Text, Badge } from '@shopify/polaris'
import Sidebar from './Sidebar'

export function AppLayout({
  sidebarCollapsed = false,
  onToggleSidebar,
  activeView = 'chat',
  onSelectView,
  onNewChat,
  activeConversationId = null,
  recentChats = [],
  onSelectConversation,
  recentTasks = [],
  onSelectTask,
  isHealthy = true,
  onRetryHealth,
  activeShop = null,
  connectedStores = [],
  onSelectShop,
  shopDetails = null,
  shopifyStatus = 'connected',
  onOpenSettings,
  // backward compatibility props
  selectedTab,
  onSelectTab,
  children,
}) {
  const currentView = activeView || selectedTab || 'chat'
  const handleSelectView = onSelectView || onSelectTab

  return (
    <div
      style={{
        display: 'flex',
        minHeight: '100vh',
        width: '100%',
        backgroundColor: '#f6f6f7',
        color: '#202223',
        overflow: 'hidden',
      }}
    >
      {/* 1. Chat-First Collapsible Sidebar */}
      <Sidebar
        collapsed={sidebarCollapsed}
        onToggleCollapse={onToggleSidebar}
        onNewChat={onNewChat}
        activeConversationId={activeConversationId}
        recentChats={recentChats}
        onSelectConversation={onSelectConversation}
        activeShop={activeShop}
        connectedStores={connectedStores}
        onSelectShop={onSelectShop}
        shopDetails={shopDetails}
        shopifyStatus={shopifyStatus}
        isHealthy={isHealthy}
        onOpenSettings={onOpenSettings}
      />

      {/* 2. Main Conversation Workspace */}
      <main
        style={{
          flex: 1,
          display: 'flex',
          flexDirection: 'column',
          minWidth: 0,
          height: '100vh',
          overflowY: 'auto',
          position: 'relative',
        }}
      >
        {/* Top Minimal Bar */}
        <header
          style={{
            height: '52px',
            borderBottom: '1px solid #e1e3e5',
            backgroundColor: '#ffffff',
            padding: '0 20px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexShrink: 0,
            zIndex: 10,
          }}
        >
          <InlineStack gap="300" blockAlign="center">
            {currentView !== 'chat' && (
              <Button
                variant="plain"
                onClick={() => handleSelectView && handleSelectView('chat')}
                accessibilityLabel="Return to Agent Chat"
              >
                ← Back to Agent Chat
              </Button>
            )}
            <InlineStack gap="200" blockAlign="center">
              <Text variant="headingSm" as="h1">
                Shopify Agent
              </Text>
              <Text variant="bodySm" tone="subdued">
                • AI Commerce Readiness
              </Text>
            </InlineStack>
          </InlineStack>

          <InlineStack gap="200" blockAlign="center">
            {activeShop && (
              <Badge tone={shopifyStatus === 'connected' ? 'info' : 'attention'}>
                {shopDetails?.name ? `${shopDetails.name} (${activeShop})` : activeShop}
              </Badge>
            )}
            <Badge tone={isHealthy ? 'success' : 'critical'}>
              {isHealthy ? 'Backend Online' : 'Backend Offline'}
            </Badge>
            <Badge tone={shopifyStatus === 'connected' ? 'success' : shopifyStatus === 'checking' ? 'info' : 'attention'}>
              {shopifyStatus === 'connected' ? 'Shopify Connected' : shopifyStatus === 'checking' ? 'Shopify Connecting...' : 'Shopify Attention Needed'}
            </Badge>
            {!isHealthy && onRetryHealth && (
              <Button size="micro" onClick={onRetryHealth}>
                Retry
              </Button>
            )}
            {onOpenSettings && (
              <Button size="slim" onClick={onOpenSettings}>
                ⚙️ Settings
              </Button>
            )}
          </InlineStack>
        </header>

        {/* View Body */}
        <div
          style={{
            flex: 1,
            display: 'flex',
            flexDirection: 'column',
            minHeight: 0,
            overflowY: currentView === 'chat' ? 'hidden' : 'auto',
          }}
        >
          {currentView === 'chat' ? (
            children
          ) : (
            <Box padding="400">
              {children}
            </Box>
          )}
        </div>
      </main>
    </div>
  )
}

export default AppLayout
