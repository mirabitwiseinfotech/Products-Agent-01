import { ProgressBar as ScoreProgressBar, Badge as ScoreBadge, BlockStack as ScoreStack, Box as ScoreBox } from '@shopify/polaris'
import { Plus as LucidePlus, FileText as LucideFileText, Image as LucideImage, Link as LucideLink, Tag as LucideTag, Check as LucideCheck } from 'lucide-react'
import React from 'react'
import {
  Card,
  BlockStack,
  InlineStack,
  Text,
  Badge,
  DataTable,
  Divider,
  Banner,
  Box,
  Button,
} from '@shopify/polaris'

function renderStatusBadge(status) {
  const s = String(status || '').trim().toLowerCase()
  if (s === 'critical' || s === 'missing' || s === 'issue' || s === 'error' || s === 'failed') {
    return <Badge tone="critical">Critical / Missing</Badge>
  }
  if (s === 'warning' || s === 'weak' || s === 'insufficient' || s === 'missing alt') {
    return <Badge tone="warning">Warning</Badge>
  }
  return <Badge tone="success">Passed</Badge>
}

// Circular progress indicator matching ProductReportCard and Image 4
// score gauge (added): Polaris ProgressBar + Badge, tone from the same 80/50 thresholds
function ReadinessScoreGauge({ score = 0 }) {
  const value = Math.min(100, Math.max(0, Number(score) || 0))
  const badgeTone = value >= 80 ? 'success' : value >= 50 ? 'warning' : 'critical'
  const barTone = value >= 80 ? 'success' : value >= 50 ? 'highlight' : 'critical'
  return (
    <ScoreStack gap="100">
      <ScoreBadge tone={badgeTone}>{`${score}%`}</ScoreBadge>
      <ScoreBox minWidth="var(--p-width-2400)">
        <ScoreProgressBar
          progress={value}
          tone={barTone}
          size="small"
          animated={false}
          accessibilityLabel={`Readiness score ${score}%`}
        />
      </ScoreBox>
    </ScoreStack>
  )
}

// Inline SVG icons matching ProductReportCard style
function PlusIcon() {
  return <LucidePlus size={15} aria-hidden="true" />
}

function FileTextIcon() {
  return <LucideFileText size={15} aria-hidden="true" />
}

function ImageIcon() {
  return <LucideImage size={15} aria-hidden="true" />
}

function LinkIcon() {
  return <LucideLink size={15} aria-hidden="true" />
}

function TagIcon() {
  return <LucideTag size={15} aria-hidden="true" />
}

function CheckCircleIcon() {
  return <LucideCheck size={15} aria-hidden="true" />
}

function getRecommendationIcon(categoryName) {
  const c = String(categoryName || '').toLowerCase()
  if (c.includes('desc')) return <FileTextIcon />
  if (c.includes('seo') || c.includes('meta')) return <LinkIcon />
  if (c.includes('tag')) return <TagIcon />
  if (c.includes('alt') || c.includes('image') || c.includes('photo')) return <ImageIcon />
  return <CheckCircleIcon />
}

