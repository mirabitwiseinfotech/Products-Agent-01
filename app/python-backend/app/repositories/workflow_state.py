from datetime import datetime, timezone
import logging

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ASCENDING, DESCENDING, ReturnDocument

from app.core.config import settings
from app.db.mongodb import database
from app.agent.workflows.state import ACTIVE_TASK_STATUSES
from app.schemas.shopify_connection import normalize_shop_domain

logger = logging.getLogger(__name__)

task_collection = database["agent_tasks"]
message_collection = database["agent_messages"]
conversation_collection = database["agent_conversations"]
proposal_collection = database["description_proposals"]


def ensure_workflow_state_indexes():
    """Create indexes required by conversation, message, and task workflows."""
    try:
        conversation_collection.create_index(
            [("store", ASCENDING), ("updated_at", DESCENDING)],
            name="conv_store_updated_at_idx",
        )
        conversation_collection.create_index(
            [("application_id", ASCENDING), ("store", ASCENDING), ("updated_at", DESCENDING)],
            name="conv_app_store_updated_at_idx",
        )
        message_collection.create_index(
            [("conversation_id", ASCENDING), ("created_at", DESCENDING)],
            name="msg_conv_created_at_idx",
        )
        message_collection.create_index(
            [("conversation_id", ASCENDING), ("role", ASCENDING), ("created_at", ASCENDING)],
            name="msg_conv_role_created_at_idx",
        )
        message_collection.create_index(
            [("store", ASCENDING), ("conversation_id", ASCENDING), ("created_at", DESCENDING)],
            name="msg_store_conv_created_at_idx",
        )
        task_collection.create_index(
            [("conversation_id", ASCENDING), ("updated_at", DESCENDING)],
            name="task_conv_updated_at_idx",
        )
        task_collection.create_index(
            [("store", ASCENDING), ("status", ASCENDING)],
            name="task_store_status_idx",
        )
    except Exception as exc:
        logger.warning("Could not create workflow state indexes: %s", exc)


def _resolve_shop(shop_domain: str | None) -> str | None:
    if not shop_domain:
        return None
    try:
        return normalize_shop_domain(shop_domain)
    except ValueError:
        return str(shop_domain).strip().lower()


def _task_scope_query(object_id, application_id=None, shop_domain=None):
    """
    Enforce task isolation by (application_id, store).

    When shop_domain is provided, strictly matches that store.
    When shop_domain is omitted, preserves legacy fallback to settings.SHOPIFY_STORE_DOMAIN.
    """
    norm_shop = _resolve_shop(shop_domain)
    if norm_shop:
        query = {
            "_id": object_id,
            "store": norm_shop,
        }
    else:
        query = {
            "_id": object_id,
            "$or": [
                {"store": settings.SHOPIFY_STORE_DOMAIN},
                {"store": {"$exists": False}},
            ],
        }

    if application_id is not None:
        query["application_id"] = str(application_id).strip()

    return query


def _conversation_scope_query(object_id, application_id=None, shop_domain=None):
    norm_shop = _resolve_shop(shop_domain)
    store = norm_shop if norm_shop else settings.SHOPIFY_STORE_DOMAIN
    query = {
        "_id": object_id,
        "store": store,
    }

    if application_id is not None:
        query["application_id"] = str(application_id).strip()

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


def create_conversation(
    application_id: str | None = None,
    shop_domain: str | None = None,
) -> str:
    """Create a persistent merchant conversation scoped to (application_id, store)."""
    now = current_time()
    norm_shop = _resolve_shop(shop_domain)
    store = norm_shop if norm_shop else settings.SHOPIFY_STORE_DOMAIN

    document = {
        "store": store,
        "created_at": now,
        "updated_at": now,
    }

    if application_id is not None:
        document["application_id"] = str(application_id).strip()

    result = conversation_collection.insert_one(document)

    return str(result.inserted_id)


def validate_conversation(
    conversation_id: str,
    application_id: str | None = None,
    shop_domain: str | None = None,
):
    if not isinstance(conversation_id, str) or not conversation_id.strip():
        raise ValueError("Invalid conversation ID.")

    try:
        object_id = ObjectId(conversation_id)
    except (InvalidId, TypeError) as exc:
        raise ValueError("Invalid conversation ID.") from exc

    conversation = conversation_collection.find_one(
        _conversation_scope_query(object_id, application_id, shop_domain)
    )

    if not conversation:
        raise ValueError("Conversation not found.")

    return conversation


