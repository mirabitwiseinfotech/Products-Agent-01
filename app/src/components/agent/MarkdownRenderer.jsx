import React from 'react'
import { Badge, Text, Box } from '@shopify/polaris'

// Helper to convert cell status text into appropriate Polaris Badge
function renderCellBadge(cellText) {
  const trimmed = String(cellText || '').trim()
  const lower = trimmed.toLowerCase()

  if (lower === 'ok' || lower === 'complete' || lower === 'pass' || lower === 'passed') {
    return <Badge tone="success">{trimmed}</Badge>
  }
  if (lower === 'missing' || lower === 'issue' || lower === 'error' || lower === 'failed') {
    return <Badge tone="critical">{trimmed}</Badge>
  }
  if (lower === 'weak' || lower === 'insufficient' || lower === 'warning' || lower === 'needs improvement') {
    return <Badge tone="warning">{trimmed}</Badge>
  }
  if (lower === 'incomplete' || lower === 'partial' || lower === 'attention') {
    return <Badge tone="attention">{trimmed}</Badge>
  }
  return renderFormattedInline(trimmed)
}

// Inline markdown formatting for **bold**, `code`, etc.
function renderFormattedInline(text) {
  if (!text) return null
  const str = String(text)
  const regex = /(\*\*.*?\*\*|`.*?`)/g
  const parts = []
  let lastIndex = 0
  let match

  while ((match = regex.exec(str)) !== null) {
    if (match.index > lastIndex) {
      parts.push(str.slice(lastIndex, match.index))
    }
    const token = match[1]
    if (token.startsWith('**') && token.endsWith('**')) {
      parts.push(<strong key={match.index}>{token.slice(2, -2)}</strong>)
    } else if (token.startsWith('`') && token.endsWith('`')) {
      parts.push(
        <code
          key={match.index}
          style={{
            backgroundColor: '#f1f2f3',
            padding: '2px 4px',
            borderRadius: '4px',
            fontSize: '12px',
          }}
        >
          {token.slice(1, -1)}
        </code>
      )
    }
    lastIndex = regex.lastIndex
  }

  if (lastIndex < str.length) {
    parts.push(str.slice(lastIndex))
  }
  return parts.length > 0 ? parts : str
}

export function MarkdownRenderer({ content = '' }) {
  if (!content) return null

  const lines = String(content).split('\n')
  const blocks = []
  let currentTable = null
  let currentParagraph = []

  const flushParagraph = () => {
    if (currentParagraph.length > 0) {
      blocks.push({ type: 'paragraph', lines: [...currentParagraph] })
      currentParagraph = []
    }
  }

  const flushTable = () => {
    if (currentTable) {
      blocks.push(currentTable)
      currentTable = null
    }
  }

  for (let i = 0; i < lines.length; i++) {
    const rawLine = lines[i]
    const trimmed = rawLine.trim()

    // Detect markdown table rows: | col1 | col2 |
    const isTableRow = trimmed.startsWith('|') && trimmed.endsWith('|')

    if (isTableRow) {
      flushParagraph()
      if (!currentTable) {
        currentTable = { type: 'table', headers: [], rows: [] }
      }

      const cells = trimmed
        .slice(1, -1)
        .split('|')
        .map((c) => c.trim())

      // Check if separator row like |---|---|
      const isSeparator = cells.every((c) => /^:?-+:?$/.test(c))
      if (isSeparator) {
        // Skip separator row
      } else if (currentTable.headers.length === 0) {
        currentTable.headers = cells
      } else {
        currentTable.rows.push(cells)
      }
    } else {
      flushTable()

      if (trimmed.startsWith('### ')) {
        flushParagraph()
        blocks.push({ type: 'heading', level: 3, text: trimmed.slice(4).trim() })
      } else if (trimmed.startsWith('## ')) {
        flushParagraph()
        blocks.push({ type: 'heading', level: 2, text: trimmed.slice(3).trim() })
      } else if (trimmed.startsWith('# ')) {
        flushParagraph()
        blocks.push({ type: 'heading', level: 1, text: trimmed.slice(2).trim() })
      } else if (trimmed.startsWith('- ') || trimmed.startsWith('* ')) {
        currentParagraph.push({ type: 'bullet', text: trimmed.slice(2).trim() })
      } else if (trimmed === '') {
        flushParagraph()
      } else {
        currentParagraph.push({ type: 'text', text: rawLine })
      }
    }
  }

  flushParagraph()
  flushTable()

  return (
    <div style={{ lineHeight: '1.6', color: '#202223', fontSize: '14px' }}>
      {blocks.map((block, idx) => {
        if (block.type === 'heading') {
          return (
            <div key={idx} style={{ marginTop: idx === 0 ? '0' : '16px', marginBottom: '8px' }}>
              <Text variant="headingSm" as="h4">
                {renderFormattedInline(block.text)}
              </Text>
            </div>
          )
        }

        if (block.type === 'table') {
          return (
            <div
              key={idx}
              style={{
                overflowX: 'auto',
                margin: '14px 0',
                borderRadius: '8px',
                border: '1px solid #e1e3e5',
                boxShadow: '0 1px 2px rgba(0,0,0,0.03)',
              }}
            >
              <table
                style={{
                  width: '100%',
                  borderCollapse: 'collapse',
                  fontSize: '13px',
                  textAlign: 'left',
                }}
              >
                {block.headers.length > 0 && (
                  <thead>
                    <tr style={{ backgroundColor: '#f6f6f7', borderBottom: '1px solid #d1d5db' }}>
                      {block.headers.map((h, hIdx) => (
                        <th
                          key={hIdx}
                          style={{
                            padding: '10px 14px',
                            fontWeight: '600',
                            color: '#303030',
                            whiteSpace: 'nowrap',
                          }}
                        >
                          {h}
                        </th>
                      ))}
                    </tr>
                  </thead>
                )}
                <tbody>
                  {block.rows.map((row, rIdx) => (
                    <tr
                      key={rIdx}
                      style={{
                        backgroundColor: rIdx % 2 === 0 ? '#ffffff' : '#fafbfb',
                        borderBottom: rIdx === block.rows.length - 1 ? 'none' : '1px solid #e5e7eb',
                      }}
                    >
                      {row.map((cell, cIdx) => (
                        <td
                          key={cIdx}
                          style={{
                            padding: '9px 14px',
                            color: '#202223',
                            verticalAlign: 'top',
                          }}
                        >
                          {renderCellBadge(cell)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        }

        if (block.type === 'paragraph') {
          return (
            <div key={idx} style={{ marginBottom: '10px' }}>
              {block.lines.map((l, lIdx) => {
                if (l.type === 'bullet') {
                  return (
                    <div
                      key={lIdx}
                      style={{
                        display: 'flex',
                        alignItems: 'flex-start',
                        gap: '6px',
                        paddingLeft: '8px',
                        marginTop: '3px',
                      }}
                    >
                      <span style={{ color: '#5c5f62' }}>•</span>
                      <span>{renderFormattedInline(l.text)}</span>
                    </div>
                  )
                }
                return (
                  <div key={lIdx} style={{ minHeight: '1.4em' }}>
                    {renderFormattedInline(l.text)}
                  </div>
                )
              })}
            </div>
          )
        }

        return null
      })}
    </div>
  )
}

export default MarkdownRenderer
