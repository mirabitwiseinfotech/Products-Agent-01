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
function ReadinessScoreGauge({ score = 0 }) {
  const radius = 22
  const stroke = 4
  const normalizedRadius = radius - stroke * 2
  const circumference = normalizedRadius * 2 * Math.PI
  const strokeDashoffset = circumference - (Math.min(100, Math.max(0, score)) / 100) * circumference

  // Color selection based on Polaris tones
  let strokeColor = '#2C6ECB' // Info blue default
  if (score >= 80) strokeColor = '#108043' // Success green
  else if (score >= 50) strokeColor = '#B98900' // Warning yellow/gold
  else strokeColor = '#D72C0D' // Critical red

  return (
    <div style={{ position: 'relative', width: 52, height: 52, display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}>
      <svg height={radius * 2} width={radius * 2} style={{ transform: 'rotate(-90deg)' }}>
        <circle
          stroke="#E4E5E7"
          fill="transparent"
          strokeWidth={stroke}
          r={normalizedRadius}
          cx={radius}
          cy={radius}
        />
        <circle
          stroke={strokeColor}
          fill="transparent"
          strokeWidth={stroke}
          strokeDasharray={`${circumference} ${circumference}`}
          style={{ strokeDashoffset, strokeLinecap: 'round', transition: 'stroke-dashoffset 0.5s ease-in-out' }}
          r={normalizedRadius}
          cx={radius}
          cy={radius}
        />
      </svg>
      <div style={{ position: 'absolute', fontSize: '13px', fontWeight: 'bold', color: '#202223' }}>
        {score}%
      </div>
    </div>
  )
}

// Lightweight Inline SVG Icons (no external icon dependencies)
function FileTextIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#5C5F62" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
      <polyline points="14 2 14 8 20 8" />
      <line x1="16" y1="13" x2="8" y2="13" />
      <line x1="16" y1="17" x2="8" y2="17" />
      <polyline points="10 9 9 9 8 9" />
    </svg>
  )
}

function ImageIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#5C5F62" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="3" y="3" width="18" height="18" rx="2" ry="2" />
      <circle cx="8.5" cy="8.5" r="1.5" />
      <polyline points="21 15 16 10 5 21" />
    </svg>
  )
}

function LinkIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#5C5F62" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" />
      <path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" />
    </svg>
  )
}

function HelpIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#5C5F62" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="10" />
      <path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3" />
      <line x1="12" y1="17" x2="12.01" y2="17" />
    </svg>
  )
}

function PlusIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="12" y1="5" x2="12" y2="19" />
      <line x1="5" y1="12" x2="19" y2="12" />
    </svg>
  )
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
            onSendMessage(`Inspect all issues for ${title}`)
          }
        }}
      >
        View Report
      </Button>,
    ]
  })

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
              onClick={() => onSendMessage && onSendMessage('Fix all bulk issues')}
            >
              Fix All Bulk Issues
            </Button>
            <Button
              onClick={() => onSendMessage && onSendMessage('Improve descriptions for all incomplete products')}
            >
              Generate Descriptions
            </Button>
            <Button
              onClick={() => onSendMessage && onSendMessage('Improve SEO and titles for all incomplete products')}
            >
              Fix SEO & Titles
            </Button>
            <Button
              onClick={() => onSendMessage && onSendMessage('Improve tags for all incomplete products')}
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
  const readinessScore = audit.readiness_score !== undefined ? Math.round(audit.readiness_score) : (data.readiness_score !== undefined ? Math.round(data.readiness_score) : 0)
  const isComplete = audit.is_complete ?? data.is_complete ?? false
  const recommendations = data.recommendations || []

  const orderedFields = [
    { key: 'title', label: 'Product Title' },
    { key: 'description', label: 'Product Description' },
    { key: 'seo_title', label: 'SEO Title' },
    { key: 'seo_description', label: 'SEO Meta Description' },
    { key: 'tags', label: 'Product Tags' },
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
              onClick={() => onSendMessage && onSendMessage(`Fix all issues for ${productTitle}`)}
            >
              Fix All Issues
            </Button>
            <Button
              icon={<FileTextIcon />}
              onClick={() => onSendMessage && onSendMessage(`Improve description for ${productTitle}`)}
            >
              Improve Description
            </Button>
            <Button
              icon={<ImageIcon />}
              onClick={() => onSendMessage && onSendMessage(`Improve image for ${productTitle}`)}
            >
              Add Alt Text
            </Button>
            <Button
              icon={<LinkIcon />}
              onClick={() => onSendMessage && onSendMessage(`Improve SEO for ${productTitle}`)}
            >
              Improve SEO
            </Button>
            <Button
              icon={<FileTextIcon />}
              onClick={() => onSendMessage && onSendMessage(`Improve title for ${productTitle}`)}
            >
              Improve Title
            </Button>
            <Button
              icon={<FileTextIcon />}
              onClick={() => onSendMessage && onSendMessage(`Improve tags for ${productTitle}`)}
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
