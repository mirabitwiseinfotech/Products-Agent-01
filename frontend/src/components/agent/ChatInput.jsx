import { useState, useEffect, useRef } from 'react'
import { searchShopifyProducts } from '../../services/api'

const QUICK_PROMPTS = [
  'Audit my catalog.',
  'How many products are in my catalog?',
  'Find products with missing descriptions.',
  'Find products with missing images.',
  'Show my pending proposals.',
  'What changes have already been approved?',
]

export function ChatInput({ onSendMessage, loading = false, disabled = false }) {
  const [message, setMessage] = useState('')
  const [scope, setScope] = useState('all') // 'all' | 'single' | 'multiple'
  const [fields, setFields] = useState('both') // 'both' | 'desc' | 'seo'
  const [selectedProducts, setSelectedProducts] = useState([])
  const [searchQuery, setSearchQuery] = useState('')
  const [searchResults, setSearchResults] = useState([])
  const [isSearching, setIsSearching] = useState(false)
  const [showDropdown, setShowDropdown] = useState(false)

  const dropdownRef = useRef(null)

  // Live Shopify product search with debounce
  useEffect(() => {
    if (!searchQuery.trim() || scope === 'all') {
      setSearchResults([])
      setIsSearching(false)
      return
    }

    const timer = setTimeout(async () => {
      try {
        setIsSearching(true)
        const products = await searchShopifyProducts(searchQuery.trim())
        setSearchResults(products || [])
        setShowDropdown(true)
      } catch (err) {
        setSearchResults([])
      } finally {
        setIsSearching(false)
      }
    }, 250)

    return () => clearTimeout(timer)
  }, [searchQuery, scope])

  // Click outside to close dropdown
  useEffect(() => {
    const handleClickOutside = (e) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target)) {
        setShowDropdown(false)
      }
    }
    document.addEventListener('mousedown', handleClickOutside)
    return () => document.removeEventListener('mousedown', handleClickOutside)
  }, [])

  const handleSelectProduct = (product) => {
    if (scope === 'single') {
      setSelectedProducts([product])
      setShowDropdown(false)
      setSearchQuery('')
    } else if (scope === 'multiple') {
      if (!selectedProducts.some((p) => p.id === product.id)) {
        setSelectedProducts((prev) => [...prev, product])
      }
      setSearchQuery('')
    }
  }

  const handleRemoveProduct = (productId) => {
    setSelectedProducts((prev) => prev.filter((p) => p.id !== productId))
  }

  const handleSend = () => {
    if (loading || disabled) return

    let target_fields = ['descriptionHtml', 'seo']
    if (fields === 'desc') target_fields = ['descriptionHtml']
    if (fields === 'seo') target_fields = ['seo']

    let scopeBackend = 'all_products'
    if (scope === 'single') scopeBackend = 'specific_product'
    if (scope === 'multiple') scopeBackend = 'selected_products'

    const product_ids = selectedProducts.map((p) => p.id)

    let text = message.trim()
    if (!text) {
      const fieldDesc =
        fields === 'both' ? 'descriptions and SEO' : fields === 'seo' ? 'SEO' : 'descriptions'

      if (scope === 'all') {
        text = `Improve ${fieldDesc} for all products.`
      } else if (scope === 'single' && selectedProducts.length > 0) {
        const title = selectedProducts[0].title
        text = `Improve ${fieldDesc} for ${title}.`
      } else if (scope === 'multiple' && selectedProducts.length > 0) {
        const names = selectedProducts.map((p) => p.title).join(', ')
        text = `Improve ${fieldDesc} for these selected products: ${names}.`
      } else {
        return // Nothing selected and no message typed
      }
    }

    onSendMessage(text, {
      scope: scopeBackend,
      product_ids,
      target_fields,
    })

    setMessage('')
  }

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSend()
    }
  }

  const canSend = Boolean(
    message.trim() ||
      (scope === 'all') ||
      (scope === 'single' && selectedProducts.length > 0) ||
      (scope === 'multiple' && selectedProducts.length > 0)
  )

  return (
    <div
      style={{
        maxWidth: '840px',
        width: '100%',
        margin: '0 auto',
        padding: '0 16px 16px 16px',
      }}
    >
      {/* Scope and Field Selector Bar */}
      <div
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '8px',
          backgroundColor: '#ffffff',
          border: '1px solid #d2d5d8',
          borderRadius: '12px 12px 0 0',
          padding: '8px 12px',
          borderBottom: 'none',
          boxShadow: '0 1px 3px rgba(0,0,0,0.03)',
        }}
      >
        {/* Product Scope Options */}
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          <span style={{ fontSize: '11px', fontWeight: '600', color: '#6d7175', textTransform: 'uppercase' }}>
            Scope:
          </span>
          <button
            type="button"
            onClick={() => {
              setScope('all')
              setSelectedProducts([])
              setSearchQuery('')
            }}
            style={{
              fontSize: '12px',
              fontWeight: scope === 'all' ? '600' : '400',
              padding: '4px 10px',
              borderRadius: '14px',
              border: scope === 'all' ? '1px solid #008060' : '1px solid #d2d5d8',
              backgroundColor: scope === 'all' ? '#f0fdf4' : '#ffffff',
              color: scope === 'all' ? '#008060' : '#303030',
              cursor: 'pointer',
              transition: 'all 0.15s ease',
            }}
          >
            🌐 All Products
          </button>
          <button
            type="button"
            onClick={() => {
              setScope('single')
              setSelectedProducts([])
              setSearchQuery('')
            }}
            style={{
              fontSize: '12px',
              fontWeight: scope === 'single' ? '600' : '400',
              padding: '4px 10px',
              borderRadius: '14px',
              border: scope === 'single' ? '1px solid #008060' : '1px solid #d2d5d8',
              backgroundColor: scope === 'single' ? '#f0fdf4' : '#ffffff',
              color: scope === 'single' ? '#008060' : '#303030',
              cursor: 'pointer',
              transition: 'all 0.15s ease',
            }}
          >
            📦 One Product
          </button>
          <button
            type="button"
            onClick={() => {
              setScope('multiple')
              setSelectedProducts([])
              setSearchQuery('')
            }}
            style={{
              fontSize: '12px',
              fontWeight: scope === 'multiple' ? '600' : '400',
              padding: '4px 10px',
              borderRadius: '14px',
              border: scope === 'multiple' ? '1px solid #008060' : '1px solid #d2d5d8',
              backgroundColor: scope === 'multiple' ? '#f0fdf4' : '#ffffff',
              color: scope === 'multiple' ? '#008060' : '#303030',
              cursor: 'pointer',
              transition: 'all 0.15s ease',
            }}
          >
            📑 Multiple Products
          </button>
        </div>

        {/* Target Field Options */}
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          <span style={{ fontSize: '11px', fontWeight: '600', color: '#6d7175', textTransform: 'uppercase' }}>
            Fields:
          </span>
          <button
            type="button"
            onClick={() => setFields('both')}
            style={{
              fontSize: '12px',
              fontWeight: fields === 'both' ? '600' : '400',
              padding: '4px 10px',
              borderRadius: '14px',
              border: fields === 'both' ? '1px solid #008060' : '1px solid #d2d5d8',
              backgroundColor: fields === 'both' ? '#f0fdf4' : '#ffffff',
              color: fields === 'both' ? '#008060' : '#303030',
              cursor: 'pointer',
              transition: 'all 0.15s ease',
            }}
          >
            ✨ Description + SEO
          </button>
          <button
            type="button"
            onClick={() => setFields('desc')}
            style={{
              fontSize: '12px',
              fontWeight: fields === 'desc' ? '600' : '400',
              padding: '4px 10px',
              borderRadius: '14px',
              border: fields === 'desc' ? '1px solid #008060' : '1px solid #d2d5d8',
              backgroundColor: fields === 'desc' ? '#f0fdf4' : '#ffffff',
              color: fields === 'desc' ? '#008060' : '#303030',
              cursor: 'pointer',
              transition: 'all 0.15s ease',
            }}
          >
            📝 Description
          </button>
          <button
            type="button"
            onClick={() => setFields('seo')}
            style={{
              fontSize: '12px',
              fontWeight: fields === 'seo' ? '600' : '400',
              padding: '4px 10px',
              borderRadius: '14px',
              border: fields === 'seo' ? '1px solid #008060' : '1px solid #d2d5d8',
              backgroundColor: fields === 'seo' ? '#f0fdf4' : '#ffffff',
              color: fields === 'seo' ? '#008060' : '#303030',
              cursor: 'pointer',
              transition: 'all 0.15s ease',
            }}
          >
            🔍 SEO
          </button>
        </div>
      </div>

      {/* Selected Products / Live Product Search Box */}
      {(scope === 'single' || scope === 'multiple') && (
        <div
          ref={dropdownRef}
          style={{
            position: 'relative',
            backgroundColor: '#fafbfb',
            border: '1px solid #d2d5d8',
            borderTop: 'none',
            padding: '8px 12px',
          }}
        >
          {/* Selected Products Chips */}
          {selectedProducts.length > 0 && (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', marginBottom: '8px' }}>
              {selectedProducts.map((p) => (
                <span
                  key={p.id}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '6px',
                    backgroundColor: '#e4e5e7',
                    padding: '3px 8px',
                    borderRadius: '12px',
                    fontSize: '12px',
                    color: '#202223',
                  }}
                >
                  <span style={{ fontWeight: '500' }}>{p.title}</span>
                  <span style={{ fontSize: '10px', color: '#6d7175' }}>({p.numeric_id || p.id.split('/').pop()})</span>
                  <button
                    type="button"
                    onClick={() => handleRemoveProduct(p.id)}
                    style={{
                      border: 'none',
                      background: 'none',
                      cursor: 'pointer',
                      padding: 0,
                      fontWeight: 'bold',
                      color: '#6d7175',
                    }}
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
          )}

          {/* Search Input for Live Shopify Catalog */}
          {(scope === 'multiple' || (scope === 'single' && selectedProducts.length === 0)) && (
            <div style={{ position: 'relative' }}>
              <input
                type="text"
                placeholder={
                  scope === 'single'
                    ? 'Search live Shopify product by title (e.g. Marigold, Hanging Pot)...'
                    : 'Search live Shopify products to add to selection...'
                }
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                onFocus={() => {
                  if (searchResults.length > 0) setShowDropdown(true)
                }}
                style={{
                  width: '100%',
                  padding: '6px 10px',
                  fontSize: '13px',
                  borderRadius: '6px',
                  border: '1px solid #c9cccf',
                  outline: 'none',
                  backgroundColor: '#ffffff',
                }}
              />
              {isSearching && (
                <span
                  style={{
                    position: 'absolute',
                    right: '10px',
                    top: '50%',
                    transform: 'translateY(-50%)',
                    fontSize: '11px',
                    color: '#6d7175',
                  }}
                >
                  Searching Shopify...
                </span>
              )}
            </div>
          )}

          {/* Live Search Autocomplete Dropdown */}
          {showDropdown && searchResults.length > 0 && (
            <div
              style={{
                position: 'absolute',
                top: '100%',
                left: 12,
                right: 12,
                backgroundColor: '#ffffff',
                border: '1px solid #c9cccf',
                borderRadius: '0 0 8px 8px',
                boxShadow: '0 4px 12px rgba(0,0,0,0.1)',
                maxHeight: '220px',
                overflowY: 'auto',
                zIndex: 100,
              }}
            >
              {searchResults.map((product) => {
                const isSelected = selectedProducts.some((p) => p.id === product.id)
                return (
                  <div
                    key={product.id}
                    onClick={() => handleSelectProduct(product)}
                    style={{
                      padding: '8px 12px',
                      cursor: 'pointer',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      borderBottom: '1px solid #f1f2f3',
                      backgroundColor: isSelected ? '#f0fdf4' : '#ffffff',
                    }}
                    onMouseEnter={(e) => (e.currentTarget.style.backgroundColor = isSelected ? '#dcfce7' : '#f6f6f7')}
                    onMouseLeave={(e) => (e.currentTarget.style.backgroundColor = isSelected ? '#f0fdf4' : '#ffffff')}
                  >
                    <div>
                      <div style={{ fontSize: '13px', fontWeight: '500', color: '#202223' }}>
                        {product.title}
                      </div>
                      <div style={{ fontSize: '11px', color: '#6d7175' }}>
                        ID: {product.numeric_id || product.id} {product.vendor ? `| Vendor: ${product.vendor}` : ''}
                      </div>
                    </div>
                    {isSelected && (
                      <span style={{ fontSize: '12px', color: '#008060', fontWeight: '600' }}>✓ Selected</span>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </div>
      )}

      {/* Main Input Box */}
      <div
        style={{
          display: 'flex',
          alignItems: 'flex-end',
          gap: '8px',
          backgroundColor: '#ffffff',
          border: '1px solid #c9cccf',
          borderRadius:
            scope === 'all'
              ? '0 0 16px 16px'
              : '0 0 16px 16px',
          padding: '10px 14px',
          boxShadow: '0 2px 6px rgba(0,0,0,0.06)',
          transition: 'border-color 0.2s ease, box-shadow 0.2s ease',
        }}
      >
        <textarea
          rows={1}
          placeholder={
            scope === 'all'
              ? 'Click send or type additional instructions for all products...'
              : selectedProducts.length > 0
              ? `Ready to improve ${selectedProducts.length} selected product(s). Click send or type details...`
              : 'Search and select products above, or type your request...'
          }
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          onKeyDown={handleKeyDown}
          disabled={loading || disabled}
          style={{
            flex: 1,
            border: 'none',
            outline: 'none',
            resize: 'none',
            fontSize: '14px',
            lineHeight: '1.4',
            fontFamily: 'inherit',
            maxHeight: '160px',
            padding: '2px 0',
            backgroundColor: 'transparent',
          }}
        />

        <button
          type="button"
          onClick={handleSend}
          disabled={!canSend || loading || disabled}
          style={{
            width: '32px',
            height: '32px',
            borderRadius: '50%',
            backgroundColor: canSend && !loading && !disabled ? '#008060' : '#e1e3e5',
            color: '#ffffff',
            border: 'none',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            cursor: canSend && !loading && !disabled ? 'pointer' : 'not-allowed',
            transition: 'background-color 0.2s ease',
            flexShrink: 0,
          }}
          title="Send message"
        >
          <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor">
            <path
              fillRule="evenodd"
              d="M8 14a.75.75 0 0 1-.75-.75V3.56L4.03 6.78a.75.75 0 0 1-1.06-1.06l4.5-4.5a.75.75 0 0 1 1.06 0l4.5 4.5a.75.75 0 1 1-1.06 1.06L8.75 3.56v9.69A.75.75 0 0 1 8 14z"
            />
          </svg>
        </button>
      </div>

      {/* Quick Prompts */}
      <div
        style={{
          display: 'flex',
          gap: '8px',
          overflowX: 'auto',
          paddingTop: '8px',
          scrollbarWidth: 'none',
        }}
      >
        {QUICK_PROMPTS.map((prompt) => (
          <button
            key={prompt}
            type="button"
            onClick={() => !loading && onSendMessage(prompt)}
            disabled={loading || disabled}
            style={{
              whiteSpace: 'nowrap',
              fontSize: '11px',
              fontWeight: '500',
              padding: '4px 10px',
              borderRadius: '16px',
              border: '1px solid #e1e3e5',
              backgroundColor: '#ffffff',
              color: '#6d7175',
              cursor: loading || disabled ? 'not-allowed' : 'pointer',
              transition: 'all 0.15s ease',
            }}
            onMouseEnter={(e) => {
              if (!loading && !disabled) e.currentTarget.style.backgroundColor = '#f6f6f7'
            }}
            onMouseLeave={(e) => {
              if (!loading && !disabled) e.currentTarget.style.backgroundColor = '#ffffff'
            }}
          >
            {prompt}
          </button>
        ))}
      </div>
    </div>
  )
}

export default ChatInput
