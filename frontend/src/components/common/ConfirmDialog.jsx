import { Modal, Text, BlockStack } from '@shopify/polaris'

export function ConfirmDialog({
  open,
  title = 'Confirm Action',
  message = 'Are you sure you want to proceed?',
  destructive = true,
  confirmLabel = 'Delete',
  cancelLabel = 'Cancel',
  onConfirm,
  onClose,
  loading = false,
}) {
  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      primaryAction={{
        content: confirmLabel,
        destructive,
        onAction: onConfirm,
        loading,
      }}
      secondaryActions={[
        {
          content: cancelLabel,
          onAction: onClose,
          disabled: loading,
        },
      ]}
    >
      <Modal.Section>
        <BlockStack gap="200">
          <Text as="p" variant="bodyMd">
            {message}
          </Text>
        </BlockStack>
      </Modal.Section>
    </Modal>
  )
}

export default ConfirmDialog
