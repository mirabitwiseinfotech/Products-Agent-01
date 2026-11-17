
from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ReturnDocument

from app.core.config import settings
from app.db.mongodb import database
from app.agent.workflows.state import ACTIVE_TASK_STATUSES


task_collection = database["agent_tasks"]
message_collection = database["agent_messages"]
conversation_collection = database["agent_conversations"]


def _task_scope_query(object_id, application_id=None):
    """
    Preserve legacy store-scoped tasks.

    When application_id is provided, only tasks belonging to
    that registered application can be accessed.
    """
    query = {
        "_id": object_id,
        "$or": [
            {"store": settings.SHOPIFY_STORE_DOMAIN},
            {"store": {"$exists": False}},
        ],
    }

    if application_id is not None:
        query["application_id"] = application_id

    return query


def _conversation_scope_query(object_id, application_id=None):
    query = {
        "_id": object_id,
        "store": settings.SHOPIFY_STORE_DOMAIN,
    }

    if application_id is not None:
        query["application_id"] = application_id

    return query


def current_time():
    return datetime.now(timezone.utc)


def _parse_task_id(task_id: str):
    if not isinstance(task_id, str) or not task_id.strip():
        raise ValueError("Invalid agent task ID.")

    try:
        return ObjectId(task_id)
    except (InvalidId, TypeError) as exc:
        raise ValueError("Invalid agent task ID.") from exc


def create_conversation(application_id: str | None = None) -> str:
    """Create a persistent merchant conversation."""
    now = current_time()

    document = {
        "store": settings.SHOPIFY_STORE_DOMAIN,
        "created_at": now,
        "updated_at": now,
    }

    if application_id is not None:
        document["application_id"] = application_id

    result = conversation_collection.insert_one(document)

    return str(result.inserted_id)


def validate_conversation(
    conversation_id: str,
    application_id: str | None = None,
):
    if not isinstance(conversation_id, str) or not conversation_id.strip():
        raise ValueError("Invalid conversation ID.")

    try:
        object_id = ObjectId(conversation_id)
    except (InvalidId, TypeError) as exc:
        raise ValueError("Invalid conversation ID.") from exc

    conversation = conversation_collection.find_one(
        _conversation_scope_query(object_id, application_id)
    )

    if not conversation:
        raise ValueError("Conversation not found.")

    return conversation


def get_conversation_messages(
    conversation_id: str,
    limit: int = 20,
    application_id: str | None = None,
):
    """Return recent messages in chronological order."""
    validate_conversation(conversation_id, application_id)

    safe_limit = max(1, min(int(limit), 100))

    message_query = {
        "conversation_id": conversation_id,
        "store": settings.SHOPIFY_STORE_DOMAIN,
    }

    if application_id is not None:
        message_query["application_id"] = application_id

    messages = list(
        message_collection.find(
            message_query,
            {
                "_id": 1,
                "role": 1,
                "content": 1,
                "created_at": 1,
                "task_id": 1,
                "data": 1,
            },
        )
        .sort([
            ("created_at", -1),
            ("_id", -1),
        ])
        .limit(safe_limit)
    )

    messages.reverse()

    for message in messages:
        message["id"] = str(message.pop("_id"))

    return messages


def create_task(
    merchant_message: str,
    plan: dict,
    conversation_id: str | None = None,
    application_id: str | None = None,
) -> str:
    """Save a new merchant task, linked to its conversation."""

    if conversation_id is None:
        if application_id is None:
            conversation_id = create_conversation()
        else:
            conversation_id = create_conversation(application_id)
    else:
        validate_conversation(conversation_id, application_id)

    now = current_time()

    document = {
        "merchant_message": merchant_message,
        "plan": plan,
        "conversation_id": conversation_id,
        "store": settings.SHOPIFY_STORE_DOMAIN,
        "status": "planning",
        "result": None,
        "version": 1,
        "created_at": now,
        "updated_at": now,
    }

    if application_id is not None:
        document["application_id"] = application_id

    result = task_collection.insert_one(document)

    conversation_collection.update_one(
        _conversation_scope_query(
            ObjectId(conversation_id),
            application_id,
        ),
        {
            "$set": {
                "updated_at": now,
            }
        },
    )

    return str(result.inserted_id)



def update_task(
    task_id: str,
    status: str,
    result=None,
    application_id: str | None = None,
):
    """
    Backward-compatible task update.

    Existing callers can continue using this function.
    """
    object_id = _parse_task_id(task_id)

    update = {
        "status": status,
        "updated_at": current_time(),
    }

    if result is not None:
        update["result"] = result

    task_collection.update_one(
        _task_scope_query(object_id, application_id),
        {
            "$set": update,
            "$inc": {"version": 1},
        },
    )


