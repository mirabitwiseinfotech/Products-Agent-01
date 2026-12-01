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
function ReadinessScoreGauge({ score = 0 }) {
  const radius = 22
  const stroke = 4
  const normalizedRadius = radius - stroke * 2
  const circumference = normalizedRadius * 2 * Math.PI
  const strokeDashoffset = circumference - (Math.min(100, Math.max(0, score)) / 100) * circumference

  let strokeColor = '#2C6ECB'
  if (score >= 80) strokeColor = '#108043'
  else if (score >= 50) strokeColor = '#B98900'
  else strokeColor = '#D72C0D'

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

// Inline SVG icons matching ProductReportCard style
function PlusIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#5C5F62" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="12" y1="5" x2="12" y2="19" />
      <line x1="5" y1="12" x2="19" y2="12" />
    </svg>
  )
}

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

function TagIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#5C5F62" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M20.59 13.41l-7.17 7.17a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82z" />
      <line x1="7" y1="7" x2="7.01" y2="7" />
    </svg>
  )
}

function CheckCircleIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#108043" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="10" />
      <polyline points="16 12 12 8 8 12" />
      <line x1="12" y1="16" x2="12" y2="8" />
    </svg>
  )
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
        onSendMessage(`Inspect all issues for ${title}`)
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
