import { Badge, InlineStack, Text } from '@shopify/polaris'

const STATUS_MAP = {
  completed: { tone: 'success', label: 'Completed' },
  conversation: { tone: 'info', label: 'Conversation' },
  auditing: { tone: 'attention', label: 'Scanning Catalog' },
  awaiting_approval: { tone: 'warning', label: 'Awaiting Merchant Approval' },
  awaiting_research_permission: { tone: 'warning', label: 'Research Approval Needed' },
  awaiting_confirmation: { tone: 'warning', label: 'Awaiting Confirmation' },
  awaiting_proposal_approval: { tone: 'warning', label: 'Proposal Ready — Review Required' },
  awaiting_next_product: { tone: 'info', label: 'Processing Next Product' },
  awaiting_information: { tone: 'info', label: 'More Information Needed' },
  research_in_progress: { tone: 'info', label: 'Researching…' },
  research_failed: { tone: 'critical', label: 'Research Failed' },
  approved: { tone: 'success', label: 'Approved & Applied' },
  declined: { tone: 'subdued', label: 'Declined' },
  failed: { tone: 'critical', label: 'Failed' },
  unsupported: { tone: 'attention', label: 'Unsupported Field' },
  superseded: { tone: 'subdued', label: 'Superseded' },
}

export function TaskStatus({ status, taskType }) {
  if (!status) return null

  const config = STATUS_MAP[status] || { tone: 'subdued', label: status }

  return (
    <InlineStack gap="200" blockAlign="center">
      <Badge tone={config.tone}>{config.label}</Badge>
      {taskType && (
        <Text variant="bodySm" tone="subdued">
          ({taskType.replaceAll('_', ' ')})
        </Text>
      )}
    </InlineStack>
  )
}

export default TaskStatus
