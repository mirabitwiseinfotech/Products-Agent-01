import { useState, useEffect, useCallback } from 'react'
import {
  Card,
  Text,
  Badge,
  Button,
  InlineStack,
  BlockStack,
  Box,
  Modal,
  TextField,
  Select,
  Tag,
  EmptyState,
  Banner,
} from '@shopify/polaris'
import {
  listStoreMemories,
  createStoreMemory,
  updateStoreMemory,
  deleteStoreMemory,
  getRelevantMemories,
} from '../../services/memoryService'
import ConfirmDialog from '../../components/common/ConfirmDialog'
import LoadingState from '../../components/common/LoadingState'

const TYPE_OPTIONS = [
  { label: 'Brand Preference', value: 'brand_preference' },
  { label: 'Material Specification', value: 'material_spec' },
  { label: 'Product Knowledge', value: 'product_knowledge' },
  { label: 'Merchant Instruction', value: 'merchant_instruction' },
]

export function MemoryPage() {
  const [memories, setMemories] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  // Search relevant memories state
  const [searchQuery, setSearchQuery] = useState('')
  const [searchTags, setSearchTags] = useState('')
  const [relevantResults, setRelevantResults] = useState(null)
  const [searching, setSearching] = useState(false)

  // Modal State
  const [modalOpen, setModalOpen] = useState(false)
  const [editingMem, setEditingMem] = useState(null)
  const [title, setTitle] = useState('')
  const [content, setContent] = useState('')
  const [memoryType, setMemoryType] = useState('brand_preference')
  const [tagsInput, setTagsInput] = useState('')
  const [saving, setSaving] = useState(false)

  // Delete Confirm State
  const [deleteId, setDeleteId] = useState(null)
  const [deleting, setDeleting] = useState(false)

  const fetchMemories = useCallback(async () => {
    try {
      setLoading(true)
      setError(null)
      const data = await listStoreMemories()
      setMemories(data.memories || [])
    } catch {
      setError('Could not load store memories. Please check connection.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    let ignore = false
    listStoreMemories()
      .then((data) => {
        if (!ignore) {
          setMemories(data.memories || [])
          setLoading(false)
        }
      })
      .catch(() => {
        if (!ignore) {
          setError('Could not load store memories. Please check connection.')
          setLoading(false)
        }
      })
    return () => {
      ignore = true
    }
  }, [])

  const handleOpenAdd = () => {
    setEditingMem(null)
    setTitle('')
    setContent('')
    setMemoryType('brand_preference')
    setTagsInput('')
    setModalOpen(true)
  }

  const handleOpenEdit = (mem) => {
    setEditingMem(mem)
    setTitle(mem.title || '')
    setContent(mem.content || '')
    setMemoryType(mem.memory_type || 'brand_preference')
    setTagsInput((mem.tags || []).join(', '))
    setModalOpen(true)
  }

  const handleSave = async () => {
    if (!title.trim() || !content.trim()) return
    const tags = tagsInput
      .split(',')
      .map((t) => t.trim())
      .filter(Boolean)

    try {
      setSaving(true)
      if (editingMem) {
        await updateStoreMemory(editingMem.memory_id, {
          title,
          content,
          tags,
        })
      } else {
        await createStoreMemory({
          title,
          content,
          memory_type: memoryType,
          tags,
        })
      }
      setModalOpen(false)
      fetchMemories()
    } catch {
      setError('Failed to save store memory.')
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async () => {
    if (!deleteId) return
    try {
      setDeleting(true)
      await deleteStoreMemory(deleteId)
      setDeleteId(null)
      fetchMemories()
    } catch {
      setError('Failed to delete store memory.')
    } finally {
      setDeleting(false)
    }
  }

  const handleSearchRelevant = async () => {
    if (!searchQuery && !searchTags) {
      setRelevantResults(null)
      return
    }
    try {
      setSearching(true)
      const data = await getRelevantMemories(searchQuery, searchTags, 4)
      setRelevantResults(data.relevant_memories || [])
    } catch {
      setError('Failed to search relevant memories.')
    } finally {
      setSearching(false)
    }
  }

  return (
    <BlockStack gap="400">
      <Card>
        <InlineStack align="space-between" blockAlign="center">
          <BlockStack gap="100">
            <Text variant="headingMd" as="h2">
              Store Memory & Long-Term Preferences
            </Text>
            <Text variant="bodySm" tone="subdued">
              Explicit brand guidelines, materials knowledge, and persistent merchant memory scoped to this store.
            </Text>
          </BlockStack>
          <Button variant="primary" onClick={handleOpenAdd}>
            + Add Memory
          </Button>
        </InlineStack>
      </Card>

      {/* Relevant Memory Search / Test Sandbox */}
      <Card>
        <BlockStack gap="300">
          <Text variant="headingSm" as="h3">
            Semantic Relevance Testing
          </Text>
          <InlineStack gap="300" blockAlign="end">
            <div style={{ flex: 1 }}>
              <TextField
                label="Search Query"
                placeholder="e.g. indoor plant air purification"
                value={searchQuery}
                onChange={setSearchQuery}
                autoComplete="off"
              />
            </div>
            <div style={{ flex: 1 }}>
              <TextField
                label="Tags (comma-separated)"
                placeholder="e.g. indoor plant, foliage"
                value={searchTags}
                onChange={setSearchTags}
                autoComplete="off"
              />
            </div>
            <Button onClick={handleSearchRelevant} loading={searching}>
              Recall Relevant Memories
            </Button>
            {relevantResults && (
              <Button onClick={() => setRelevantResults(null)} variant="plain">
                Clear
              </Button>
            )}
          </InlineStack>

          {relevantResults && (
            <Box background="bg-surface-secondary" padding="300" borderRadius="200">
              <BlockStack gap="200">
                <Text variant="bodySm" tone="subdued">
                  Retrieved {relevantResults.length} relevant memories for prompt context:
                </Text>
                {relevantResults.length === 0 ? (
                  <Text variant="bodySm" tone="subdued">
                    No matching memories found for this query/tag combination.
                  </Text>
                ) : (
                  relevantResults.map((m) => (
                    <Box key={m.memory_id} background="bg-surface" padding="200" borderRadius="100">
                      <Text variant="headingXs">{m.title}</Text>
                      <Text variant="bodySm">{m.content}</Text>
                    </Box>
                  ))
                )}
              </BlockStack>
            </Box>
          )}
        </BlockStack>
      </Card>

      {error && (
        <Banner tone="critical" onDismiss={() => setError(null)}>
          <p>{error}</p>
        </Banner>
      )}

      {loading ? (
        <LoadingState message="Loading store memories..." />
      ) : memories.length === 0 ? (
        <Card>
          <EmptyState
            heading="No Store Memories Saved Yet"
            action={{
              content: 'Add First Store Memory',
              onAction: handleOpenAdd,
            }}
            image="https://cdn.shopify.com/s/files/1/0262/4071/2766/files/emptystate-files.png"
          >
            <p>
              Store memories preserve merchant preferences, technical facts, and brand nuances across sessions.
            </p>
          </EmptyState>
        </Card>
      ) : (
        <BlockStack gap="300">
          {memories.map((mem) => (
            <Card key={mem.memory_id}>
              <BlockStack gap="300">
                <InlineStack align="space-between" blockAlign="center">
                  <InlineStack gap="200" blockAlign="center">
                    <Text variant="headingSm" as="h3">
                      {mem.title}
                    </Text>
                    <Badge tone="info">{mem.memory_type || 'brand_preference'}</Badge>
                  </InlineStack>
                  <InlineStack gap="200">
                    <Button size="slim" onClick={() => handleOpenEdit(mem)}>
                      Edit
                    </Button>
                    <Button
                      size="slim"
                      tone="critical"
                      onClick={() => setDeleteId(mem.memory_id)}
                    >
                      Delete
                    </Button>
                  </InlineStack>
                </InlineStack>

                <Text variant="bodyMd" as="p">
                  {mem.content}
                </Text>

                {mem.tags && mem.tags.length > 0 && (
                  <InlineStack gap="100">
                    {mem.tags.map((tag) => (
                      <Tag key={tag}>{tag}</Tag>
                    ))}
                  </InlineStack>
                )}
              </BlockStack>
            </Card>
          ))}
        </BlockStack>
      )}

      {/* Add / Edit Modal */}
      <Modal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title={editingMem ? 'Edit Store Memory' : 'Add Store Memory'}
        primaryAction={{
          content: 'Save Memory',
          onAction: handleSave,
          loading: saving,
          disabled: !title.trim() || !content.trim(),
        }}
        secondaryActions={[
          {
            content: 'Cancel',
            onAction: () => setModalOpen(false),
          },
        ]}
      >
        <Modal.Section>
          <BlockStack gap="400">
            <TextField
              label="Memory Title"
              value={title}
              onChange={setTitle}
              placeholder="e.g. Air purification focus"
              autoComplete="off"
            />
            <TextField
              label="Content / Preference"
              value={content}
              onChange={setContent}
              multiline={3}
              placeholder="e.g. For outdoor structural bolts, highlight marine-grade 316 stainless steel corrosion resistance."
              autoComplete="off"
            />
            <Select
              label="Memory Type"
              options={TYPE_OPTIONS}
              value={memoryType}
              onChange={setMemoryType}
            />
            <TextField
              label="Tags (comma-separated)"
              value={tagsInput}
              onChange={setTagsInput}
              placeholder="e.g. indoor plant, foliage, succulent"
              autoComplete="off"
            />
          </BlockStack>
        </Modal.Section>
      </Modal>

      {/* Confirm Delete Dialog */}
      <ConfirmDialog
        open={Boolean(deleteId)}
        title="Delete Store Memory"
        message="Are you sure you want to delete this memory record? This action cannot be undone."
        onConfirm={handleDelete}
        onClose={() => setDeleteId(null)}
        loading={deleting}
      />
    </BlockStack>
  )
}

export default MemoryPage
