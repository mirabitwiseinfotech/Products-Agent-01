
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api.v1 import agent_chat


client = TestClient(app)


# ---------------------------------------------------------
# Shared test helper
# ---------------------------------------------------------

def mock_conversation_storage(
    monkeypatch,
    conversation_id="507f1f77bcf86cd799439011",
):
    """
    Prevent conversation tests from writing to real MongoDB.
    Use a valid MongoDB ObjectId-style conversation ID.
    """

    monkeypatch.setattr(
        agent_chat,
        "save_message",
        lambda *args, **kwargs: None,
    )

    return conversation_id


# ---------------------------------------------------------
# 1. Greeting creates a new conversation
# ---------------------------------------------------------

def test_greeting_creates_conversation(monkeypatch):
    conversation_id = mock_conversation_storage(monkeypatch)

    monkeypatch.setattr(
        agent_chat,
        "create_conversation",
        lambda: conversation_id,
    )

    monkeypatch.setattr(
        agent_chat,
        "classify_message",
        lambda message: "greeting",
    )

    response = client.post(
        "/api/v1/agent-chat/message",
        json={"message": "Hello"},
    )

    assert response.status_code == 200

    data = response.json()

    assert data["conversation_id"] == conversation_id
    assert data["status"] == "conversation"
    assert "Hi" in data["result"]["message"]


# ---------------------------------------------------------
# 2. Existing conversation is reused
# ---------------------------------------------------------

def test_existing_conversation_is_reused(monkeypatch):
    conversation_id = "507f1f77bcf86cd799439012"

    mock_conversation_storage(monkeypatch)

    calls = {
        "created": 0,
        "validated": [],
    }

    def fake_create():
        calls["created"] += 1
        return "507f1f77bcf86cd799439013"

    def fake_validate(received_conversation_id):
        calls["validated"].append(received_conversation_id)
        return True

    monkeypatch.setattr(
        agent_chat,
        "create_conversation",
        fake_create,
    )

    monkeypatch.setattr(
        agent_chat,
        "validate_conversation",
        fake_validate,
    )

    monkeypatch.setattr(
        agent_chat,
        "classify_message",
        lambda message: "greeting",
    )

    response = client.post(
        "/api/v1/agent-chat/message",
        json={
            "message": "Hello again",
            "conversation_id": conversation_id,
        },
    )

    assert response.status_code == 200

    assert response.json()["conversation_id"] == conversation_id

    assert calls["created"] == 0
    assert calls["validated"] == [conversation_id]


# ---------------------------------------------------------
# 3. New message without ID creates a conversation
# ---------------------------------------------------------

def test_new_message_without_id_creates_new_conversation(monkeypatch):
    conversation_id = "507f1f77bcf86cd799439014"

    mock_conversation_storage(monkeypatch)

    calls = {
        "count": 0,
    }

    def fake_create():
        calls["count"] += 1
        return conversation_id

    monkeypatch.setattr(
        agent_chat,
        "create_conversation",
        fake_create,
    )

    monkeypatch.setattr(
        agent_chat,
        "classify_message",
        lambda message: "greeting",
    )

    response = client.post(
        "/api/v1/agent-chat/message",
        json={"message": "Hi"},
    )

    assert response.status_code == 200
    assert response.json()["conversation_id"] == conversation_id
    assert calls["count"] == 1


# ---------------------------------------------------------
# 4. Invalid existing conversation is rejected
# ---------------------------------------------------------

def test_invalid_existing_conversation_is_rejected(monkeypatch):
    mock_conversation_storage(monkeypatch)

    def fake_validate(conversation_id):
        raise ValueError("Conversation not found.")

    monkeypatch.setattr(
        agent_chat,
        "validate_conversation",
        fake_validate,
    )

    response = client.post(
        "/api/v1/agent-chat/message",
        json={
            "message": "Show my catalog issues",
            "conversation_id": "507f1f77bcf86cd799439015",
        },
    )

    assert response.status_code == 400


# ---------------------------------------------------------
# 5. Greeting must not start an agent task
# ---------------------------------------------------------

def test_greeting_does_not_start_agent_task(monkeypatch):
    conversation_id = "507f1f77bcf86cd799439016"

    mock_conversation_storage(monkeypatch)

    calls = {
        "agent": 0,
    }

    monkeypatch.setattr(
        agent_chat,
        "create_conversation",
        lambda: conversation_id,
    )

    monkeypatch.setattr(
        agent_chat,
        "classify_message",
        lambda message: "greeting",
    )

    async def fake_run_agent(*args, **kwargs):
        calls["agent"] += 1

    monkeypatch.setattr(
        agent_chat,
        "run_merchant_agent",
        fake_run_agent,
    )

    response = client.post(
        "/api/v1/agent-chat/message",
        json={"message": "Hello"},
    )

    assert response.status_code == 200
    assert calls["agent"] == 0


# ---------------------------------------------------------
# 6. Conversation history returns messages
# ---------------------------------------------------------

def test_conversation_history_returns_messages(monkeypatch):
    conversation_id = "507f1f77bcf86cd799439017"

    expected_messages = [
        {
            "role": "merchant",
            "content": "Find Hanging Pot",
        },
        {
            "role": "agent",
            "content": "I found Hanging Pot.",
        },
    ]

    monkeypatch.setattr(
        agent_chat,
        "get_conversation_messages",
        lambda received_id, limit=20: expected_messages,
    )

    monkeypatch.setattr(
        agent_chat,
        "validate_conversation",
        lambda received_id: True,
    )

    response = client.get(
        f"/api/v1/agent-chat/conversations/"
        f"{conversation_id}/messages"
    )

    assert response.status_code == 200

    data = response.json()

    assert data["conversation_id"] == conversation_id
    assert data["messages"] == expected_messages


# ---------------------------------------------------------
# 7. History limit is passed to storage
# ---------------------------------------------------------

def test_history_limit_is_passed_to_storage(monkeypatch):
    conversation_id = "507f1f77bcf86cd799439018"

    calls = {}

    def fake_messages(received_id, limit=20):
        calls["conversation_id"] = received_id
        calls["limit"] = limit
        return []

    monkeypatch.setattr(
        agent_chat,
        "get_conversation_messages",
        fake_messages,
    )

    response = client.get(
        f"/api/v1/agent-chat/conversations/"
        f"{conversation_id}/messages?limit=5"
    )

    assert response.status_code == 200
    assert calls["conversation_id"] == conversation_id
    assert calls["limit"] == 5


# ---------------------------------------------------------
# 8. Declining research confirmation is not approval
# ---------------------------------------------------------

def test_research_confirmation_decline_is_not_an_approval(monkeypatch):

    async def fake_confirmation(task_id, approved):
        assert approved is False

        return {
            "task_id": task_id,
            "status": "declined",
            "result": {
                "shopify_updated": False,
                "approval_required": True,
            },
        }

    monkeypatch.setattr(
        agent_chat,
        "confirm_merchant_task",
        fake_confirmation,
    )

    response = client.post(
        "/api/v1/agent-chat/confirm",
        json={
            "task_id": "507f1f77bcf86cd799439019",
            "approved": False,
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "declined"
    assert response.json()["result"]["shopify_updated"] is False
