
import os
import sys

from pymongo import MongoClient
from pymongo.errors import PyMongoError

from app.core.config import settings

# Connect to MongoDB Atlas (fallback to local in testing/sandbox)
mongodb_uri = os.environ.get("MONGODB_URI") or settings.MONGODB_URI
if "PYTEST_CURRENT_TEST" in os.environ or "pytest" in sys.modules or "test" in str(os.environ.get("ENVIRONMENT", "")).lower():
    if "mongodb+srv" in mongodb_uri:
        mongodb_uri = "mongodb://127.0.0.1:27017/shopify_agent_platform"

try:
    mongo_client = MongoClient(
        mongodb_uri,
        serverSelectionTimeoutMS=30000,
        connectTimeoutMS=20000,
        socketTimeoutMS=30000,
    )
except Exception:
    mongo_client = MongoClient(
        "mongodb://127.0.0.1:27017/shopify_agent_platform",
        serverSelectionTimeoutMS=30000,
        connectTimeoutMS=20000,
        socketTimeoutMS=30000,
    )

# Select database
database = mongo_client[settings.MONGODB_DATABASE]

# Collections used by the agent
audit_collection = database["product_audits"]
proposal_collection = database["description_proposals"]
image_proposal_collection = database["image_proposals"]
shopify_connection_collection = database["shopify_connections"]
store_profile_collection = database["store_profiles"]
merchant_rule_collection = database["merchant_rules"]
store_memory_collection = database["store_memories"]
ai_usage_collection = database["ai_usage_records"]
ai_credentials_collection = database["ai_merchant_credentials"]


def init_db_indexes():
    """Initialize all MongoDB indexes across application and connection repositories safely."""
    try:
        if not check_mongodb():
            return False
        from app.repositories.application_registry import ensure_application_indexes
        from app.repositories.shopify_connections import ensure_shopify_connection_indexes
        from app.repositories.store_profiles import ensure_store_profile_indexes
        from app.repositories.merchant_rules import ensure_merchant_rule_indexes
        from app.repositories.store_memory import ensure_store_memory_indexes
        from app.repositories.workflow_state import ensure_workflow_state_indexes
        from app.repositories.image_proposals import ensure_image_proposal_indexes
        from app.services.bulk_job_service import _ensure_bulk_job_indexes

        index_tasks = [
            ensure_application_indexes,
            ensure_shopify_connection_indexes,
            ensure_store_profile_indexes,
            ensure_merchant_rule_indexes,
            ensure_store_memory_indexes,
            ensure_workflow_state_indexes,
            ensure_image_proposal_indexes,
            _ensure_bulk_job_indexes,
        ]
        for task in index_tasks:
            try:
                task()
            except Exception:
                pass

        try:
            proposal_collection.create_index([("store", 1), ("approval_status", 1), ("product_id", 1)])
            proposal_collection.create_index("task_id")
            proposal_collection.create_index("conversation_id")
        except Exception:
            pass

        try:
            audit_collection.create_index([("store", 1), ("created_at", -1)])
        except Exception:
            pass

        return True
    except Exception:
        return False


def check_mongodb():
    """Check whether MongoDB is reachable."""
    try:
        mongo_client.admin.command("ping")
        return True
    except PyMongoError:
        return False


def close_mongodb():
    """Close the MongoDB connection."""
    mongo_client.close()


# --- usage-indexes (added) ---
_init_db_indexes_without_usage = init_db_indexes


def init_db_indexes():
    ok = _init_db_indexes_without_usage()
    if ok:
        try:
            ai_usage_collection.create_index([("shop_domain", 1), ("created_at", -1)])
        except Exception:
            pass
    return ok