def get_conversation_messages(
    conversation_id: str,
    limit: int | None = None,
    application_id: str | None = None,
    shop_domain: str | None = None,
    before_id: str | None = None,
    skip: int = 0,
):
    """Return recent messages in chronological order, strictly scoped by store, with pagination support."""
    validate_conversation(conversation_id, application_id, shop_domain)

    effective_limit = settings.CONVERSATION_HISTORY_LIMIT if limit is None else limit
    safe_limit = max(1, min(int(effective_limit), 200))
    norm_shop = _resolve_shop(shop_domain)
    store = norm_shop if norm_shop else settings.SHOPIFY_STORE_DOMAIN

    message_query = {
        "conversation_id": conversation_id,
        "store": store,
    }

    if application_id is not None:
        message_query["application_id"] = str(application_id).strip()

    if before_id:
        try:
            message_query["_id"] = {"$lt": ObjectId(before_id)}
        except (InvalidId, TypeError):
            pass

    cursor = (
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
    )

    if skip > 0:
        cursor = cursor.skip(skip)

    messages = list(cursor.limit(safe_limit))

    messages.reverse()

    # Pre-collect task IDs needing recovery
    needed_task_ids = set()
    for message in messages:
        if not message.get("data") and message.get("task_id"):
            try:
                needed_task_ids.add(ObjectId(message["task_id"]))
            except Exception:
                pass

    tasks_by_id = {}
    if needed_task_ids:
        try:
            for t in task_collection.find(
                {"_id": {"$in": list(needed_task_ids)}},
                {"result": 1, "status": 1},
            ):
                tasks_by_id[str(t["_id"])] = t
        except Exception:
            pass

    # Collect proposal IDs needing enrichment
    needed_prop_ids = set()
    for message in messages:
        message["id"] = str(message.pop("_id"))
        data = message.get("data")

        # If message has no structured data but has a task_id, recover result from task
        if not data and message.get("task_id"):
            task_id_str = str(message["task_id"])
            task_doc = tasks_by_id.get(task_id_str)
            if not task_doc:
                try:
                    task_doc = task_collection.find_one(
                        {"_id": ObjectId(message["task_id"])},
                        {"result": 1, "status": 1},
                    )
                except Exception:
                    pass
            if task_doc and task_doc.get("result"):
                data = task_doc["result"]
                message["data"] = data
                if task_doc.get("status") and not message.get("status"):
                    message["status"] = task_doc["status"]

        if isinstance(data, dict):
            # Also attach result directly to message for consistent frontend access
            message["result"] = data.get("result") if "result" in data else data

            props = data.get("proposals")
            if isinstance(props, list):
                for p in props:
                    if isinstance(p, dict) and p.get("proposal_id"):
                        try:
                            needed_prop_ids.add(ObjectId(p["proposal_id"]))
                        except Exception:
                            pass

    props_by_id = {}
    if needed_prop_ids:
        try:
            for p in proposal_collection.find({"_id": {"$in": list(needed_prop_ids)}}):
                props_by_id[str(p["_id"])] = p
        except Exception:
            pass

    for message in messages:
        data = message.get("data")
        if isinstance(data, dict):
            props = data.get("proposals")
            if isinstance(props, list):
                updated_props = []
                for p in props:
                    if isinstance(p, dict) and p.get("proposal_id"):
                        prop_id_str = str(p["proposal_id"])
                        prop_doc = props_by_id.get(prop_id_str)
                        if not prop_doc:
                            try:
                                prop_doc = proposal_collection.find_one({"_id": ObjectId(p["proposal_id"])})
                            except Exception:
                                pass
                        if prop_doc:
                            p_copy = dict(p)
                            p_copy["approval_status"] = prop_doc.get("approval_status", p.get("approval_status"))
                            p_copy["lifecycle_status"] = prop_doc.get("lifecycle_status", p.get("lifecycle_status"))
                            p_copy["status"] = prop_doc.get("lifecycle_status") or prop_doc.get("approval_status")
                            updated_props.append(p_copy)
                            continue
                    updated_props.append(p)
                data["proposals"] = updated_props

    return messages