export function BulkReportCard({ reportData = {}, onSendMessage, onViewReport }) {
  if (!reportData || Object.keys(reportData).length === 0) {
    return (
      <Banner tone="critical" title="Inspection Report Error">
        <p>No bulk inspection report data was provided.</p>
      </Banner>
    )
  }

  // 1. Audit Scope & Metrics
  const auditScope = reportData.audit_scope || {}
  const totalAudited = auditScope.audited_count ?? reportData.products_audited ?? reportData.total_inspected ?? 0
  const scopeText = auditScope.scope_text || `Bulk Catalog Scan (${totalAudited} Products)`
  const issuesFound = reportData.issues_found ?? reportData.total_confirmed_issues ?? 0
  const avgReadinessScore = Math.round(reportData.avg_readiness_score ?? reportData.average_readiness_score ?? 0)

  // 2. Categories
  const categories = Array.isArray(reportData.categories) ? reportData.categories : []
  const categoryHeadings = ['Field Category', 'Status', 'Bulk Finding', 'Recommended Action']
  const categoryContentTypes = ['text', 'text', 'text', 'text']

  const categoryRows = categories.map((cat, idx) => {
    const catName = cat.category || 'Field'
    const status = cat.status || 'passed'
    const finding = cat.finding || 'Inspected.'
    const action = cat.recommended_action || (status === 'passed' ? 'No action needed.' : 'Review and optimize field.')

    return [
      <Text variant="bodySm" fontWeight="semibold" as="span" key={`cat_${idx}_name`}>
        {catName}
      </Text>,
      <span key={`cat_${idx}_badge`}>{renderStatusBadge(status)}</span>,
      <Text variant="bodySm" as="span" key={`cat_${idx}_finding`}>
        {finding}
      </Text>,
      <InlineStack gap="150" blockAlign="center" wrap={false} key={`cat_${idx}_action`}>
        {getRecommendationIcon(catName)}
        <Text variant="bodySm" as="span" tone={status === 'passed' ? 'subdued' : undefined}>
          {action}
        </Text>
      </InlineStack>,
    ]
  })

  // 3. Product-wise Breakdown
  const products = Array.isArray(reportData.products)
    ? reportData.products
    : Array.isArray(reportData.results)
    ? reportData.results.map((r) => ({
        id: r.product_id,
        numeric_id: r.numeric_id || String(r.product_id).split('/').pop(),
        title: r.product_title || r.title,
        score: Math.round(r.readiness_score || 0),
        missing_fields: (r.confirmed_issues || []).map((i) => i.display_name || i.field),
      }))
    : []

  const productHeadings = ['Product Name & ID', 'Missing Fields', 'Score', 'Action']
  const productContentTypes = ['text', 'text', 'numeric', 'text']

  const productRows = products.map((prod, idx) => {
    const rawId = prod.numeric_id || (prod.id ? String(prod.id).split('/').pop() : '')
    const title = prod.title || `Product #${rawId || idx + 1}`
    const score = Math.round(prod.score ?? prod.readiness_score ?? 0)
    const missing = Array.isArray(prod.missing_fields) ? prod.missing_fields : []

    const handleViewReport = () => {
      if (onViewReport && prod.id) {
        onViewReport(prod.id, title)
      } else if (onSendMessage) {
        const pid = rawId ? String(rawId).split('/').pop() : ''
        onSendMessage(
          `Inspect all issues for ${title}`,
          pid ? { scope: 'specific_product', product_ids: [pid] } : undefined
        )
      }
    }

    return [
      <BlockStack gap="050" key={`prod_${idx}_id`}>
        <Text variant="bodySm" fontWeight="semibold" as="span">
          {title}
        </Text>
        <Text variant="bodyXs" tone="subdued" as="span">
          #{rawId}
        </Text>
      </BlockStack>,
      <InlineStack gap="100" wrap key={`prod_${idx}_fields`}>
        {missing.length > 0 ? (
          missing.map((f, fIdx) => (
            <Badge key={`badge_${idx}_${fIdx}`} tone="warning">
              {f}
            </Badge>
          ))
        ) : (
          <Badge tone="success">None</Badge>
        )}
      </InlineStack>,
      <Text variant="bodySm" fontWeight="bold" as="span" key={`prod_${idx}_score`}>
        {score}%
      </Text>,
      <Button
        key={`prod_${idx}_btn`}
        size="slim"
        onClick={handleViewReport}
      >
        View Report
      </Button>,
    ]
  })

  // 4. Quick Actions
  const availableActions = Array.isArray(reportData.available_actions) ? reportData.available_actions : []

  return (
    <Card>
      <BlockStack gap="400">
        {/* Top Header: Shopify Agent, Verified AI, Completed (bulk inspect products) */}
        <InlineStack align="space-between" blockAlign="center" wrap>
          <InlineStack gap="200" blockAlign="center">
            <Text variant="headingSm" as="span">
              Shopify Agent
            </Text>
            <Badge tone="success">Verified AI</Badge>
          </InlineStack>
          <InlineStack gap="150" blockAlign="center">
            <Badge tone="success">Completed</Badge>
            <Text variant="bodySm" tone="subdued" as="span">
              (bulk inspect products)
            </Text>
          </InlineStack>
        </InlineStack>

        <Divider />

        {/* Summary Card Matching Image 4 */}
        <Box background="bg-surface-secondary" padding="400" borderRadius="200">
          <InlineStack align="space-between" blockAlign="center" wrap>
            <InlineStack gap="600" blockAlign="center" wrap>
              <BlockStack gap="050">
                <Text variant="bodyXs" tone="subdued">
                  Audit Scope:
                </Text>
                <Text variant="headingMd" as="h3">
                  {scopeText}
                </Text>
              </BlockStack>

              <BlockStack gap="050">
                <Text variant="bodyXs" tone="subdued">
                  Issues Found:
                </Text>
                <Text variant="headingMd" as="h3">
                  {issuesFound} Missing Fields
                </Text>
              </BlockStack>
            </InlineStack>

            <InlineStack gap="200" blockAlign="center">
              <Text variant="bodySm" fontWeight="semibold">
                Avg. Readiness Score:
              </Text>
              <ReadinessScoreGauge score={avgReadinessScore} />
            </InlineStack>
          </InlineStack>
        </Box>

        {/* Category Table */}
        <BlockStack gap="200">
          <DataTable
            columnContentTypes={categoryContentTypes}
            headings={categoryHeadings}
            rows={categoryRows}
          />
        </BlockStack>

        <Divider />

        {/* Product-wise Report Breakdown */}
        <BlockStack gap="300">
          <Text variant="headingSm" as="h4">
            Product-Wise Report Breakdown
          </Text>
          <DataTable
            columnContentTypes={productContentTypes}
            headings={productHeadings}
            rows={productRows}
          />
        </BlockStack>

        {/* Quick Actions Row */}
        {availableActions.length > 0 && (
          <>
            <Divider />
            <BlockStack gap="200">
              <Text variant="headingSm" as="h4">
                Quick Actions
              </Text>
              <InlineStack gap="200" wrap>
                {availableActions.map((act) => {
                  const actId = act.id || ''
                  let icon = <PlusIcon />
                  if (actId.includes('desc')) icon = <FileTextIcon />
                  else if (actId.includes('seo')) icon = <LinkIcon />
                  else if (actId.includes('tag')) icon = <TagIcon />
                  else if (actId.includes('alt') || actId.includes('image')) icon = <ImageIcon />

                  return (
                    <Button
                      key={actId}
                      icon={icon}
                      onClick={() => onSendMessage && onSendMessage(act.prompt)}
                    >
                      {act.label}
                    </Button>
                  )
                })}
              </InlineStack>
            </BlockStack>
          </>
        )}
      </BlockStack>
    </Card>
  )
}

export default BulkReportCard
