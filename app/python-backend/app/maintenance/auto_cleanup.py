"""
Automatic MongoDB cleanup for Product Growth Agent.
Unapproved data is deleted after 24 hours. Approved / applied data is never deleted.

Dry run :  python -m app.maintenance.auto_cleanup
Delete  :  python -m app.maintenance.auto_cleanup --apply
It also runs by itself every hour when the backend starts (see main.py).
Set AUTO_CLEANUP=false in .env to switch the automatic run off.
"""
import argparse
import asyncio
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import gridfs
from bson import ObjectId
from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

HOURS = 24          # unapproved data lives this long
KEEP_AUDITS = 3     # newest audits always kept per store

# (collection, status field, delete NOW statuses, delete after HOURS statuses, time fields)
STATUS_RULES = [
    ("description_proposals", "approval_status",
     ["rejected", "stale", "verification_failed"],
     ["prompt_generated", "needs_information"],
     ["created_at", "updated_at"]),
    ("image_proposals", "status",
     ["rejected", "failed"],
     [],
     ["created_at", "updated_at"]),
    ("agent_tasks", "status",
     [],
     ["superseded", "declined", "failed", "unsupported", "verification_failed",
      "research_failed", "awaiting_proposal_approval", "proposals_ready",
      "awaiting_confirmation", "verification_required"],
     ["updated_at", "created_at"]),
    ("bulk_jobs", "status",
     [],
     ["in_progress"],
     ["updated_at", "created_at"]),
]


def mb(value):
    return round(value / 1048576, 2)


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@lru_cache(maxsize=1)
def get_db():
    return MongoClient(os.getenv("MONGODB_URI"))[os.getenv("MONGODB_DATABASE")]


def first_seen(coll, doc, time_fields, now, apply):
    """When was this document created? Uses a date field, the _id time, or a stamp we add."""
    for field in time_fields:
        if isinstance(doc.get(field), datetime):
            return doc[field]
    if isinstance(doc["_id"], ObjectId):
        return doc["_id"].generation_time.replace(tzinfo=None)
    seen = doc.get("_cleanup_seen_at")
    if isinstance(seen, datetime):
        return seen
    if apply:
        coll.update_one({"_id": doc["_id"]}, {"$set": {"_cleanup_seen_at": now}})
    return now


def delete_ids(coll, ids):
    for i in range(0, len(ids), 200):
        coll.delete_many({"_id": {"$in": ids[i:i + 200]}})


def clean_images(db, now, apply):
    files = db["generated_product_images.files"]
    cutoff = now - timedelta(hours=HOURS)
    keep = ["approved", "approved_applied", "applied"]
    query = {
        "metadata.shopify_uploaded": {"$ne": True},
        "$or": [
            {"metadata.approval_status": "rejected"},
            {"metadata.approval_status": {"$nin": keep}, "uploadDate": {"$lt": cutoff}},
        ],
    }
    found = list(files.find(query, {"length": 1}))
    size = sum(f.get("length", 0) for f in found)
    print(f"  generated images: {len(found)} unapproved images = {mb(size)} MB")
    if apply and found:
        bucket = gridfs.GridFSBucket(db, bucket_name="generated_product_images")
        for f in found:
            try:
                bucket.delete(f["_id"])      # deletes the file AND its chunks
            except gridfs.errors.NoFile:
                pass


def clean_status_rule(db, rule, now, apply):
    name, field, now_statuses, later_statuses, time_fields = rule
    coll = db[name]
    cutoff = now - timedelta(hours=HOURS)
    statuses = now_statuses + later_statuses
    keep_fields = {"created_at": 1, "updated_at": 1, "_cleanup_seen_at": 1, field: 1,
                   "size": {"$bsonSize": "$$ROOT"}}
    pipeline = [{"$match": {field: {"$in": statuses}}}, {"$project": keep_fields}]
    ids, size = [], 0
    for doc in coll.aggregate(pipeline):
        if doc.get(field) in now_statuses or first_seen(coll, doc, time_fields, now, apply) < cutoff:
            ids.append(doc["_id"])
            size += doc["size"]
    print(f"  {name}: {len(ids)} unapproved docs = {mb(size)} MB")
    if apply and ids:
        delete_ids(coll, ids)


def clean_audits(db, now, apply):
    cutoff = now - timedelta(hours=HOURS)
    rows = list(db.product_audits.aggregate([
        {"$project": {"store": 1, "updated_at": 1, "stale": 1, "size": {"$bsonSize": "$$ROOT"}}}
    ]))
    by_store = defaultdict(list)
    for r in rows:
        by_store[str(r.get("store"))].append(r)
    ids, size = [], 0
    for items in by_store.values():
        items.sort(key=lambda x: x.get("updated_at") or datetime.min, reverse=True)
        for item in items[KEEP_AUDITS:]:
            updated = item.get("updated_at") or datetime.min
            if item.get("stale") is True and updated < cutoff:
                ids.append(item["_id"])
                size += item["size"]
    print(f"  product_audits: {len(ids)} old stale audits = {mb(size)} MB")
    if apply and ids:
        delete_ids(db.product_audits, ids)


def run_cleanup(apply=False):
    db = get_db()
    now = utc_now()
    print("\nAuto cleanup:", "APPLY (deleting)" if apply else "DRY RUN (nothing is deleted)")
    before = db.command("dbstats")["dataSize"]
    clean_images(db, now, apply)
    for rule in STATUS_RULES:
        clean_status_rule(db, rule, now, apply)
    clean_audits(db, now, apply)
    after = db.command("dbstats")["dataSize"]
    print(f"  Logical data size: {mb(before)} MB -> {mb(after)} MB")


async def _loop(interval_seconds):
    await asyncio.sleep(60)
    while True:
        try:
            await asyncio.to_thread(run_cleanup, True)
        except Exception as error:
            print("Auto cleanup failed:", error)
        await asyncio.sleep(interval_seconds)


def start_auto_cleanup(interval_seconds=3600):
    if os.getenv("AUTO_CLEANUP", "true").lower() in ("0", "false", "no", "off"):
        return None
    return asyncio.create_task(_loop(interval_seconds))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="really delete (default is dry run)")
    run_cleanup(parser.parse_args().apply)
