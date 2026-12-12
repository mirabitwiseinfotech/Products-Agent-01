import { ProgressBar as ScoreProgressBar, Badge as ScoreBadge, BlockStack as ScoreStack, Box as ScoreBox } from '@shopify/polaris'
import { FileText as LucideFileText, Image as LucideImage, Link as LucideLink, CircleHelp as LucideCircleHelp, Plus as LucidePlus } from 'lucide-react'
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

// Circular progress indicator component matching the reference design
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

// Lightweight Inline SVG Icons (no external icon dependencies)
function FileTextIcon() {
  return <LucideFileText size={15} aria-hidden="true" />
}

function ImageIcon() {
  return <LucideImage size={15} aria-hidden="true" />
}

function LinkIcon() {
  return <LucideLink size={15} aria-hidden="true" />
}

function HelpIcon() {
  return <LucideCircleHelp size={15} aria-hidden="true" />
}

function PlusIcon() {
  return <LucidePlus size={14} aria-hidden="true" />
}

function getRecommendationIcon(key) {
  const k = String(key || '').toLowerCase()
  if (k.includes('desc') || k.includes('title')) {
    return <FileTextIcon />
  }
  if (k.includes('image') || k.includes('alt')) {
    return <ImageIcon />
  }
  if (k.includes('seo')) {
    return <LinkIcon />
  }
  return <HelpIcon />
}

export function ProductReportCard({ reportData = {}, onProductReport, onSendMessage }) {
  const reportType = reportData.report_type || (reportData.results ? 'bulk_report' : 'individual_report')
  const isBulk = reportType === 'bulk_report'

  if (isBulk) {
    return <BulkReportView data={reportData} onProductReport={onProductReport} onSendMessage={onSendMessage} />
  }
  return <IndividualReportView data={reportData} onSendMessage={onSendMessage} />
}

