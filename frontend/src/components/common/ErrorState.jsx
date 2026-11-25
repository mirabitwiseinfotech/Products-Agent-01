import { Banner } from '@shopify/polaris'

export function ErrorState({ title = 'Error', message, onRetry }) {
  return (
    <Banner
      title={title}
      tone="critical"
      action={onRetry ? { content: 'Retry', onAction: onRetry } : undefined}
    >
      <p>{message || 'An unexpected error occurred. Please check backend logs and try again.'}</p>
    </Banner>
  )
}

export default ErrorState
