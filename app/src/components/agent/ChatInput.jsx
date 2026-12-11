import { useState, useEffect } from 'react'
import {
  Badge,
  BlockStack,
  Box,
  Button,
  Card,
  Collapsible,
  Combobox,
  InlineStack,
  Listbox,
  Popover,
  Select,
  Spinner,
  Tag,
  Text,
  TextField,
  useBreakpoints,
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
  SlidersHorizontal,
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
      case 'categories':
        return ['category']
      case 'alttext':
        return ['alt_text']
      case 'all':
      default:
        return ['descriptionHtml', 'seo', 'media', 'title', 'tags', 'category', 'alt_text']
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

    if (fields === 'categories' || fields === 'alttext') {
      const target_fields = getTargetFieldsArray(fields)
      const scopeBackend = getScopeBackend(scope)
      const product_ids = selectedProducts.map((p) => String(p.id || '').split('/').pop()).filter(Boolean)
      const typed = message.trim()
      let text = typed

      if (!text) {
        if (scope === 'all') {
          text =
            fields === 'categories'
              ? 'Which products are missing categories.'
              : 'Which products are missing alt text.'
        } else if (scope === 'one' && selectedProducts.length > 0) {
          text =
            fields === 'categories'
              ? `Fix missing category for ${selectedProducts[0].title}`
              : `Improve missing alt text for ${selectedProducts[0].title}`
        } else if (scope === 'selected' && selectedProducts.length > 0) {
          const names = selectedProducts.map((p) => p.title).join(', ')
          text =
            fields === 'categories'
              ? `Fix missing categories for selected products: ${names}.`
              : `Improve missing alt text for selected products: ${names}.`
        } else {
          return
        }
      }

      if ((scope === 'selected' || scope === 'one') && selectedProducts.length > 0) {
        onSendMessage(text, {
          scope: scopeBackend,
          product_ids,
          target_fields,
        })
      } else {
        onSendMessage(text, {
          scope: scopeBackend,
          target_fields,
        })
      }

      setMessage('')
      if (selectedProducts.length > 0) {
        setSelectedProducts([])
        setScope('all')
        setSearchQuery('')
        setShowDropdown(false)
      }
      return
    }

    const target_fields = getTargetFieldsArray(fields)
    const scopeBackend = getScopeBackend(scope)
    const product_ids = selectedProducts.map((p) => String(p.id || '').split('/').pop()).filter(Boolean)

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
        target_fields: ['media'],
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

  // --- compact composer (added) ---
  const { mdDown } = useBreakpoints()
  const [optionsOpen, setOptionsOpen] = useState(false)
  const [suggestionsOpen, setSuggestionsOpen] = useState(false)

  const scopeLabel =
    scope === 'all' ? 'All products'
      : scope === 'one' ? 'One product'
        : scope === 'incomplete' ? 'Incomplete products'
          : 'Selected products'
  const fieldsLabel =
    { all: 'All fields', description: 'Description', seo: 'SEO', images: 'Images', title: 'Title', tags: 'Tags', categories: 'Categories', alttext: 'Alt text' }[fields] ||
    'All fields'

  const handleScopeChange = (value) => {
    setScope(value)
    setSearchQuery('')
    if (value === 'all') {
      setSelectedProducts([])
      if (fields === 'images') setFields('all')
    } else if (value === 'one') {
      setSelectedProducts([])
    }
  }

  return (
    <Card padding="200">
      <BlockStack gap="200">
        <Collapsible
          open={!mdDown || suggestionsOpen}
          id="chat-suggestions"
          transition={{ duration: '150ms', timingFunction: 'ease-in-out' }}
        >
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
        </Collapsible>

        {(scope === 'selected' || scope === 'one') && (
          <Box
            background="bg-surface-secondary"
            padding="200"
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

        <div role="presentation" onKeyDown={handleKeyDown}>
          <TextField
            label="Message"
            labelHidden
            autoComplete="off"
            multiline={1}
            maxHeight={120}
            placeholder={
              scope === 'all'
                ? 'Ask Product Growth Agent...'
                : scope === 'incomplete'
                  ? 'Ask to audit or improve incomplete products...'
                  : selectedProducts.length > 0
                    ? `Ready to improve ${selectedProducts.length} selected product(s)...`
                    : 'Pick products above, or type your question...'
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
              />
            }
          />
        </div>

        <InlineStack gap="200" blockAlign="center" wrap>
          <Popover
            active={optionsOpen}
            preferredPosition="above"
            onClose={() => setOptionsOpen(false)}
            activator={
              <Button
                size="slim"
                icon={<SlidersHorizontal size={14} />}
                disclosure={optionsOpen ? 'up' : 'down'}
                onClick={() => setOptionsOpen((open) => !open)}
                accessibilityLabel="Scope and field options"
              >
                Options
              </Button>
            }
          >
            <Popover.Pane>
              <Box padding="300">
                <BlockStack gap="300">
                  <Select
                    label="Scope"
                    options={[
                      { label: 'All products', value: 'all' },
                      { label: 'One product', value: 'one' },
                      { label: 'Selected products', value: 'selected' },
                    ]}
                    value={scope}
                    onChange={handleScopeChange}
                  />
                  <Select
                    label="Fields"
                    options={[
                      { label: 'All fields', value: 'all' },
                      { label: 'Description', value: 'description' },
                      { label: 'SEO', value: 'seo' },
                      { label: 'Images', value: 'images', disabled: scope === 'all' },
                      { label: 'Title', value: 'title' },
                      { label: 'Tags', value: 'tags' },
                      { label: 'Categories', value: 'categories' },
                      { label: 'Alt text', value: 'alttext' },
                    ]}
                    value={fields}
                    onChange={setFields}
                  />
                </BlockStack>
              </Box>
            </Popover.Pane>
          </Popover>

          <Badge>{scopeLabel}</Badge>
          <Badge>{fieldsLabel}</Badge>

          {mdDown && (
            <Button
              size="slim"
              variant="tertiary"
              icon={<Sparkles size={14} />}
              disclosure={suggestionsOpen ? 'up' : 'down'}
              onClick={() => setSuggestionsOpen((open) => !open)}
            >
              Suggestions
            </Button>
          )}

          {(scope === 'one' || scope === 'selected') && (
            <Button
              size="slim"
              icon={<ImageIcon size={14} />}
              disabled={loading || disabled || selectedProducts.length === 0}
              onClick={handleGenerateImages}
            >
              Generate Image
            </Button>
          )}
        </InlineStack>
      </BlockStack>
    </Card>
  )
}

export default ChatInput