def restore_task_result_from_structured_data(data: dict) -> dict:
    """Helper to unwrap and normalize structured task result from message data."""
    if not isinstance(data, dict):
        return {}
    return data.get("result") if "result" in data else data


def list_conversations(
    limit: int = 20,
    application_id: str | None = None,
    shop_domain: str | None = None,
) -> list[dict]:
    """Return recent conversations for a store, with preview title from first merchant message."""
    safe_limit = max(1, min(int(limit), 50))
    norm_shop = _resolve_shop(shop_domain)
    store = norm_shop if norm_shop else settings.SHOPIFY_STORE_DOMAIN

    query = {"store": store}
    if application_id is not None:
        query["application_id"] = str(application_id).strip()

    convs = list(
        conversation_collection.find(query)
        .sort([("updated_at", -1), ("_id", -1)])
        .limit(safe_limit)
    )

    cids = [str(c["_id"]) for c in convs]
    # Filter out empty conversations with no messages so session history stays clean
    if cids:
        cids_with_messages = set()
        try:
            if hasattr(message_collection, "distinct"):
                cids_with_messages = set(
                    message_collection.distinct(
                        "conversation_id",
                        {"conversation_id": {"$in": cids}, "store": store},
                    )
                )
            else:
                for doc in message_collection.find(
                    {"conversation_id": {"$in": cids}, "store": store},
                    {"conversation_id": 1},
                ):
                    cid_val = doc.get("conversation_id")
                    if cid_val:
                        cids_with_messages.add(cid_val)
        except Exception:
            cids_with_messages = set(cids)
        convs = [c for c in convs if str(c["_id"]) in cids_with_messages]
        cids = [str(c["_id"]) for c in convs]

    titles_by_cid = {}
    if cids:
        if hasattr(message_collection, "aggregate"):
            try:
                pipeline = [
                    {"$match": {"conversation_id": {"$in": cids}, "role": "merchant"}},
                    {"$sort": {"created_at": 1}},
                    {"$group": {"_id": "$conversation_id", "first_content": {"$first": "$content"}}},
                ]
                for item in message_collection.aggregate(pipeline):
                    first_content = item.get("first_content") or ""
                    titles_by_cid[item["_id"]] = first_content[:35]
            except Exception:
                pass

        missing_cids = [cid for cid in cids if cid not in titles_by_cid]
        for cid in missing_cids:
            try:
                msg = message_collection.find_one(
                    {"conversation_id": cid, "role": "merchant"},
                    sort=[("created_at", 1)],
                )
                if msg:
                    titles_by_cid[cid] = msg.get("content", "")[:35]
                else:
                    any_msg = message_collection.find_one(
                        {"conversation_id": cid},
                        sort=[("created_at", 1)],
                    )
                    if any_msg:
                        titles_by_cid[cid] = (any_msg.get("content") or "")[:35]
            except Exception:
                pass

    results = []
    for c in convs:
        cid = str(c["_id"])
        title = titles_by_cid.get(cid) or f"Chat {cid[:8]}"
        results.append({
            "id": cid,
            "title": title,
            "created_at": c.get("created_at"),
            "updated_at": c.get("updated_at"),
            "store": c.get("store"),
        })
    return results


def list_tasks(
    limit: int = 20,
    application_id: str | None = None,
    shop_domain: str | None = None,
) -> list[dict]:
    """Return recent tasks for a store with their associated conversation context."""
    safe_limit = max(1, min(int(limit), 50))
    norm_shop = _resolve_shop(shop_domain)
    store = norm_shop if norm_shop else settings.SHOPIFY_STORE_DOMAIN

    query = {"store": store}
    if application_id is not None:
        query["application_id"] = str(application_id).strip()

    tasks = list(
        task_collection.find(query)
        .sort([("created_at", -1), ("_id", -1)])
        .limit(safe_limit)
    )

    results = []
    for t in tasks:
        tid = str(t["_id"])
        res = t.get("result") or {}
        results.append({
            "taskId": tid,
            "conversationId": t.get("conversation_id"),
            "type": res.get("task_type") or t.get("task_type") or "Agent Task",
            "status": t.get("status", "completed"),
            "title": (res.get("message") or t.get("message") or "Task")[:32],
            "timestamp": t.get("created_at"),
            "store": t.get("store"),
        })
    return results


