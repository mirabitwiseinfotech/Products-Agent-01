import test from 'node:test'
import assert from 'node:assert/strict'

// State management helper simulating the independent multi-conversation store in App.jsx
class MultiConversationManager {
  constructor() {
    this.conversations = {}
    this.activeConversationId = null
    this.recentChats = []
  }

  createNewChat() {
    const newId = `conv_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`
    this.conversations[newId] = {
      id: newId,
      title: 'New Chat',
      messages: [],
      loading: false,
      confirming: false,
      error: null,
      taskId: null,
      taskStatus: null,
      timestamp: new Date().toISOString(),
    }
    this.activeConversationId = newId
    return newId
  }

  selectConversation(convId) {
    if (!this.conversations[convId]) {
      this.conversations[convId] = {
        id: convId,
        title: `Conversation ${convId.slice(0, 8)}`,
        messages: [],
        loading: false,
        confirming: false,
        error: null,
        taskId: null,
        taskStatus: null,
        timestamp: new Date().toISOString(),
      }
    }
    this.activeConversationId = convId
  }

  upsertRecentChat(convId, previewTitle, extra = {}) {
    const existing = this.recentChats.find((c) => c.id === convId)
    const cleanTitle = (previewTitle && previewTitle !== 'New Chat')
      ? previewTitle
      : (existing?.title && existing.title !== 'New Chat' ? existing.title : `Conversation ${convId.slice(0, 8)}`)
    const filtered = this.recentChats.filter((c) => c.id !== convId)
    this.recentChats = [
      {
        id: convId,
        title: cleanTitle,
        timestamp: new Date().toISOString(),
        ...existing,
        ...extra,
        title: cleanTitle,
      },
      ...filtered,
    ]
  }

  sendMessage(convId, text) {
    const conv = this.conversations[convId]
    if (!conv) return
    const isFirst = !conv.messages.length || conv.title === 'New Chat'
    const title = isFirst ? text.slice(0, 36) : conv.title
    conv.title = title
    conv.messages.push({
      role: 'merchant',
      content: text,
      timestamp: new Date().toISOString(),
    })
    conv.loading = true
    this.upsertRecentChat(convId, title, { isLoading: true })
  }

  receiveResponse(targetConvId, response) {
    const realConvId = response.conversation_id || targetConvId
    let conv = this.conversations[targetConvId]
    if (realConvId !== targetConvId && conv) {
      delete this.conversations[targetConvId]
      this.conversations[realConvId] = conv
      conv.id = realConvId
      if (this.activeConversationId === targetConvId) {
        this.activeConversationId = realConvId
      }
    } else {
      conv = this.conversations[realConvId]
    }

    if (!conv) return

    conv.messages.push({
      role: 'agent',
      content: response.message || 'Task completed.',
      status: response.status,
      taskId: response.task_id,
      result: response.result || {},
      timestamp: new Date().toISOString(),
    })
    conv.loading = false
    conv.taskId = response.task_id || conv.taskId
    conv.taskStatus = response.status || 'completed'

    this.upsertRecentChat(realConvId, conv.title, {
      isLoading: false,
      taskStatus: response.status,
    })
  }
}

test('Test 1: Unified Recents: conversations appear at top and duplicate IDs are prevented', () => {
  const manager = new MultiConversationManager()
  manager.upsertRecentChat('conv_1', 'Improve descriptions and SEO')
  manager.upsertRecentChat('conv_2', 'Find products with missing images')

  assert.equal(manager.recentChats.length, 2)
  assert.equal(manager.recentChats[0].id, 'conv_2')
  assert.equal(manager.recentChats[1].id, 'conv_1')

  // Re-updating conv_1 should bring it to the top without creating duplicate
  manager.upsertRecentChat('conv_1', 'Improve descriptions and SEO - updated')
  assert.equal(manager.recentChats.length, 2)
  assert.equal(manager.recentChats[0].id, 'conv_1')
  assert.equal(manager.recentChats[0].title, 'Improve descriptions and SEO - updated')
})

test('Test 2: New Chat: creates a genuinely new conversation with independent ID and empty history', () => {
  const manager = new MultiConversationManager()
  const chat1 = manager.createNewChat()
  manager.sendMessage(chat1, 'Improve SEO for Rose Plant')

  assert.equal(manager.conversations[chat1].messages.length, 1)

  // Create New Chat
  const chat2 = manager.createNewChat()
  assert.notEqual(chat1, chat2)
  assert.equal(manager.activeConversationId, chat2)
  assert.equal(manager.conversations[chat2].messages.length, 0)
  assert.equal(manager.conversations[chat1].messages.length, 1)

  // Previous conversation is still in memory and in Recents
  assert.equal(manager.conversations[chat1].messages[0].content, 'Improve SEO for Rose Plant')
})

test('Test 3: Two Concurrent Conversations: requests run independently and resolve to their own chats', () => {
  const manager = new MultiConversationManager()
  const chatA = manager.createNewChat()
  manager.sendMessage(chatA, 'Chat A: Improve product descriptions.')

  // Chat A is loading
  assert.equal(manager.conversations[chatA].loading, true)

  // Switch to New Chat B while Chat A is loading
  const chatB = manager.createNewChat()
  assert.equal(manager.conversations[chatB].loading, false)
  manager.sendMessage(chatB, 'Chat B: Find products with missing images.')
  assert.equal(manager.conversations[chatB].loading, true)

  // Both are loading independently
  assert.equal(manager.conversations[chatA].loading, true)
  assert.equal(manager.conversations[chatB].loading, true)

  // Chat A finishes while merchant is viewing Chat B
  manager.receiveResponse(chatA, {
    conversation_id: chatA,
    status: 'awaiting_proposal_approval',
    task_id: 'task_100',
    message: 'Chat A: Analysis complete, 2 proposals prepared.',
  })

  // Chat A is done, Chat B is still loading
  assert.equal(manager.conversations[chatA].loading, false)
  assert.equal(manager.conversations[chatB].loading, true)
  assert.equal(manager.conversations[chatA].messages.length, 2)
  assert.equal(manager.conversations[chatB].messages.length, 1)

  // Switch back to Chat A
  manager.selectConversation(chatA)
  assert.equal(manager.conversations[chatA].messages[1].content, 'Chat A: Analysis complete, 2 proposals prepared.')
  assert.equal(manager.conversations[chatA].taskId, 'task_100')
  assert.equal(manager.conversations[chatA].taskStatus, 'awaiting_proposal_approval')

  // Chat B finishes
  manager.receiveResponse(chatB, {
    conversation_id: chatB,
    status: 'completed',
    task_id: 'task_101',
    message: 'Chat B: 3 products found with missing images.',
  })
  assert.equal(manager.conversations[chatB].loading, false)
  assert.equal(manager.conversations[chatB].messages.length, 2)
  assert.equal(manager.conversations[chatB].messages[1].content, 'Chat B: 3 products found with missing images.')
})

test('Test 4: In-Conversation Task Status: task metadata is associated with its conversation', () => {
  const manager = new MultiConversationManager()
  const convId = manager.createNewChat()
  manager.sendMessage(convId, 'Audit catalog')
  manager.receiveResponse(convId, {
    conversation_id: convId,
    status: 'awaiting_proposal_approval',
    task_id: 'task_audit_1',
    message: 'Catalog audited: 4 issues found.',
  })

  assert.equal(manager.conversations[convId].taskId, 'task_audit_1')
  assert.equal(manager.conversations[convId].taskStatus, 'awaiting_proposal_approval')
  assert.equal(manager.conversations[convId].messages[1].status, 'awaiting_proposal_approval')
})
