/**
 * AI Agent Chat & Task Confirmation Service.
 *
 * Connects to /api/v1/agent-chat endpoints for natural language interactions.
 */

import {
  sendAgentMessage,
  confirmAgentTask,
  getConversationMessages,
  getAgentHealth,
  testShopifyConnection,
} from './api'

export {
  sendAgentMessage,
  confirmAgentTask,
  getConversationMessages,
  getAgentHealth,
  testShopifyConnection,
}