function BulkReportView({ data, onProductReport, onSendMessage }) {
  const products = data.results || data.audited_products || []
  const totalInspected = data.total_inspected ?? data.products_audited ?? products.length
  const incompleteCount = data.total_incomplete ?? data.products_with_issues ?? products.filter((p) => !p.is_complete).length
  const totalConfirmedIssues = data.total_confirmed_issues ?? products.reduce((acc, p) => acc + (p.confirmed_issues?.length || 0), 0)
  
  // Calculate average readiness score
  const scores = products.map((p) => p.readiness_score).filter((s) => s !== undefined && s !== null)
  const averageReadinessScore = data.average_readiness_score ?? (scores.length ? Math.round(scores.reduce((a, b) => a + b, 0) / scores.length) : 0)
  
  const isAllClear = incompleteCount === 0 && totalConfirmedIssues === 0

  // 1. Bulk Issue Summary Table
  const summaryHeadings = ['Field Category', 'Status', 'Bulk Finding', 'Recommended Action']
  const summaryContentTypes = ['text', 'text', 'text', 'text']

  const categories = [
    { key: 'title', label: 'Product Title', singular: 'product title', plural: 'product titles', recAction: 'Generate optimized, descriptive product titles.' },
    { key: 'description', label: 'Product Description', singular: 'description', plural: 'descriptions', recAction: 'Generate detailed, high-converting product descriptions.' },
    { key: 'seo_title', label: 'SEO Title', singular: 'SEO title', plural: 'SEO titles', recAction: 'Generate SEO titles (30-60 characters recommended).' },
    { key: 'seo_description', label: 'SEO Meta Description', singular: 'SEO meta description', plural: 'SEO meta descriptions', recAction: 'Generate search-optimized meta descriptions (100-160 characters).' },
    { key: 'tags', label: 'Product Tags', singular: 'tag', plural: 'tags', recAction: 'Auto-tag products with relevant discovery keywords.' },
    { key: 'images', label: 'Product Images', singular: 'image', plural: 'images', recAction: 'Upload product photography or generate image prompts.' },
    { key: 'image_alt_text', label: 'Image Alt Text', singular: 'image alt text', plural: 'image alt texts', recAction: 'Add descriptive alt text to all product images.' },
  ]

  const summaryRows = categories.map((cat) => {
    let missingCount = 0
    let weakCount = 0

    products.forEach((p) => {
      const f = (p.fields && p.fields[cat.key]) || {}
      const st = String(f.status || '').toLowerCase()
      if (st === 'missing' || f.is_issue && st !== 'weak') {
        missingCount++
      } else if (st === 'weak') {
        weakCount++
      } else if (p.table_columns) {
        const colVal = String(p.table_columns[cat.key] || p.table_columns[cat.key.replace('seo_', '')] || '').toLowerCase()
        if (colVal === 'missing' || colVal === 'error') missingCount++
        else if (colVal === 'weak' || colVal === 'short') weakCount++
      }
    })

    let status = 'Passed'
    let finding = `All ${totalInspected} products have complete ${cat.plural}.`
    let action = 'No action required.'

    if (missingCount > 0) {
      status = 'Critical'
      if (weakCount > 0) {
        finding = `${missingCount} of ${totalInspected} products lack ${cat.plural}, and ${weakCount} have weak ${cat.plural}.`
      } else {
        finding = `${missingCount} of ${totalInspected} products lack ${cat.plural}.`
      }
      action = cat.recAction
    } else if (weakCount > 0) {
      status = 'Warning'
      finding = `${weakCount} of ${totalInspected} products have weak or incomplete ${cat.plural}.`
      action = cat.recAction
    }

    return [
      <Text variant="bodySm" fontWeight="semibold" as="span" key={cat.key}>
        {cat.label}
      </Text>,
      renderStatusBadge(status),
      <Text variant="bodySm" as="span" key={`${cat.key}_finding`}>
        {finding}
      </Text>,
      <Text variant="bodySm" as="span" tone={status === 'Passed' ? 'subdued' : undefined} key={`${cat.key}_act`}>
        {action}
      </Text>,
    ]
  })

  // 2. Product-Wise Breakdown Table
  const breakdownHeadings = ['Product', 'Shopify ID', 'Missing Fields', 'Readiness Score', 'Action']
  const breakdownContentTypes = ['text', 'text', 'text', 'numeric', 'text']

  const breakdownRows = products.map((prod) => {
    const rawId = prod.numeric_id || (prod.product_id ? String(prod.product_id).split('/').pop() : '—')
    const title = prod.product_title || prod.title || 'Product'
    const score = prod.readiness_score !== undefined ? Math.round(prod.readiness_score) : 0
    const issues = prod.confirmed_issues || prod.missing_fields || []

    return [
      <Text variant="bodySm" fontWeight="semibold" as="span" key={rawId}>
        {title}
      </Text>,
      <Text variant="bodySm" tone="subdued" as="span" key={`${rawId}_id`}>
        {`#${rawId}`}
      </Text>,
      <InlineStack gap="100" wrap key={`${rawId}_badges`}>
        {issues.length > 0 ? (
          issues.slice(0, 3).map((iss, idx) => (
            <Badge key={idx} tone="critical">
              {typeof iss === 'string' ? iss : iss.field || 'Issue'}
            </Badge>
          ))
        ) : (
          <Badge tone="success">Ready</Badge>
        )}
        {issues.length > 3 && (
          <Badge tone="attention">{`+${issues.length - 3} more`}</Badge>
        )}
      </InlineStack>,
      <Badge tone={score >= 80 ? 'success' : score >= 50 ? 'attention' : 'critical'} key={`${rawId}_score`}>
        {`${score}%`}
      </Badge>,
      <Button
        key={`${rawId}_btn`}
        size="slim"
        onClick={() => {
          if (onProductReport) {
            onProductReport(prod.product_id || prod.id)
          } else if (onSendMessage) {
            const pid = rawId ? String(rawId).split('/').pop() : ''
            onSendMessage(
              `Inspect all issues for ${title}`,
              pid ? { scope: 'specific_product', product_ids: [pid] } : undefined
            )
          }
        }}
      >
        View Report
      </Button>,
    ]
  })

  const flaggedProductIds = Array.from(
    new Set(
      products
        .filter((p) => !p.is_complete || (p.confirmed_issues?.length || 0) > 0 || (p.missing_fields?.length || 0) > 0)
        .map((p) => {
          const raw = p.numeric_id || p.numeric_product_id || p.product_id || p.id || ''
          const clean = String(raw).split('/').pop().trim()
          return clean && clean !== '—' ? clean : ''
        })
        .filter(Boolean)
    )
  )

  const bulkOptions = (extra = {}) => {
    const base =
      flaggedProductIds.length === 1
        ? { scope: 'specific_product', product_ids: flaggedProductIds }
        : flaggedProductIds.length > 1
          ? { scope: 'selected_products', product_ids: flaggedProductIds }
          : {}
    const merged = { ...base, ...extra }
    return Object.keys(merged).length > 0 ? merged : undefined
  }

  return (
    <Card>
      <BlockStack gap="400">
        {/* A. Bulk Report Header */}
        <InlineStack align="space-between" blockAlign="center" wrap>
          <InlineStack gap="200" blockAlign="center">
            <Text variant="headingSm" as="span">
              Shopify Agent
            </Text>
            <Badge tone="success">Verified AI</Badge>
          </InlineStack>
          <Badge tone="success">Completed</Badge>
        </InlineStack>

        <InlineStack gap="200" wrap>
          <Badge tone="info">{`Bulk Catalog Scan: ${totalInspected} Products`}</Badge>
          <Badge tone={totalConfirmedIssues > 0 ? 'critical' : 'success'}>
            {`Total Confirmed Issues: ${totalConfirmedIssues}`}
          </Badge>
          <Badge tone={averageReadinessScore >= 80 ? 'success' : averageReadinessScore >= 50 ? 'attention' : 'critical'}>
            {`Average Readiness Score: ${averageReadinessScore}%`}
          </Badge>
        </InlineStack>

        <Divider />

        {isAllClear ? (
          <Banner tone="success" title="All Inspected Products Ready">
            All inspected products meet commerce readiness standards. No missing or weak fields detected.
          </Banner>
        ) : (
          <>
            {/* B. Bulk Issue Summary Table */}
            <BlockStack gap="300">
              <Text variant="headingSm" as="h4">
                Bulk Issue Summary
              </Text>
              <DataTable
                columnContentTypes={summaryContentTypes}
                headings={summaryHeadings}
                rows={summaryRows}
              />
            </BlockStack>

            <Divider />

            {/* C. Product-Wise Report Breakdown */}
            <BlockStack gap="300">
              <Text variant="headingSm" as="h4">
                Product-Wise Breakdown
              </Text>
              <DataTable
                columnContentTypes={breakdownContentTypes}
                headings={breakdownHeadings}
                rows={breakdownRows}
              />
            </BlockStack>
          </>
        )}

        {/* D. Bulk Quick Actions */}
        <Divider />
        <BlockStack gap="200">
          <Text variant="headingSm" as="h4">
            Quick Actions
          </Text>
          <InlineStack gap="200" wrap>
            <Button
              variant="primary"
              onClick={() => onSendMessage && onSendMessage('Fix all bulk issues', bulkOptions())}
            >
              Fix All Bulk Issues
            </Button>
            <Button
              onClick={() => onSendMessage && onSendMessage('Improve descriptions for all incomplete products', bulkOptions({ target_fields: ['descriptionHtml'] }))}
            >
              Generate Descriptions
            </Button>
            <Button
              onClick={() => onSendMessage && onSendMessage('Improve SEO and titles for all incomplete products', bulkOptions({ target_fields: ['seo', 'title'] }))}
            >
              Fix SEO & Titles
            </Button>
            <Button
              onClick={() => onSendMessage && onSendMessage('Improve tags for all incomplete products', bulkOptions({ target_fields: ['tags'] }))}
            >
              Auto-Tag Products
            </Button>
          </InlineStack>
        </BlockStack>
      </BlockStack>
    </Card>
  )
}