def get_task(
    task_id: str,
    application_id: str | None = None,
):
    """Retrieve an existing agent task."""
    object_id = _parse_task_id(task_id)

    return task_collection.find_one(
        _task_scope_query(object_id, application_id)
    )


def get_latest_task(
    conversation_id: str,
    application_id: str | None = None,
):
    """Return the latest task in this conversation."""
    validate_conversation(conversation_id, application_id)

    query = {
        "conversation_id": conversation_id,
        "store": settings.SHOPIFY_STORE_DOMAIN,
    }

    if application_id is not None:
        query["application_id"] = application_id

    return task_collection.find_one(
        query,
        sort=[
            ("updated_at", -1),
            ("created_at", -1),
            ("_id", -1),
        ],
    )


def get_conversation_tasks(
    conversation_id: str,
    limit: int = 100,
    application_id: str | None = None,
):
    """Return persisted tasks for a conversation."""
    validate_conversation(conversation_id, application_id)

    safe_limit = max(1, min(int(limit), 500))

    query = {
        "conversation_id": conversation_id,
        "store": settings.SHOPIFY_STORE_DOMAIN,
    }

    if application_id is not None:
        query["application_id"] = application_id

    tasks = list(
        task_collection.find(query)
        .sort([
            ("updated_at", -1),
            ("created_at", -1),
            ("_id", -1),
        ])
        .limit(safe_limit)
    )

    return tasks


def get_active_task(
    conversation_id: str,
    application_id: str | None = None,
):
    """Return the most recently updated task that still needs action."""
    validate_conversation(conversation_id, application_id)

    query = {
        "conversation_id": conversation_id,
        "store": settings.SHOPIFY_STORE_DOMAIN,
        "status": {
            "$in": list(ACTIVE_TASK_STATUSES),
        },
    }

    if application_id is not None:
        query["application_id"] = application_id

    return task_collection.find_one(
        query,
        sort=[
            ("updated_at", -1),
            ("created_at", -1),
        ],
    )


def transition_task(
    task_id: str,
    expected_status,
    new_status: str,
    result=None,
    extra_fields: dict | None = None,
    application_id: str | None = None,
):
    """
    Atomically change a task only if it is still in an expected state.

    Returns the updated task when successful.
    Returns None when another request already changed its state.
    """
    object_id = _parse_task_id(task_id)

    if isinstance(expected_status, str):
        allowed_statuses = [expected_status]
    else:
        allowed_statuses = list(expected_status or [])

    if not allowed_statuses:
        raise ValueError("At least one expected task status is required.")

    update_fields = {
        "status": new_status,
        "updated_at": current_time(),
    }

    if result is not None:
        update_fields["result"] = result

    if extra_fields:
        protected_fields = {
            "_id",
            "status",
            "store",
            "application_id",
            "conversation_id",
            "created_at",
            "updated_at",
            "version",
        }

        for key, value in extra_fields.items():
            if key in protected_fields:
                raise ValueError(
                    f"Cannot update protected task field: {key}"
                )

            update_fields[key] = value

    query = {
        "$and": [
            _task_scope_query(object_id, application_id),
            {
                "status": {
                    "$in": allowed_statuses,
                }
            },
        ]
    }

    return task_collection.find_one_and_update(
        query,
        {
            "$set": update_fields,
            "$inc": {"version": 1},
        },
        return_document=ReturnDocument.AFTER,
    )


def save_message(
    task_id: str,
    role: str,
    content: str,
    conversation_id: str | None = None,
    data: dict | None = None,
    application_id: str | None = None,
):
    """Save a message with its task, conversation and application ownership."""
    task = None

    try:
        task = task_collection.find_one(
            _task_scope_query(
                ObjectId(task_id),
                application_id,
            )
        )
    except (InvalidId, TypeError):
        pass

    resolved_conversation_id = (
        conversation_id
        or (task or {}).get("conversation_id")
    )

    document = {
        "task_id": task_id,
        "role": role,
        "content": content,
        "store": settings.SHOPIFY_STORE_DOMAIN,
        "created_at": current_time(),
    }

    if application_id is not None:
        document["application_id"] = application_id

    if resolved_conversation_id:
        validate_conversation(
            resolved_conversation_id,
            application_id,
        )
        document["conversation_id"] = resolved_conversation_id

    if data is not None:
        document["data"] = data

    message_collection.insert_one(document)
