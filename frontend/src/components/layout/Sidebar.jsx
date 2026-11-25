export function Sidebar({
  collapsed = false,
  onToggleCollapse,
  onNewChat,
  activeConversationId = null,
  recentChats = [],
  onSelectConversation,
  activeShop = null,
  connectedStores = [],
  onSelectShop,
  shopDetails = null,
  shopifyStatus = 'connected',
  isHealthy = true,
  onOpenSettings,
}) {
  return (
    <aside
      style={{
        width: collapsed ? '68px' : '260px',
        minWidth: collapsed ? '68px' : '260px',
        backgroundColor: '#1a1d21',
        color: '#e8eaed',
        display: 'flex',
        flexDirection: 'column',
        height: '100vh',
        position: 'sticky',
        top: 0,
        transition: 'width 0.2s cubic-bezier(0.4, 0, 0.2, 1), min-width 0.2s cubic-bezier(0.4, 0, 0.2, 1)',
        zIndex: 100,
        boxShadow: '2px 0 8px rgba(0,0,0,0.15)',
        overflow: 'hidden',
      }}
    >
      {/* 1. Header & Identity */}
      <div
        style={{
          padding: '16px 12px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: collapsed ? 'center' : 'space-between',
          borderBottom: '1px solid #2d3139',
        }}
      >
        <button
          type="button"
          onClick={onNewChat}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '10px',
            background: 'none',
            border: 'none',
            color: '#ffffff',
            cursor: 'pointer',
            padding: '4px',
            textAlign: 'left',
          }}
          title="Shopify AI Agent"
        >
          <div
            style={{
              width: '36px',
              height: '36px',
              borderRadius: '8px',
              backgroundColor: '#008060',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontSize: '18px',
              flexShrink: 0,
              boxShadow: '0 2px 4px rgba(0,0,0,0.2)',
            }}
          >
            🤖
          </div>
          {!collapsed && (
            <div>
              <div style={{ fontWeight: '700', fontSize: '14px', letterSpacing: '-0.2px' }}>
                Shopify Agent
              </div>
              <div style={{ fontSize: '11px', color: '#9aa0a6' }}>Commerce Readiness</div>
            </div>
          )}
        </button>

        {/* Toggle Collapse */}
        <button
          type="button"
          onClick={onToggleCollapse}
          style={{
            background: 'none',
            border: 'none',
            color: '#9aa0a6',
            cursor: 'pointer',
            padding: '6px',
            borderRadius: '6px',
            display: collapsed ? 'none' : 'flex',
            alignItems: 'center',
            justifyContent: 'center',
          }}
          title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
            <polyline points="15 18 9 12 15 6" />
          </svg>
        </button>
      </div>

      {/* 2. New Chat Button */}
      <div style={{ padding: '12px' }}>
        <button
          type="button"
          onClick={onNewChat}
          style={{
            width: '100%',
            display: 'flex',
            alignItems: 'center',
            justifyContent: collapsed ? 'center' : 'flex-start',
            gap: '10px',
            padding: '10px 14px',
            borderRadius: '8px',
            border: '1px solid #363a45',
            backgroundColor: '#262930',
            color: '#ffffff',
            fontSize: '13px',
            fontWeight: '600',
            cursor: 'pointer',
            transition: 'background-color 0.15s ease',
          }}
          title="Start new conversation"
        >
          <span style={{ fontSize: '16px' }}>+</span>
          {!collapsed && <span>New Chat</span>}
        </button>
      </div>

      {/* 3. Main Scrollable List: Unified Recents */}
      <div style={{ flex: 1, overflowY: 'auto', padding: '6px 8px' }}>
        {!collapsed ? (
          <div>
            <div
              style={{
                fontSize: '11px',
                fontWeight: '700',
                color: '#80868b',
                textTransform: 'uppercase',
                padding: '6px 10px',
                letterSpacing: '0.8px',
              }}
            >
              RECENTS
            </div>

            {recentChats.length === 0 ? (
              <div style={{ padding: '8px 10px', fontSize: '12px', color: '#6d7175' }}>
                No recent conversations
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '2px', marginTop: '4px' }}>
                {recentChats.map((chat) => {
                  const isActive = chat.id === activeConversationId
                  const isProcessing = Boolean(chat.isLoading)
                  return (
                    <button
                      key={chat.id}
                      type="button"
                      onClick={() => onSelectConversation && onSelectConversation(chat.id)}
                      style={{
                        width: '100%',
                        display: 'flex',
                        alignItems: 'center',
                        gap: '10px',
                        padding: '9px 12px',
                        borderRadius: '8px',
                        border: 'none',
                        backgroundColor: isActive ? '#2d3139' : 'transparent',
                        color: isActive ? '#ffffff' : '#bdc1c6',
                        fontSize: '13px',
                        fontWeight: isActive ? '600' : '400',
                        cursor: 'pointer',
                        textAlign: 'left',
                        transition: 'background-color 0.15s ease, color 0.15s ease',
                      }}
                      onMouseEnter={(e) => {
                        if (!isActive) {
                          e.currentTarget.style.backgroundColor = '#23262c'
                          e.currentTarget.style.color = '#ffffff'
                        }
                      }}
                      onMouseLeave={(e) => {
                        if (!isActive) {
                          e.currentTarget.style.backgroundColor = 'transparent'
                          e.currentTarget.style.color = '#bdc1c6'
                        }
                      }}
                      title={chat.title || chat.id}
                    >
                      <span style={{ fontSize: '14px', flexShrink: 0, opacity: isActive ? 1 : 0.7 }}>
                        💬
                      </span>
                      <span
                        style={{
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                          flex: 1,
                        }}
                      >
                        {chat.title || `Chat ${chat.id.slice(0, 8)}`}
                      </span>
                      {isProcessing && (
                        <span
                          style={{
                            width: '7px',
                            height: '7px',
                            borderRadius: '50%',
                            backgroundColor: '#008060',
                            flexShrink: 0,
                            boxShadow: '0 0 6px #008060',
                          }}
                          title="Processing request"
                        />
                      )}
                    </button>
                  )
                })}
              </div>
            )}
          </div>
        ) : (
          /* Collapsed Recents icon list */
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '6px' }}>
            {recentChats.slice(0, 10).map((chat) => {
              const isActive = chat.id === activeConversationId
              return (
                <button
                  key={chat.id}
                  type="button"
                  onClick={() => onSelectConversation && onSelectConversation(chat.id)}
                  style={{
                    width: '40px',
                    height: '40px',
                    borderRadius: '8px',
                    border: 'none',
                    backgroundColor: isActive ? '#2d3139' : 'transparent',
                    color: isActive ? '#ffffff' : '#bdc1c6',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    cursor: 'pointer',
                    fontSize: '16px',
                  }}
                  title={chat.title || chat.id}
                >
                  💬
                </button>
              )
            })}
          </div>
        )}
      </div>

      {/* 4. Footer: Authorized Store Selector & Settings */}
      <div
        style={{
          padding: '12px',
          borderTop: '1px solid #2d3139',
          backgroundColor: '#15171a',
          display: 'flex',
          flexDirection: 'column',
          gap: '8px',
        }}
      >
        {/* Dynamic Store Selector */}
        {!collapsed && (
          <div
            style={{
              padding: '6px 8px',
              borderRadius: '6px',
              backgroundColor: '#202328',
              border: '1px solid #2d3139',
              display: 'flex',
              flexDirection: 'column',
              gap: '4px',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px', minWidth: 0 }}>
                <span
                  style={{
                    width: '8px',
                    height: '8px',
                    borderRadius: '50%',
                    backgroundColor:
                      !isHealthy ? '#d82c0d' : shopifyStatus === 'connected' ? '#008060' : '#b98900',
                    flexShrink: 0,
                  }}
                />
                <span style={{ fontSize: '11px', color: '#9aa0a6', textTransform: 'uppercase', letterSpacing: '0.5px' }}>
                  Store
                </span>
              </div>
              <button
                type="button"
                onClick={onOpenSettings}
                style={{
                  background: 'none',
                  border: 'none',
                  color: '#80868b',
                  fontSize: '11px',
                  cursor: 'pointer',
                  padding: '0 2px',
                }}
                title="Manage Store Connections"
              >
                Manage
              </button>
            </div>
            {connectedStores && connectedStores.length > 1 ? (
              <select
                value={activeShop || ''}
                onChange={(e) => onSelectShop && onSelectShop(e.target.value)}
                style={{
                  backgroundColor: '#1a1d21',
                  color: '#ffffff',
                  border: '1px solid #3c4043',
                  borderRadius: '4px',
                  padding: '4px 6px',
                  fontSize: '12px',
                  fontWeight: '600',
                  outline: 'none',
                  cursor: 'pointer',
                  width: '100%',
                }}
              >
                {connectedStores.map((store) => (
                  <option key={store.shop_domain} value={store.shop_domain}>
                    {store.shop_domain} {store.shop_domain === activeShop ? '• Active' : ''}
                  </option>
                ))}
              </select>
            ) : (
              <div
                onClick={onOpenSettings}
                style={{
                  cursor: 'pointer',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
                title={activeShop || 'Click to connect a store'}
              >
                <div style={{ fontSize: '12px', fontWeight: '600', color: '#ffffff', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {shopDetails?.name || activeShop || 'Connect Shopify Store'}
                </div>
                {activeShop && (
                  <div style={{ fontSize: '10px', color: '#9aa0a6', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {activeShop}
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {/* Settings Button */}
        <button
          type="button"
          onClick={onOpenSettings}
          style={{
            width: '100%',
            display: 'flex',
            alignItems: 'center',
            justifyContent: collapsed ? 'center' : 'flex-start',
            gap: '8px',
            padding: '8px 10px',
            borderRadius: '6px',
            border: 'none',
            background: 'none',
            color: '#bdc1c6',
            fontSize: '12px',
            cursor: 'pointer',
            transition: 'color 0.15s ease',
          }}
          title="Settings & Store Management"
        >
          <span style={{ fontSize: '15px' }}>⚙️</span>
          {!collapsed && <span>Settings</span>}
        </button>

        {/* Expand when collapsed button */}
        {collapsed && (
          <button
            type="button"
            onClick={onToggleCollapse}
            style={{
              width: '100%',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              background: 'none',
              border: 'none',
              color: '#9aa0a6',
              cursor: 'pointer',
              padding: '6px',
            }}
            title="Expand sidebar"
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <polyline points="9 18 15 12 9 6" />
            </svg>
          </button>
        )}
      </div>
    </aside>
  )
}

export default Sidebar