def create_task(
    merchant_message: str | None = None,
    plan: dict | None = None,
    conversation_id: str | None = None,
    application_id: str | None = None,
    shop_domain: str | None = None,
    status: str = "planning",
    result: dict | None = None,
    **kwargs,
) -> str:
    """Save a new merchant task, linked to its conversation and scoped to store."""
    if merchant_message is None:
        merchant_message = kwargs.pop("message", "") or ""
    if plan is None:
        plan = kwargs.pop("plan", {}) or {}
    if conversation_id is None:
        conversation_id = kwargs.pop("conversation_id", None)

    norm_shop = _resolve_shop(shop_domain)
    store = norm_shop if norm_shop else settings.SHOPIFY_STORE_DOMAIN

    if conversation_id is None:
        try:
            conversation_id = create_conversation(
                application_id=application_id,
                shop_domain=shop_domain,
            )
        except TypeError:
            try:
                conversation_id = create_conversation(application_id=application_id)
            except TypeError:
                conversation_id = create_conversation()
    else:
        try:
            validate_conversation(
                conversation_id,
                application_id=application_id,
                shop_domain=shop_domain,
            )
        except TypeError:
            try:
                validate_conversation(conversation_id, application_id=application_id)
            except TypeError:
                validate_conversation(conversation_id)

    now = current_time()

    document = {
        "merchant_message": merchant_message,
        "plan": plan,
        "conversation_id": conversation_id,
        "store": store,
        "status": status,
        "result": result,
        "version": 1,
        "created_at": now,
        "updated_at": now,
    }

    if application_id is not None:
        document["application_id"] = str(application_id).strip()

    result = task_collection.insert_one(document)

    conversation_collection.update_one(
        _conversation_scope_query(
            ObjectId(conversation_id),
            application_id=application_id,
            shop_domain=shop_domain,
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
    shop_domain: str | None = None,
):
    """
    Task update enforcing (application_id, store) scoping.
    """
    object_id = _parse_task_id(task_id)

    update = {
        "status": status,
        "updated_at": current_time(),
    }

    if result is not None:
        update["result"] = result

    task_collection.update_one(
        _task_scope_query(object_id, application_id, shop_domain),
        {
            "$set": update,
            "$inc": {"version": 1},
        },
    )


def get_task(
    task_id: str,
    application_id: str | None = None,
    shop_domain: str | None = None,
):
    """Retrieve an existing agent task enforcing (application_id, store) scoping."""
    object_id = _parse_task_id(task_id)

    return task_collection.find_one(
        _task_scope_query(object_id, application_id, shop_domain)
    )


def get_latest_task(
    conversation_id: str,
    application_id: str | None = None,
    shop_domain: str | None = None,
):
    """Return the latest task in this conversation scoped to store."""
    validate_conversation(conversation_id, application_id, shop_domain)
    norm_shop = _resolve_shop(shop_domain)
    store = norm_shop if norm_shop else settings.SHOPIFY_STORE_DOMAIN

    query = {
        "conversation_id": conversation_id,
        "store": store,
    }

    if application_id is not None:
        query["application_id"] = str(application_id).strip()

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
    shop_domain: str | None = None,
):
    """Return persisted tasks for a conversation scoped to store."""
    validate_conversation(conversation_id, application_id, shop_domain)

    safe_limit = max(1, min(int(limit), 500))
    norm_shop = _resolve_shop(shop_domain)
    store = norm_shop if norm_shop else settings.SHOPIFY_STORE_DOMAIN

    query = {
        "conversation_id": conversation_id,
        "store": store,
    }

    if application_id is not None:
        query["application_id"] = str(application_id).strip()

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
    shop_domain: str | None = None,
):
    """Return the most recently updated active task scoped to store."""
    validate_conversation(conversation_id, application_id, shop_domain)
    norm_shop = _resolve_shop(shop_domain)
    store = norm_shop if norm_shop else settings.SHOPIFY_STORE_DOMAIN

    query = {
        "conversation_id": conversation_id,
        "store": store,
        "status": {
            "$in": list(ACTIVE_TASK_STATUSES),
        },
    }

    if application_id is not None:
        query["application_id"] = str(application_id).strip()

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
    shop_domain: str | None = None,
):
    """
    Atomically change a task only if it is still in an expected state
    and belongs to the authenticated (application_id, store).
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
            _task_scope_query(object_id, application_id, shop_domain),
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
    task_id: str | None,
    role: str,
    content: str,
    conversation_id: str | None = None,
    data: dict | None = None,
    application_id: str | None = None,
    shop_domain: str | None = None,
):
    """Save a message with its task, conversation, store and application ownership."""
    task = None
    norm_shop = _resolve_shop(shop_domain)

    if task_id:
        try:
            task = task_collection.find_one(
                _task_scope_query(
                    ObjectId(task_id),
                    application_id,
                    shop_domain,
                )
            )
        except (InvalidId, TypeError):
            pass

    resolved_conversation_id = (
        conversation_id
        or (task or {}).get("conversation_id")
    )

    resolved_store = (
        norm_shop
        or (task or {}).get("store")
        or settings.SHOPIFY_STORE_DOMAIN
    )

    document = {
        "task_id": task_id,
        "role": role,
        "content": content,
        "store": resolved_store,
        "created_at": current_time(),
    }

    if application_id is not None:
        document["application_id"] = str(application_id).strip()

    if resolved_conversation_id:
        validate_conversation(
            resolved_conversation_id,
            application_id=application_id,
            shop_domain=resolved_store,
        )
        document["conversation_id"] = resolved_conversation_id

    if data is not None:
        document["data"] = data

    document.update(_request_link())  # request-link
    message_collection.insert_one(document)


def delete_message(
    message_id: str,
    conversation_id: str | None = None,
    application_id: str | None = None,
    shop_domain: str | None = None,
) -> dict:
    """Safely delete a message pair (merchant request + agent response), scoped by store, application, and conversation."""
    try:
        obj_id = ObjectId(message_id)
    except (InvalidId, TypeError) as exc:
        raise ValueError("Invalid message ID.") from exc

    norm_shop = _resolve_shop(shop_domain)
    store = norm_shop if norm_shop else settings.SHOPIFY_STORE_DOMAIN

    query: dict = {
        "_id": obj_id,
        "store": store,
    }
    if conversation_id:
        validate_conversation(
            conversation_id,
            application_id=application_id,
            shop_domain=store,
        )
        query["conversation_id"] = str(conversation_id).strip()
    if application_id is not None:
        query["application_id"] = str(application_id).strip()

    target_doc = message_collection.find_one(query)
    if not target_doc:
        return {
            "deleted": False,
            "deleted_ids": [],
            "conversation_id": conversation_id,
            "conversation_empty": False,
        }

    conv_id = str(target_doc.get("conversation_id") or conversation_id or "").strip()
    role = target_doc.get("role")
    task_id = target_doc.get("task_id")

    partner_docs = []
    if conv_id:
        scope_filter: dict = {"conversation_id": conv_id, "store": store}
        if application_id is not None:
            scope_filter["application_id"] = str(application_id).strip()

        if role == "merchant":
            if task_id:
                partner_docs = list(
                    message_collection.find({
                        **scope_filter,
                        "role": "agent",
                        "task_id": task_id,
                    })
                )
            if not partner_docs:
                next_merchant = message_collection.find_one(
                    {
                        **scope_filter,
                        "role": "merchant",
                        "_id": {"$gt": target_doc["_id"]},
                    },
                    sort=[("_id", 1)],
                )
                agent_filter: dict = {
                    **scope_filter,
                    "role": "agent",
                    "_id": {"$gt": target_doc["_id"]},
                }
                if next_merchant:
                    agent_filter["_id"]["$lt"] = next_merchant["_id"]
                partner_docs = list(
                    message_collection.find(agent_filter).sort([("_id", 1)])
                )
        elif role == "agent":
            if task_id:
                partner_docs = list(
                    message_collection.find({
                        **scope_filter,
                        "role": "merchant",
                        "task_id": task_id,
                    })
                )
            if not partner_docs:
                prev_merchant = message_collection.find_one(
                    {
                        **scope_filter,
                        "role": "merchant",
                        "_id": {"$lt": target_doc["_id"]},
                    },
                    sort=[("_id", -1)],
                )
                if prev_merchant:
                    partner_docs = [prev_merchant]

    all_ids_to_delete = [target_doc["_id"]] + [p["_id"] for p in partner_docs]
    deleted_ids = [str(i) for i in all_ids_to_delete]

    del_filter: dict = {"_id": {"$in": all_ids_to_delete}, "store": store}
    if application_id is not None:
        del_filter["application_id"] = str(application_id).strip()
    message_collection.delete_many(del_filter)

    conversation_empty = False
    if conv_id:
        remaining_filter: dict = {"conversation_id": conv_id, "store": store}
        if application_id is not None:
            remaining_filter["application_id"] = str(application_id).strip()
        remaining_count = message_collection.count_documents(remaining_filter)

        if remaining_count == 0:
            conversation_empty = True
            try:
                conv_del_filter: dict = {"_id": ObjectId(conv_id), "store": store}
                if application_id is not None:
                    conv_del_filter["application_id"] = str(application_id).strip()
                conversation_collection.delete_one(conv_del_filter)
            except (InvalidId, TypeError):
                pass
        else:
            latest_msg = message_collection.find_one(
                remaining_filter,
                sort=[("created_at", -1), ("_id", -1)],
            )
            if latest_msg:
                try:
                    conv_upd_filter: dict = {"_id": ObjectId(conv_id), "store": store}
                    if application_id is not None:
                        conv_upd_filter["application_id"] = str(application_id).strip()
                    conversation_collection.update_one(
                        conv_upd_filter,
                        {"$set": {"updated_at": latest_msg.get("created_at", current_time())}},
                    )
                except (InvalidId, TypeError):
                    pass

    return {
        "deleted": True,
        "deleted_ids": deleted_ids,
        "conversation_id": conv_id,
        "conversation_empty": conversation_empty,
    }


def delete_conversation(
    conversation_id: str,
    application_id: str | None = None,
    shop_domain: str | None = None,
) -> dict:
    """Safely delete an entire conversation and its messages, scoped by store and application."""
    if not isinstance(conversation_id, str) or not conversation_id.strip():
        raise ValueError("Invalid conversation ID.")

    clean_cid = str(conversation_id).strip()
    try:
        obj_id = ObjectId(clean_cid)
    except (InvalidId, TypeError) as exc:
        raise ValueError("Invalid conversation ID.") from exc

    norm_shop = _resolve_shop(shop_domain)
    store = norm_shop if norm_shop else settings.SHOPIFY_STORE_DOMAIN

    msg_filter: dict = {
        "conversation_id": clean_cid,
        "store": store,
    }
    if application_id is not None:
        msg_filter["application_id"] = str(application_id).strip()

    conv_filter: dict = {
        "_id": obj_id,
        "store": store,
    }
    if application_id is not None:
        conv_filter["application_id"] = str(application_id).strip()

    msg_res = message_collection.delete_many(msg_filter)
    deleted_messages = msg_res.deleted_count if msg_res else 0

    conv_res = conversation_collection.delete_one(conv_filter)
    deleted_conv = conv_res.deleted_count if conv_res else 0

    if deleted_messages == 0 and deleted_conv == 0:
        return {
            "deleted": False,
            "deleted_messages": 0,
            "conversation_id": clean_cid,
        }

    return {
        "deleted": True,
        "deleted_messages": deleted_messages,
        "conversation_id": clean_cid,
    }



# --- request-link (added) ---
def _request_link():
    try:
        from app.key_usage.context import current_parent_request_id, current_request_id
        own = current_request_id.get()
        if not own:
            return {}
        return {"request_id": own, "parent_request_id": current_parent_request_id.get() or own}
    except Exception:
        return {}


_create_task_without_origin = create_task


def create_task(*args, **kwargs):
    task_id = _create_task_without_origin(*args, **kwargs)
    try:
        origin = _request_link().get("parent_request_id")
        if origin:
            task_collection.update_one({"_id": ObjectId(task_id)}, {"$set": {"origin_request_id": origin}})
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("Could not save origin request id: %s", exc)
    return task_id
