import { useState, useEffect, useCallback } from 'react'
import {
  Card,
  Text,
  Badge,
  Button,
  InlineStack,
  BlockStack,
  Modal,
  TextField,
  Select,
  Checkbox,
  EmptyState,
  Banner,
} from '@shopify/polaris'
import {
  listGuidelines,
  createGuideline,
  updateGuideline,
  toggleGuidelineStatus,
  deleteGuideline,
} from '../../services/guidelineService'
import ConfirmDialog from '../../components/common/ConfirmDialog'
import LoadingState from '../../components/common/LoadingState'

const CATEGORY_OPTIONS = [
  { label: 'General', value: 'general' },
  { label: 'Plant Care / Gardening', value: 'plant_care' },
  { label: 'Materials & Specifications', value: 'materials' },
  { label: 'Safety & Compliance', value: 'safety' },
  { label: 'Brand Voice & Tone', value: 'branding' },
  { label: 'SEO & Content', value: 'seo' },
]

export function GuidelinesPage() {
  const [rules, setRules] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  // Modal State
  const [modalOpen, setModalOpen] = useState(false)
  const [editingRule, setEditingRule] = useState(null)
  const [ruleText, setRuleText] = useState('')
  const [category, setCategory] = useState('general')
  const [isActive, setIsActive] = useState(true)
  const [saving, setSaving] = useState(false)

  // Delete Confirm State
  const [deleteId, setDeleteId] = useState(null)
  const [deleting, setDeleting] = useState(false)

  const fetchRules = useCallback(async () => {
    try {
      setLoading(true)
      setError(null)
      const data = await listGuidelines(false)
      setRules(data.rules || [])
    } catch {
      setError('Could not load merchant guidelines. Please check connection.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    let ignore = false
    listGuidelines(false)
      .then((data) => {
        if (!ignore) {
          setRules(data.rules || [])
          setLoading(false)
        }
      })
      .catch(() => {
        if (!ignore) {
          setError('Could not load merchant guidelines. Please check connection.')
          setLoading(false)
        }
      })
    return () => {
      ignore = true
    }
  }, [])

  const handleOpenAdd = () => {
    setEditingRule(null)
    setRuleText('')
    setCategory('general')
    setIsActive(true)
    setModalOpen(true)
  }

  const handleOpenEdit = (rule) => {
    setEditingRule(rule)
    setRuleText(rule.rule_text || '')
    setCategory(rule.category || 'general')
    setIsActive(rule.is_active !== false)
    setModalOpen(true)
  }

  const handleSave = async () => {
    if (!ruleText.trim()) return
    try {
      setSaving(true)
      if (editingRule) {
        await updateGuideline(editingRule.rule_id, {
          rule_text: ruleText,
          category,
          is_active: isActive,
        })
      } else {
        await createGuideline({
          rule_text: ruleText,
          category,
          is_active: isActive,
        })
      }
      setModalOpen(false)
      fetchRules()
    } catch {
      setError('Failed to save merchant guideline.')
    } finally {
      setSaving(false)
    }
  }

  const handleToggle = async (rule) => {
    try {
      await toggleGuidelineStatus(rule.rule_id, !rule.is_active)
      setRules((prev) =>
        prev.map((r) =>
          r.rule_id === rule.rule_id ? { ...r, is_active: !rule.is_active } : r
        )
      )
    } catch {
      setError('Failed to update guideline status.')
    }
  }

  const handleDelete = async () => {
    if (!deleteId) return
    try {
      setDeleting(true)
      await deleteGuideline(deleteId)
      setDeleteId(null)
      fetchRules()
    } catch {
      setError('Failed to delete guideline.')
    } finally {
      setDeleting(false)
    }
  }

  return (
    <BlockStack gap="400">
      <Card>
        <InlineStack align="space-between" blockAlign="center">
          <BlockStack gap="100">
            <Text variant="headingMd" as="h2">
              Merchant Guidelines & Business Rules
            </Text>
            <Text variant="bodySm" tone="subdued">
              Define natural-language instructions and domain guidelines that dynamically steer AI suggestions.
            </Text>
          </BlockStack>
          <Button variant="primary" onClick={handleOpenAdd}>
            + Add Guideline
          </Button>
        </InlineStack>
      </Card>

      {error && (
        <Banner tone="critical" onDismiss={() => setError(null)}>
          <p>{error}</p>
        </Banner>
      )}

      {loading ? (
        <LoadingState message="Loading merchant guidelines..." />
      ) : rules.length === 0 ? (
        <Card>
          <EmptyState
            heading="No Guidelines Created Yet"
            action={{
              content: 'Add First Guideline',
              onAction: handleOpenAdd,
            }}
            image="https://cdn.shopify.com/s/files/1/0262/4071/2766/files/emptystate-files.png"
          >
            <p>
              Guidelines allow you to enforce custom tone, care instructions, safety statements, or formatting rules across all product suggestions.
            </p>
          </EmptyState>
        </Card>
      ) : (
        <BlockStack gap="300">
          {rules.map((rule) => (
            <Card key={rule.rule_id}>
              <BlockStack gap="300">
                <InlineStack align="space-between" blockAlign="center">
                  <InlineStack gap="200" blockAlign="center">
                    <Badge tone={rule.is_active ? 'success' : 'subdued'}>
                      {rule.is_active ? 'Active' : 'Disabled'}
                    </Badge>
                    <Badge tone="info">{rule.category || 'general'}</Badge>
                  </InlineStack>
                  <InlineStack gap="200">
                    <Button size="slim" onClick={() => handleToggle(rule)}>
                      {rule.is_active ? 'Disable' : 'Enable'}
                    </Button>
                    <Button size="slim" onClick={() => handleOpenEdit(rule)}>
                      Edit
                    </Button>
                    <Button
                      size="slim"
                      tone="critical"
                      onClick={() => setDeleteId(rule.rule_id)}
                    >
                      Delete
                    </Button>
                  </InlineStack>
                </InlineStack>

                <Text variant="bodyMd" as="p">
                  "{rule.rule_text}"
                </Text>

                {rule.created_at && (
                  <Text variant="bodyXs" tone="subdued">
                    Created: {new Date(rule.created_at).toLocaleDateString()}
                  </Text>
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
        title={editingRule ? 'Edit Merchant Guideline' : 'Add New Merchant Guideline'}
        primaryAction={{
          content: 'Save Guideline',
          onAction: handleSave,
          loading: saving,
          disabled: !ruleText.trim(),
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
              label="Guideline Instruction"
              value={ruleText}
              onChange={setRuleText}
              multiline={3}
              placeholder="e.g. Always state sunlight requirements and watering frequency in a Care Guide section."
              autoComplete="off"
            />
            <Select
              label="Category"
              options={CATEGORY_OPTIONS}
              value={category}
              onChange={setCategory}
            />
            <Checkbox
              label="Active guideline (applied to AI suggestion prompts)"
              checked={isActive}
              onChange={setIsActive}
            />
          </BlockStack>
        </Modal.Section>
      </Modal>

      {/* Confirm Delete Dialog */}
      <ConfirmDialog
        open={Boolean(deleteId)}
        title="Delete Merchant Guideline"
        message="Are you sure you want to delete this guideline? This action cannot be undone."
        onConfirm={handleDelete}
        onClose={() => setDeleteId(null)}
        loading={deleting}
      />
    </BlockStack>
  )
}

export default GuidelinesPage