function IndividualReportView({ data, onSendMessage }) {
  const audit = data.audit || data || {}
  const fields = audit.fields || {}
  const productTitle = audit.product_title || data.product_title || 'Product'
  const rawId = audit.numeric_id || data.numeric_id || (audit.product_id ? String(audit.product_id).split('/').pop() : '—')
  const altProductId = rawId && rawId !== '—' ? rawId : null
  const readinessScore = audit.readiness_score !== undefined ? Math.round(audit.readiness_score) : (data.readiness_score !== undefined ? Math.round(data.readiness_score) : 0)
  const isComplete = audit.is_complete ?? data.is_complete ?? false
  const recommendations = data.recommendations || []

  const orderedFields = [
    { key: 'title', label: 'Product Title' },
    { key: 'description', label: 'Product Description' },
    { key: 'seo_title', label: 'SEO Title' },
    { key: 'seo_description', label: 'SEO Meta Description' },
    { key: 'tags', label: 'Product Tags' },
    { key: 'category', label: 'Product Category' },
    { key: 'images', label: 'Product Images' },
    { key: 'image_alt_text', label: 'Image Alt Text' },
  ]

  // Map Gemini recommendations by field
  const recMap = {}
  recommendations.forEach((r) => {
    const f = String(r.field || '').toLowerCase()
    recMap[f] = r.recommended_improvement || r.current_problem
  })

  const tableHeadings = ['Category', 'Status', 'Finding', 'Recommended Action']
  const columnContentTypes = ['text', 'text', 'text', 'text']

  const tableRows = orderedFields.map(({ key, label }) => {
    const fData = fields[key] || {}
    const status = fData.status || (isComplete ? 'Complete' : 'OK')
    const findings = fData.issue_description || (status === 'Complete' ? 'Complete' : 'Needs attention')

    // Find recommended action
    let action = fData.action || null
    if (!action && recMap[key.toLowerCase()]) {
      action = recMap[key.toLowerCase()]
    }
    if (!action) {
      const match = recommendations.find((r) => {
        const rf = String(r.field || '').toLowerCase()
        return rf.includes(key.toLowerCase()) || key.toLowerCase().includes(rf)
      })
      if (match) action = match.recommended_improvement || match.current_problem
    }
    if (!action && (status === 'Complete' || status === 'OK')) {
      action = 'No action needed.'
    }

    return [
      <Text variant="bodySm" fontWeight="semibold" as="span" key={key}>
        {label}
      </Text>,
      renderStatusBadge(status),
      <Text variant="bodySm" as="span" key={`${key}_finding`}>
        {findings}
      </Text>,
      <InlineStack gap="150" blockAlign="center" wrap={false} key={`${key}_action`}>
        {getRecommendationIcon(key)}
        <Text variant="bodySm" as="span" tone={status === 'Complete' ? 'subdued' : undefined}>
          {action || 'Review and optimize field.'}
        </Text>
      </InlineStack>,
    ]
  })

  // Fix All Issues: the normal combined request, then the existing category / alt-text requests when needed
  const isIssueField = (f) =>
    !!f && (f.is_issue === true || /critical|missing|issue|weak/i.test(String(f.status || '')))
  const knownCategory = String(audit.category || data.category || '').trim()
  const sendCategory =
    fields.category !== undefined
      ? isIssueField(fields.category)
      : !(knownCategory && !/uncategor/i.test(knownCategory))
  const sendAltText = isIssueField(fields.image_alt_text) && !isIssueField(fields.images)
  // The combined Fix All proposal already carries category and alt text; the separate
  // requests are only needed when no other field needs fixing (no main proposal exists then).
  const hasOtherIssues = orderedFields
    .filter(({ key }) => key !== 'category' && key !== 'image_alt_text')
    .some(({ key }) => isIssueField(fields[key]))

  const idOpts = (extra = {}) =>
    altProductId
      ? { scope: 'specific_product', product_ids: [String(altProductId)], ...extra }
      : Object.keys(extra).length > 0
        ? extra
        : undefined

  const handleFixAllIssues = async () => {
    if (!onSendMessage) return
    const pid = /^\d+$/.test(String(rawId)) ? String(rawId) : ''
    const opts = pid ? { scope: 'specific_product', product_ids: [pid] } : undefined
    const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
    await Promise.resolve(onSendMessage(`Fix all issues for ${productTitle}`, opts))
    if (!opts) return
    if (sendCategory && !hasOtherIssues) {
      await pause(600)
      await Promise.resolve(onSendMessage(`Fix missing category for ${productTitle}`, { ...opts, target_fields: ['category'] }))
    }
    if (sendAltText && !hasOtherIssues) {
      await pause(600)
      await Promise.resolve(onSendMessage(`Improve missing alt text for ${productTitle}`, { ...opts, target_fields: ['alt_text'] }))
    }
  }

  return (
    <Card>
      <BlockStack gap="400">
        {/* Top Header: Shopify Agent, Verified AI, Completed */}
        <InlineStack align="space-between" blockAlign="center" wrap>
          <InlineStack gap="200" blockAlign="center">
            <Text variant="headingSm" as="span">
              Shopify Agent
            </Text>
            <Badge tone="success">Verified AI</Badge>
          </InlineStack>
          <Badge tone="success">Completed</Badge>
        </InlineStack>

        <Divider />

        {/* Product Details Header Matching Image 3 layout */}
        <Box background="bg-surface-secondary" padding="300" borderRadius="200">
          <InlineStack align="space-between" blockAlign="center" wrap>
            <InlineStack gap="600" blockAlign="center" wrap>
              <BlockStack gap="050">
                <Text variant="bodyXs" tone="subdued">
                  Product Name:
                </Text>
                <Text variant="headingMd" as="h3">
                  {productTitle}
                </Text>
              </BlockStack>

              <BlockStack gap="050">
                <Text variant="bodyXs" tone="subdued">
                  Shopify ID:
                </Text>
                <Text variant="bodyMd" fontWeight="semibold" as="p">
                  {rawId}
                </Text>
              </BlockStack>
            </InlineStack>

            <InlineStack gap="200" blockAlign="center">
              <Text variant="bodySm" fontWeight="semibold">
                Readiness Score:
              </Text>
              <ReadinessScoreGauge score={readinessScore} />
            </InlineStack>
          </InlineStack>
        </Box>

        {/* Issue Table */}
        <BlockStack gap="300">
          <DataTable
            columnContentTypes={columnContentTypes}
            headings={tableHeadings}
            rows={tableRows}
          />
        </BlockStack>

        {/* Quick Actions Matching Image 3 */}
        <Divider />
        <BlockStack gap="200">
          <Text variant="headingSm" as="h4">
            Quick Actions
          </Text>
          <InlineStack gap="200" wrap>
            <Button
              icon={<PlusIcon />}
              onClick={handleFixAllIssues}
            >
              Fix All Issues
            </Button>
            <Button
              icon={<FileTextIcon />}
              onClick={() => onSendMessage && onSendMessage(`Improve description for ${productTitle}`, idOpts({ target_fields: ['descriptionHtml'] }))}
            >
              Improve Description
            </Button>
            <Button
              icon={<ImageIcon />}
              onClick={() => onSendMessage && onSendMessage(`Generate actual product image for ${productTitle}`, idOpts({ target_fields: ['media'] }))}
            >
              Generate Image
            </Button>
            <Button
              icon={<ImageIcon />}
              onClick={() => onSendMessage && onSendMessage(`Improve missing alt text for ${productTitle}`, idOpts({ target_fields: ['alt_text'] }))}
            >
              Add Alt Text
            </Button>
            <Button
              icon={<FileTextIcon />}
              onClick={() => onSendMessage && onSendMessage(`Fix missing category for ${productTitle}`, idOpts({ target_fields: ['category'] }))}
            >
              Improve Category
            </Button>
            <Button
              icon={<LinkIcon />}
              onClick={() => onSendMessage && onSendMessage(`Improve SEO for ${productTitle}`, idOpts({ seo_mode: 'standard', target_fields: ['seo'] }))}
            >
              Improve SEO
            </Button>
            <Button
              icon={<LinkIcon />}
              onClick={() => onSendMessage && onSendMessage(`Improve all issues for ${productTitle} using researched keywords`, idOpts({ seo_mode: 'standard' }))}
            >
              Improve SEO Using Keywords
            </Button>
            <Button
              icon={<LinkIcon />}
              onClick={() => onSendMessage && onSendMessage(`Improve all issues for ${productTitle} using trending keywords`, idOpts({ seo_mode: 'trending' }))}
            >
              Improve SEO Using Trending Keywords
            </Button>
            <Button
              icon={<FileTextIcon />}
              onClick={() => onSendMessage && onSendMessage(`Improve title for ${productTitle}`, idOpts({ target_fields: ['title'] }))}
            >
              Improve Title
            </Button>
            <Button
              icon={<FileTextIcon />}
              onClick={() => onSendMessage && onSendMessage(`Improve tags for ${productTitle}`, idOpts({ target_fields: ['tags'] }))}
            >
              Improve Tags
            </Button>
          </InlineStack>
        </BlockStack>
      </BlockStack>
    </Card>
  )
}

export default ProductReportCard
