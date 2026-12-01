/**
 * Catalog Readiness & Product Audit Service.
 *
 * Connects to /api/v1/agent endpoints for catalog audits and product readiness.
 */

import api, { runCatalogAudit, getProductSuggestions } from './api'

export { runCatalogAudit, getProductSuggestions }

export const getProductReadiness = async (productId) => {
  const response = await api.get(
    `/agent/products/${encodeURIComponent(productId)}/readiness`
  )
  return response.data
}
