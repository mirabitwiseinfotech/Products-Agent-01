import { useState, useEffect } from 'react'
import {
  Badge,
  BlockStack,
  Box,
  Button,
  ButtonGroup,
  Card,
  Combobox,
  InlineStack,
  Listbox,
  Spinner,
  Tag,
  Text,
  TextField,
} from '@shopify/polaris'
import {
  Send,
  FileText,
  Globe,
  Layers,
  Package,
  Search,
  Sparkles,
  Image as ImageIcon,
  Tag as TagIcon,
  CheckCircle,
} from 'lucide-react'
import { searchShopifyProducts } from '../../services/api'

const QUICK_QUESTIONS = [
  'Audit my catalog.',
  'How many products are in my store?',
  'Find products with missing images.',
  'Find products with missing descriptions.',
  'Find products with weak SEO.',
  'What changes have already been approved?',
  'Show my pending proposals.',
]

export function ChatInput({ onSendMessage, loading = false, disabled = false }) {
  const [message, setMessage] = useState('')
  const [scope, setScope] = useState('all') // 'all' | 'incomplete' | 'selected'
  const [fields, setFields] = useState('all') // 'all' | 'description' | 'seo' | 'images' | 'title' | 'tags'
  const [selectedProducts, setSelectedProducts] = useState([])
  const [searchQuery, setSearchQuery] = useState('')
  const [searchResults, setSearchResults] = useState([])
  const [isSearching, setIsSearching] = useState(false)
  const [showDropdown, setShowDropdown] = useState(false)

  // Live Shopify product search with debounce
  useEffect(() => {
    if (!searchQuery.trim() || (scope !== 'selected' && scope !== 'one')) {
      setSearchResults([])
      setIsSearching(false)
      setShowDropdown(false)
      return
    }

    const timer = setTimeout(async () => {
      try {
        setIsSearching(true)
        const products = await searchShopifyProducts(searchQuery.trim())
        setSearchResults(products || [])
        setShowDropdown(true)
      } catch {
        setSearchResults([])
      } finally {
        setIsSearching(false)
      }
    }, 250)

    return () => clearTimeout(timer)
  }, [searchQuery, scope])

  const handleSelectProduct = (product) => {
    if (scope === 'one') {
      setSelectedProducts([product])
      setSearchQuery('')
      setSearchResults([])
      setShowDropdown(false)
      return
    }
    if (!selectedProducts.some((p) => p.id === product.id)) {
      setSelectedProducts((prev) => [...prev, product])
    }
    setSearchQuery('')
  }

  const handleRemoveProduct = (productId) => {
    setSelectedProducts((prev) => prev.filter((p) => p.id !== productId))
  }

  const getTargetFieldsArray = (fieldVal) => {
    switch (fieldVal) {
      case 'description':
        return ['descriptionHtml']
      case 'seo':
        return ['seo']
      case 'images':
        return ['media']
      case 'title':
        return ['title']
      case 'tags':
        return ['tags']
      case 'all':
      default:
        return ['descriptionHtml', 'seo', 'media', 'tags']
    }
  }

  const getScopeBackend = (scopeVal) => {
    switch (scopeVal) {
      case 'incomplete':
        return 'incomplete_products'
      case 'selected':
      case 'one':
        return 'selected_products'
      case 'all':
      default:
        return 'all_products'
    }
  }

  const handleSend = () => {
    if (loading || disabled) return

    const target_fields = getTargetFieldsArray(fields)
    const scopeBackend = getScopeBackend(scope)
    const product_ids = selectedProducts.map((p) => p.id)

    const rawTypedMessage = message.trim()
    let text = rawTypedMessage

    if (!text) {
      const fieldDesc =
        fields === 'all'
          ? 'all catalog fields'
          : fields === 'description'
            ? 'descriptions'
            : fields.toUpperCase()

      if (scope === 'all') {
        text = `Improve ${fieldDesc} for all products.`
      } else if (scope === 'incomplete') {
        text = `Improve ${fieldDesc} for incomplete products.`
      } else if (scope === 'one' && selectedProducts.length > 0) {
        text = `Improve ${fieldDesc} for ${selectedProducts[0].title}.`
      } else if (scope === 'selected' && selectedProducts.length > 0) {
        const names = selectedProducts.map((p) => p.title).join(', ')
        text = `Improve ${fieldDesc} for selected products: ${names}.`
      } else {
        return
      }
    }

    if (!rawTypedMessage) {
      onSendMessage(text, {
        scope: scopeBackend,
        product_ids,
        target_fields,
      })
    } else if ((scope === 'selected' || scope === 'one') && selectedProducts.length > 0) {
      const explicitOptions = {
        scope: 'selected_products',
        product_ids,
      }
      if (fields !== 'all') {
        explicitOptions.target_fields = target_fields
      }
      onSendMessage(text, explicitOptions)
    } else if (scope === 'incomplete') {
      const explicitOptions = {
        scope: 'incomplete_products',
      }
      if (fields !== 'all') {
        explicitOptions.target_fields = target_fields
      }
      onSendMessage(text, explicitOptions)
    } else {
      if (fields !== 'all') {
        onSendMessage(text, { target_fields })
      } else {
        onSendMessage(text)
      }
    }

    setMessage('')
    if (selectedProducts.length > 0) {
      setSelectedProducts([])
      setScope('all')
      setSearchQuery('')
      setShowDropdown(false)
    }
  }

  const handleGenerateImages = async () => {
    if (loading || disabled || selectedProducts.length === 0) return
    const targets = [...selectedProducts]
    setSelectedProducts([])
    setScope('all')
    setSearchQuery('')
    setShowDropdown(false)
    for (const prod of targets) {
      const pid = String(prod.id || '').split('/').pop()
      if (!pid) continue
      await onSendMessage(`Generate actual product image for ${prod.title}`, {
        scope: 'specific_product',
        product_ids: [pid],
      })
    }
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
    (scope === 'incomplete') ||
    (scope === 'selected' && selectedProducts.length > 0) ||
    (scope === 'one' && selectedProducts.length > 0)
  )

  return (
    <Card padding="300">
      <BlockStack gap="300">
        {/* Quick Action Chips */}
        <InlineStack gap="100" wrap>
          {QUICK_QUESTIONS.map((q) => (
            <Button
              key={q}
              size="micro"
              onClick={() => !loading && onSendMessage(q)}
              disabled={loading || disabled}
            >
              {q}
            </Button>
          ))}
        </InlineStack>

        {/* Selected Products Autocomplete for Live Catalog when Scope is Selected */}
        {(scope === 'selected' || scope === 'one') && (
          <Box
            background="bg-surface-secondary"
            padding="300"
            borderRadius="200"
            borderWidth="025"
            borderColor="border"
          >
            <BlockStack gap="200">
              {selectedProducts.length > 0 && (
                <InlineStack gap="150" wrap>
                  {selectedProducts.map((p) => (
                    <Tag
                      key={p.id}
                      onRemove={() => handleRemoveProduct(p.id)}
                      accessibilityLabel={`Remove ${p.title}`}
                    >
                      {`${p.title} (${p.numeric_id || p.id.split('/').pop()})`}
                    </Tag>
                  ))}
                </InlineStack>
              )}

              <Combobox
                allowMultiple={scope !== 'one'}
                preferredPosition="above"
                maxHeight="220px"
                onClose={() => setShowDropdown(false)}
                activator={
                  <Combobox.TextField
                    label="Search Shopify products"
                    labelHidden
                    autoComplete="off"
                    value={searchQuery}
                    placeholder={scope === 'one' ? 'Search one product in your live Shopify store...' : 'Search live Shopify catalog by product title...'}
                    prefix={<Search size={14} />}
                    suffix={
                      isSearching ? (
                        <Spinner size="small" accessibilityLabel="Searching Shopify" />
                      ) : undefined
                    }
                    onChange={(value) => {
                      setSearchQuery(value)
                      if (!value.trim()) setShowDropdown(false)
                    }}
                    onFocus={() => {
                      if (searchResults.length > 0) setShowDropdown(true)
                    }}
                  />
                }
              >
                {showDropdown && searchResults.length > 0 ? (
                  <Listbox
                    onSelect={(selectedId) => {
                      const matched = searchResults.find((p) => p.id === selectedId)
                      if (matched) handleSelectProduct(matched)
                    }}
                  >
                    {searchResults.map((product) => {
                      const isSelected = selectedProducts.some((p) => p.id === product.id)
                      return (
                        <Listbox.Option
                          key={product.id}
                          value={product.id}
                          selected={isSelected}
                          accessibilityLabel={product.title}
                        >
                          <InlineStack align="space-between" blockAlign="center" gap="200">
                            <BlockStack gap="050">
                              <Text variant="bodyMd" as="span" fontWeight="medium">
                                {product.title}
                              </Text>
                              <Text variant="bodyXs" as="span" tone="subdued">
                                {`ID: ${product.numeric_id || product.id}${product.vendor ? ` | Vendor: ${product.vendor}` : ''}`}
                              </Text>
                            </BlockStack>
                            {isSelected && <Badge tone="success">Selected</Badge>}
                          </InlineStack>
                        </Listbox.Option>
                      )
                    })}
                  </Listbox>
                ) : null}
              </Combobox>
            </BlockStack>
          </Box>
        )}

        {/* Main Input Box with Send Button */}
        <div role="presentation" onKeyDown={handleKeyDown}>
          <TextField
            label="Message"
            labelHidden
            autoComplete="off"
            multiline={2}
            autoSize
            maxHeight={160}
            placeholder={
              scope === 'all'
                ? 'Ask Product Growth Agent or give instructions for your store...'
                : scope === 'incomplete'
                  ? 'Ask to audit or improve incomplete products...'
                  : selectedProducts.length > 0
                    ? `Ready to improve ${selectedProducts.length} selected product(s)...`
                    : 'Search and pick products above, or type your question...'
            }
            value={message}
            onChange={(value) => setMessage(value)}
            disabled={loading || disabled}
            connectedRight={
              <Button
                variant="primary"
                onClick={handleSend}
                disabled={!canSend || loading || disabled}
                icon={<Send size={16} />}
                accessibilityLabel="Send message"
              >
                Send
              </Button>
            }
          />
        </div>

        {/* Scope and Field Selectors */}
        <InlineStack align="space-between" blockAlign="center" gap="200" wrap>
          {/* Scope Selector */}
          <InlineStack gap="100" blockAlign="center" wrap>
            <Text variant="bodyXs" as="span" fontWeight="semibold" tone="subdued">
              Scope:
            </Text>
            <ButtonGroup gap="tight">
              <Button
                size="slim"
                pressed={scope === 'all'}
                variant={scope === 'all' ? 'primary' : undefined}
                icon={<Globe size={14} />}
                onClick={() => {
                  setScope('all')
                  setSelectedProducts([])
                  setSearchQuery('')
                  if (fields === 'images') {
                    setFields('all')
                  }
                }}
              >
                All Products
              </Button>
              <Button
                size="slim"
                pressed={scope === 'one'}
                variant={scope === 'one' ? 'primary' : undefined}
                icon={<Search size={14} />}
                onClick={() => {
                  setScope('one')
                  setSelectedProducts([])
                  setSearchQuery('')
                }}
              >
                One Product
              </Button>
              <Button
                size="slim"
                pressed={scope === 'selected'}
                variant={scope === 'selected' ? 'primary' : undefined}
                icon={<Package size={14} />}
                onClick={() => {
                  setScope('selected')
                  setSearchQuery('')
                }}
              >
                Selected Products {selectedProducts.length > 0 ? `(${selectedProducts.length})` : ''}
              </Button>
            </ButtonGroup>
          </InlineStack>

          {/* Fields Selector */}
          <InlineStack gap="100" blockAlign="center" wrap>
            <Text variant="bodyXs" as="span" fontWeight="semibold" tone="subdued">
              Fields:
            </Text>
            <ButtonGroup gap="tight">
              <Button
                size="slim"
                pressed={fields === 'all'}
                variant={fields === 'all' ? 'primary' : undefined}
                icon={<Sparkles size={14} />}
                onClick={() => setFields('all')}
              >
                All Fields
              </Button>
              <Button
                size="slim"
                pressed={fields === 'description'}
                variant={fields === 'description' ? 'primary' : undefined}
                icon={<FileText size={14} />}
                onClick={() => setFields('description')}
              >
                Description
              </Button>
              <Button
                size="slim"
                pressed={fields === 'seo'}
                variant={fields === 'seo' ? 'primary' : undefined}
                icon={<Search size={14} />}
                onClick={() => setFields('seo')}
              >
                SEO
              </Button>
              <Button
                size="slim"
                pressed={fields === 'images'}
                variant={fields === 'images' ? 'primary' : undefined}
                icon={<ImageIcon size={14} />}
                disabled={scope === 'all'}
                onClick={() => setFields('images')}
              >
                Images
              </Button>
              <Button
                size="slim"
                variant="primary"
                icon={<ImageIcon size={14} />}
                disabled={loading || disabled || selectedProducts.length === 0}
                onClick={handleGenerateImages}
              >
                Generate Image
              </Button>
              <Button
                size="slim"
                pressed={fields === 'tags'}
                variant={fields === 'tags' ? 'primary' : undefined}
                icon={<TagIcon size={14} />}
                onClick={() => setFields('tags')}
              >
                Tags
              </Button>
            </ButtonGroup>
          </InlineStack>
        </InlineStack>
      </BlockStack>
    </Card>
  )
}

export default ChatInput
