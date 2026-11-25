# Shopify Commerce Readiness Agent — Chat-First Interface

A dedicated ChatGPT-style Shopify AI Agent interface built with React 19, Vite, and Shopify Polaris (`@shopify/polaris`).

The merchant performs all normal Agent activities through **one conversation interface**, backed by an autonomous FastAPI backend.

---

## 1. Key Interface Capabilities

1. **Chat as the Main Workspace:**
   - Default landing page is the AI Agent conversation stream.
   - Natural language operations: *"Audit my catalog"*, *"Find products with missing descriptions"*, *"Improve description for [Product]"*, *"Show pending proposals"*, *"Remember my brand guidelines"*.
   - Fixed bottom multiline message composer with Enter-to-send, Shift+Enter for newline, quick chips, and safety disclaimer.
   - Welcome screen with 2×2 suggested prompt cards for one-click catalog operations.

2. **Streamlined Sidebar:**
   - **Identity:** Prominent Agent logo (🤖) and application name.
   - **`+ New Chat`:** Starts a fresh session and resets the conversation area.
   - **Recent Chats:** Persistent conversation history with one-click restoration via `getConversationMessages`.
   - **Recent Tasks:** Real-time list of executed tasks and statuses (`completed`, `awaiting_approval`, `approved`, `declined`, `failed`).
   - **Store Selector:** Live status dot (Connected / Attention Needed / Offline), store name, and myshopify domain.
   - **Settings & Management:** One-click modal to manage guidelines, store memory, proposals, and connection diagnostics.

3. **Structured In-Chat Results:**
   - **Catalog Audit Summary Cards (`AuditSummaryCard`):** Readiness score, breakdown of missing descriptions, images, tags, and SEO, with quick action triggers.
   - **Missing Product Information Cards (`MissingProductsCard`):** Compact product issue cards with direct *"Improve with AI"* buttons.
   - **Inline Proposal Cards (`ProposalCard`):** Side-by-side comparison of current Shopify content vs proposed AI updates, with Approve and Decline actions.
   - **Shopify Mutation Verification:** Clear badges showing verified GraphQL writes to Shopify.

4. **Shopify Connection Diagnostics & Safety:**
   - Distinguishes **Backend Health** from **Shopify API Access / OAuth**.
   - If store credentials expire or permissions need attention, displays actionable *"The connected Shopify account needs attention"* banner with a direct Reconnect via OAuth action.
   - Zero frontend token exposure: all authentication secrets remain securely encrypted in the backend.

---

## 2. Directory Structure

```text
frontend/src/
├── components/
│   ├── layout/
│   │   ├── AppLayout.jsx          # Chat-first frame with collapsible sidebar & header
│   │   ├── Sidebar.jsx            # Recent chats, recent tasks, store selector, settings
│   │   └── Header.jsx             # Top bar status badges
│   ├── agent/
│   │   ├── AgentChat.jsx          # Centered 840px conversation stream & input composer
│   │   ├── ChatMessage.jsx        # Merchant vs AI message bubbles with inline result cards
│   │   ├── ChatInput.jsx          # Pinned input bar with quick prompt chips & disclaimer
│   │   ├── AuditSummaryCard.jsx   # Structured in-chat catalog audit summary
│   │   ├── MissingProductsCard.jsx# Structured in-chat list of products with missing data
│   │   ├── ProposalCard.jsx       # Side-by-side proposal comparison with Approve/Reject
│   │   └── TaskStatus.jsx         # Polaris status badges
│   ├── settings/
│   │   └── SettingsModal.jsx      # Modal for connection diagnostics, rules, memory, catalog
│   └── common/
│       ├── LoadingState.jsx       # Polaris Skeleton & Spinner
│       ├── ErrorState.jsx         # Polaris Banner with retry action
│       ├── EmptyState.jsx         # Polaris EmptyState illustrations
│       └── ConfirmDialog.jsx      # Confirmation dialog for destructive actions
├── features/
│   ├── dashboard/DashboardPage.jsx# Live metrics overview & quick actions
│   ├── catalog/CatalogPage.jsx    # Complete product readiness table & filter
│   ├── proposals/ProposalsPage.jsx# Dedicated batch proposal approval center
│   ├── guidelines/GuidelinesPage.jsx # Merchant business rules CRUD & active toggles
│   ├── memory/MemoryPage.jsx      # Store memory CRUD & semantic search test
│   └── conversations/ConversationsPage.jsx # Full conversation audit logs
├── services/
│   ├── api.js                     # Core API client & backward-compatible facade
│   ├── agentService.js            # Chat & confirmation API endpoints
│   ├── catalogService.js          # Product audit & readiness API endpoints
│   ├── proposalService.js         # Proposal lifecycle & action endpoints
│   ├── guidelineService.js        # Merchant rules API endpoints
│   ├── memoryService.js           # Store memory API endpoints
│   ├── proposalLifecycle.js       # Proposal state machine helper
│   └── responseFormatter.js       # Agent response formatting utilities
├── App.jsx                        # Main application container & state coordinator
└── main.jsx                       # Entry point with Polaris AppProvider
```

---

## 3. Environment Configuration

Create `.env` in `frontend/` (see `frontend/.env.example`):

```bash
VITE_API_URL=http://127.0.0.1:8000
```

---

## 4. Development & Build Commands

```bash
# Start local development server with Vite HMR
npm run dev

# Run ESLint across all source files
npm run lint

# Run unit tests
npm test

# Build production bundle for deployment
npm run build
```
