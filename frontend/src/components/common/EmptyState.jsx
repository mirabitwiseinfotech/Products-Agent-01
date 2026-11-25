import { EmptyState as PolarisEmptyState } from '@shopify/polaris'

export function EmptyState({
  heading = 'No records found',
  message = 'There are currently no items to display.',
  actionContent,
  onAction,
}) {
  return (
    <PolarisEmptyState
      heading={heading}
      action={
        actionContent && onAction
          ? { content: actionContent, onAction }
          : undefined
      }
      image="https://cdn.shopify.com/s/files/1/0262/4071/2766/files/emptystate-files.png"
    >
      <p>{message}</p>
    </PolarisEmptyState>
  )
}

export default EmptyState
