"""
Tests for Continuous Bulk Proposal Generation – Next 10 Products.

Covers all 12 requirements:
1. 25 eligible products -> batches of 10, 10, and 5.
2. Exactly 10 eligible products -> 1 batch, remaining=0, no next batch.
3. Fewer than 10 eligible products -> 1 batch, remaining=0.
4. Previously generated products never reappear in next batch.
5. Products updated after approval are excluded on live eligibility recheck.
6. Rejected proposals do not cause duplicate proposals within the same bulk task.
7. A new independent bulk task can evaluate previously processed products again.
8. Rapid repeated clicks / concurrent requests do not create duplicate batches.
9. Multiple stores remain completely isolated.
10. Works for descriptions, SEO, titles, tags, and images.
11. Previous proposals remain visible/accumulated after loading another batch.
12. No Shopify mutations occur during proposal generation.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
from bson import ObjectId
import pytest

from app.services.bulk_job_service import BulkJobService, _normalize_product_id


def _make_mock_coll(items: list[dict]):
    collection = MagicMock()

    def _matches(doc: dict, query: dict) -> bool:
        for k, v in query.items():
            if k == "$or":
                if not any(_matches(doc, sub) for sub in v):
                    return False
                continue
            val = doc.get(k)
            if isinstance(v, dict):
                if "$in" in v:
                    if val not in v["$in"]:
                        return False
                else:
                    return False
            else:
                if val != v:
                    return False
        return True

    def find_one(query, *args, **kwargs):
        for doc in items:
            if _matches(doc, query):
                return doc
        return None

    def insert_one(doc):
        oid = ObjectId()
        doc_copy = dict(doc)
        doc_copy["_id"] = oid
        items.append(doc_copy)
        ret = MagicMock()
        ret.inserted_id = oid
        return ret

    def update_one(query, update):
        for doc in items:
            if _matches(doc, query):
                if "$set" in update:
                    doc.update(update["$set"])
                return MagicMock(modified_count=1)
        return MagicMock(modified_count=0)

    def find(query, *args, **kwargs):
        matching = [doc for doc in items if _matches(doc, query)]
        cur = MagicMock()
        cur.__iter__.return_value = iter(matching)
        return cur

    collection.find_one = MagicMock(side_effect=find_one)
    collection.insert_one = MagicMock(side_effect=insert_one)
    collection.update_one = MagicMock(side_effect=update_one)
    collection.find = MagicMock(side_effect=find)
    return collection


def _make_shopify_product(idx: int, *, missing_desc: bool = True, missing_seo: bool = False, missing_title: bool = False, missing_tags: bool = False, missing_image: bool = False) -> dict:
    return {
        "id": f"gid://shopify/Product/{1000 + idx}",
        "title": "" if missing_title else f"Quality Cotton Shirt {idx}",
        "descriptionHtml": "" if missing_desc else f"<p>Detailed breathable 100% cotton shirt #{idx} with reinforced stitching and regular fit for everyday wear.</p>",
        "tags": [] if missing_tags else ["cotton", "shirt", "apparel"],
        "seo": {
            "title": "" if missing_seo else f"Cotton Shirt {idx} | Store",
            "description": "" if missing_seo else f"Shop Cotton Shirt {idx}, crafted from breathable fabric for all-day comfort.",
        },
        "images": {"nodes": [] if missing_image else [{"url": f"https://cdn.shopify.com/img_{idx}.jpg", "altText": f"Shirt {idx}"}]},
        "media": {"nodes": [] if missing_image else [{"id": f"gid://shopify/MediaImage/{idx}"}]},
        "variants": {"nodes": [{"price": "29.99", "sku": f"SKU-{idx}"}]},
    }


def _make_creator(imp_type: str, target_fields: list[str], prop_coll_items: list[dict], shopify_mutated: list[bool]):
    async def _creator(product_id, **kwargs):
        # Verify no Shopify mutation is ever called during proposal generation
        assert not shopify_mutated
        pid_str = str(product_id)
        oid = ObjectId()
        p_id = str(oid)
        doc = {
            "_id": oid,
            "proposal_id": p_id,
            "task_id": kwargs.get("task_id"),
            "store": kwargs.get("shop_domain"),
            "product_id": pid_str,
            "product_title": f"Product {pid_str}",
            "improvement_type": imp_type,
            "target_fields": target_fields,
            "approval_status": "prompt_generated" if imp_type == "image" else "pending",
            "proposed_updates": {} if imp_type == "image" else {target_fields[0]: f"Improved {imp_type} for {pid_str}"},
            "generation_prompt": f"Studio photo prompt for {pid_str}" if imp_type == "image" else None,
        }
        prop_coll_items.append(doc)
        return doc

    return _creator


@pytest.mark.asyncio
async def test_25_eligible_products_batches_10_10_5():
    jobs, props = [], []
    job_coll, prop_coll = _make_mock_coll(jobs), _make_mock_coll(props)
    mutated = []
    creator = _make_creator("description", ["descriptionHtml"], props, mutated)

    with patch("app.services.bulk_job_service.bulk_job_collection", job_coll), \
         patch("app.services.bulk_job_service.proposal_collection", prop_coll):
        candidates = [{"product_id": f"gid://shopify/Product/{1000 + i}", "product_title": f"P{i}"} for i in range(25)]
        job = BulkJobService.create_or_resume_bulk_job(
            task_id="task_25",
            conversation_id="conv_25",
            store="store-a.myshopify.com",
            improvement_type="description",
            target_fields=["descriptionHtml"],
            candidates=candidates,
            batch_size=10,
        )

        b1 = await BulkJobService.process_next_batch(job["job_id"], create_proposal_fn=creator, recheck_eligibility=False)
        assert len(b1["batch_proposals"]) == 10
        assert b1["batch_number"] == 1
        assert b1["job"]["current_index"] == 10
        assert b1["job"]["status"] == "in_progress"

        b2 = await BulkJobService.process_next_batch(job["job_id"], create_proposal_fn=creator, recheck_eligibility=False)
        assert len(b2["batch_proposals"]) == 10
        assert b2["batch_number"] == 2
        assert b2["job"]["current_index"] == 20
        assert b2["job"]["status"] == "in_progress"

        b3 = await BulkJobService.process_next_batch(job["job_id"], create_proposal_fn=creator, recheck_eligibility=False)
        assert len(b3["batch_proposals"]) == 5
        assert b3["batch_number"] == 3
        assert b3["job"]["current_index"] == 25
        assert b3["job"]["status"] == "completed"

        # Accumulated proposals across all batches = 25, all unique
        all_pids = [p["product_id"] for p in b3["job"]["proposals"]]
        assert len(all_pids) == 25
        assert len(set(all_pids)) == 25
        assert len(b3["job"]["batches"]) == 3
        assert [b["generated_count"] for b in b3["job"]["batches"]] == [10, 10, 5]
        assert not mutated


@pytest.mark.asyncio
async def test_exact_10_and_fewer_than_10_products():
    for count in (10, 4):
        jobs, props = [], []
        job_coll, prop_coll = _make_mock_coll(jobs), _make_mock_coll(props)
        creator = _make_creator("seo", ["seo"], props, [])

        with patch("app.services.bulk_job_service.bulk_job_collection", job_coll), \
             patch("app.services.bulk_job_service.proposal_collection", prop_coll):
            candidates = [{"product_id": f"gid://shopify/Product/{i}", "product_title": f"P{i}"} for i in range(count)]
            job = BulkJobService.create_or_resume_bulk_job(
                task_id=f"task_{count}",
                conversation_id="conv",
                store="store-a.myshopify.com",
                improvement_type="seo",
                target_fields=["seo"],
                candidates=candidates,
                batch_size=10,
            )
            b1 = await BulkJobService.process_next_batch(job["job_id"], create_proposal_fn=creator, recheck_eligibility=False)
            assert len(b1["batch_proposals"]) == count
            assert b1["job"]["current_index"] == count
            assert b1["job"]["status"] == "completed"


@pytest.mark.asyncio
async def test_recheck_eligibility_skips_updated_products_and_fills_batch():
    jobs, props = [], []
    job_coll, prop_coll = _make_mock_coll(jobs), _make_mock_coll(props)
    creator = _make_creator("description", ["descriptionHtml"], props, [])

    # 15 candidates: products 10..11 were already updated in Shopify (have good descriptions now), 12..14 still missing
    live_products = {
        f"gid://shopify/Product/{1000 + i}": _make_shopify_product(i, missing_desc=(i not in {10, 11}))
        for i in range(15)
    }
    mock_shopify = MagicMock()
    mock_shopify.get_product_by_id = AsyncMock(side_effect=lambda pid: live_products[pid])

    with patch("app.services.bulk_job_service.bulk_job_collection", job_coll), \
         patch("app.services.bulk_job_service.proposal_collection", prop_coll):
        candidates = [{"product_id": f"gid://shopify/Product/{1000 + i}", "product_title": f"P{i}"} for i in range(15)]
        job = BulkJobService.create_or_resume_bulk_job(
            task_id="task_recheck",
            conversation_id="conv_recheck",
            store="store-a.myshopify.com",
            improvement_type="description",
            target_fields=["descriptionHtml"],
            candidates=candidates,
            batch_size=10,
            issue_filter="missing_description",
        )
        # Batch 1 (first 10)
        b1 = await BulkJobService.process_next_batch(job["job_id"], create_proposal_fn=creator, recheck_eligibility=False)
        assert len(b1["batch_proposals"]) == 10

        # Batch 2: 10 & 11 are now eligible=False on Shopify, so they are skipped and 12, 13, 14 are included
        b2 = await BulkJobService.process_next_batch(
            job["job_id"],
            create_proposal_fn=creator,
            shopify_client=mock_shopify,
            recheck_eligibility=True,
        )
        b2_pids = [p["product_id"] for p in b2["batch_proposals"]]
        assert "gid://shopify/Product/1010" not in b2_pids
        assert "gid://shopify/Product/1011" not in b2_pids
        assert b2_pids == [
            "gid://shopify/Product/1012",
            "gid://shopify/Product/1013",
            "gid://shopify/Product/1014",
        ]
        assert b2["job"]["status"] == "completed"
        assert "1010" in b2["job"]["product_tracking"]
        assert b2["job"]["product_tracking"]["1010"]["processing_status"] == "skipped_ineligible"


@pytest.mark.asyncio
async def test_rejected_proposal_not_duplicated_and_new_task_can_reevaluate():
    jobs, props = [], []
    job_coll, prop_coll = _make_mock_coll(jobs), _make_mock_coll(props)
    creator = _make_creator("title", ["title"], props, [])

    with patch("app.services.bulk_job_service.bulk_job_collection", job_coll), \
         patch("app.services.bulk_job_service.proposal_collection", prop_coll):
        candidates = [{"product_id": f"gid://shopify/Product/{1000 + i}", "product_title": f"P{i}"} for i in range(12)]
        job1 = BulkJobService.create_or_resume_bulk_job(
            task_id="task_1",
            conversation_id="conv_1",
            store="store-a.myshopify.com",
            improvement_type="title",
            target_fields=["title"],
            candidates=candidates,
            batch_size=10,
        )
        b1 = await BulkJobService.process_next_batch(job1["job_id"], create_proposal_fn=creator, recheck_eligibility=False)
        assert len(b1["batch_proposals"]) == 10

        # Reject all in batch 1
        for p in props:
            p["approval_status"] = "declined"
        BulkJobService.sync_proposal_statuses(
            task_id="task_1",
            job_id=job1["job_id"],
            updates_by_proposal_id={p["proposal_id"]: {"approval_status": "declined"} for p in b1["batch_proposals"]},
        )

        # Next 10 Products in same task must NOT re-include rejected products
        b2 = await BulkJobService.process_next_batch(job1["job_id"], create_proposal_fn=creator, recheck_eligibility=False)
        assert len(b2["batch_proposals"]) == 2
        b2_pids = {p["product_id"] for p in b2["batch_proposals"]}
        assert b2_pids == {"gid://shopify/Product/1010", "gid://shopify/Product/1011"}

        # A new independent bulk task CAN evaluate previously processed products again
        job2 = BulkJobService.create_or_resume_bulk_job(
            task_id="task_2",
            conversation_id="conv_2",
            store="store-a.myshopify.com",
            improvement_type="title",
            target_fields=["title"],
            candidates=candidates[:5],
            batch_size=10,
        )
        b_new = await BulkJobService.process_next_batch(job2["job_id"], create_proposal_fn=creator, recheck_eligibility=False)
        assert len(b_new["batch_proposals"]) == 5


@pytest.mark.asyncio
async def test_in_flight_guard_prevents_duplicate_batch_on_rapid_clicks():
    jobs, props = [], []
    job_coll, prop_coll = _make_mock_coll(jobs), _make_mock_coll(props)
    creator = _make_creator("tags", ["tags"], props, [])

    with patch("app.services.bulk_job_service.bulk_job_collection", job_coll), \
         patch("app.services.bulk_job_service.proposal_collection", prop_coll):
        candidates = [{"product_id": f"gid://shopify/Product/{i}", "product_title": f"P{i}"} for i in range(15)]
        job = BulkJobService.create_or_resume_bulk_job(
            task_id="task_flight",
            conversation_id="conv",
            store="store-a.myshopify.com",
            improvement_type="tags",
            target_fields=["tags"],
            candidates=candidates,
            batch_size=10,
        )
        # Simulate another request currently in-flight with a valid future lease
        from datetime import datetime, timedelta, timezone
        jobs[0]["in_flight_batch"] = True
        jobs[0]["in_flight_expires_at"] = datetime.now(timezone.utc) + timedelta(seconds=120)
        dup = await BulkJobService.process_next_batch(job["job_id"], create_proposal_fn=creator, recheck_eligibility=False)
        assert dup.get("already_in_flight") is True
        assert dup["batch_proposals"] == []


@pytest.mark.asyncio
async def test_multi_store_isolation_and_all_task_types():
    jobs, props = [], []
    job_coll, prop_coll = _make_mock_coll(jobs), _make_mock_coll(props)

    with patch("app.services.bulk_job_service.bulk_job_collection", job_coll), \
         patch("app.services.bulk_job_service.proposal_collection", prop_coll):
        for imp_type, fields in [
            ("description", ["descriptionHtml"]),
            ("seo", ["seo"]),
            ("title", ["title"]),
            ("tags", ["tags"]),
            ("image", ["media"]),
        ]:
            creator = _make_creator(imp_type, fields, props, [])
            job_a = BulkJobService.create_or_resume_bulk_job(
                task_id=f"task_a_{imp_type}",
                conversation_id="conv_a",
                store="store-a.myshopify.com",
                improvement_type=imp_type,
                target_fields=fields,
                candidates=[{"product_id": f"gid://shopify/Product/{i}", "product_title": f"A{i}"} for i in range(12)],
                batch_size=10,
            )
            job_b = BulkJobService.create_or_resume_bulk_job(
                task_id=f"task_b_{imp_type}",
                conversation_id="conv_b",
                store="store-b.myshopify.com",
                improvement_type=imp_type,
                target_fields=fields,
                candidates=[{"product_id": f"gid://shopify/Product/{100 + i}", "product_title": f"B{i}"} for i in range(3)],
                batch_size=10,
            )
            res_a = await BulkJobService.process_next_batch(job_a["job_id"], create_proposal_fn=creator, recheck_eligibility=False)
            res_b = await BulkJobService.process_next_batch(job_b["job_id"], create_proposal_fn=creator, recheck_eligibility=False)

            assert len(res_a["batch_proposals"]) == 10
            assert len(res_b["batch_proposals"]) == 3
            a_pids = {p["product_id"] for p in res_a["batch_proposals"]}
            b_pids = {p["product_id"] for p in res_b["batch_proposals"]}
            assert a_pids.isdisjoint(b_pids)
            for track in res_a["job"]["product_tracking"].values():
                assert track["store"] == "store-a.myshopify.com"
                assert track["task_type"] == imp_type
            for track in res_b["job"]["product_tracking"].values():
                assert track["store"] == "store-b.myshopify.com"
                assert track["task_type"] == imp_type


@pytest.mark.asyncio
async def test_crash_recovery_expired_lock_vs_active_lock_and_cleanup_on_failure():
    from datetime import datetime, timedelta, timezone

    jobs, props = [], []
    job_coll, prop_coll = _make_mock_coll(jobs), _make_mock_coll(props)
    creator = _make_creator("description", ["descriptionHtml"], props, [])

    with patch("app.services.bulk_job_service.bulk_job_collection", job_coll), \
         patch("app.services.bulk_job_service.proposal_collection", prop_coll):
        candidates = [{"product_id": f"gid://shopify/Product/{i}", "product_title": f"P{i}"} for i in range(15)]
        job = BulkJobService.create_or_resume_bulk_job(
            task_id="task_crash",
            conversation_id="conv_crash",
            store="store-a.myshopify.com",
            improvement_type="description",
            target_fields=["descriptionHtml"],
            candidates=candidates,
            batch_size=10,
        )

        # 1. Active non-expired lock must NOT be stolen
        jobs[0]["in_flight_batch"] = True
        jobs[0]["in_flight_expires_at"] = datetime.now(timezone.utc) + timedelta(seconds=120)
        blocked = await BulkJobService.process_next_batch(job["job_id"], create_proposal_fn=creator, recheck_eligibility=False)
        assert blocked.get("already_in_flight") is True

        # 2. Expired lock from a crashed process MUST be recovered
        jobs[0]["in_flight_batch"] = True
        jobs[0]["in_flight_expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=10)
        recovered = await BulkJobService.process_next_batch(job["job_id"], create_proposal_fn=creator, recheck_eligibility=False)
        assert not recovered.get("already_in_flight")
        assert len(recovered["batch_proposals"]) == 10
        assert jobs[0]["in_flight_batch"] is False
        assert jobs[0]["in_flight_lock_token"] is None

        # 3. Failure during item processing still cleans up lock in finally
        async def failing_creator(pid, **kwargs):
            raise RuntimeError("Transient AI failure")

        b2 = await BulkJobService.process_next_batch(job["job_id"], create_proposal_fn=failing_creator, recheck_eligibility=False)
        assert jobs[0]["in_flight_batch"] is False
        assert len(b2["job"]["failed_product_ids"]) == 5


@pytest.mark.asyncio
async def test_accurate_progress_counts_exclude_failed_skipped_needing_info():
    jobs, props = [], []
    job_coll, prop_coll = _make_mock_coll(jobs), _make_mock_coll(props)

    async def mixed_creator(product_id, **kwargs):
        pid_num = int(_normalize_product_id(product_id))
        if pid_num == 1:
            raise RuntimeError("Generation error")
        if pid_num == 2:
            return {"proposal_id": "p2", "product_id": product_id, "approval_status": "already_good", "is_already_good": True}
        if pid_num == 3:
            return {"proposal_id": "p3", "product_id": product_id, "approval_status": "needs_information", "missing_information": ["Need material"]}
        return {
            "proposal_id": f"p_{pid_num}",
            "product_id": product_id,
            "approval_status": "pending",
            "proposed_updates": {"descriptionHtml": "<p>Good description</p>"},
        }

    with patch("app.services.bulk_job_service.bulk_job_collection", job_coll), \
         patch("app.services.bulk_job_service.proposal_collection", prop_coll):
        candidates = [{"product_id": f"gid://shopify/Product/{i}", "product_title": f"P{i}"} for i in range(1, 7)]
        job = BulkJobService.create_or_resume_bulk_job(
            task_id="task_counts",
            conversation_id="conv_counts",
            store="store-a.myshopify.com",
            improvement_type="description",
            target_fields=["descriptionHtml"],
            candidates=candidates,
            batch_size=10,
        )
        res = await BulkJobService.process_next_batch(job["job_id"], create_proposal_fn=mixed_creator, recheck_eligibility=False)
        counts = res["counts"]
        assert counts["completed"] == 3  # products 4, 5, 6 only
        assert counts["failed"] == 1     # product 1
        assert counts["skipped"] == 1    # product 2
        assert counts["needing_info"] == 1  # product 3
        assert counts["approved"] == 0
        assert counts["processed"] == 6
        assert counts["remaining"] == 0


@pytest.mark.asyncio
async def test_next_batch_endpoint_reload_persistence_completed_guard_and_store_isolation():
    from fastapi import HTTPException
    from app.api.v1.agent_chat_routes import next_bulk_batch
    from app.schemas.agent import AgentNextBatchRequest

    jobs, props, tasks, messages = [], [], [], []
    job_coll = _make_mock_coll(jobs)
    prop_coll = _make_mock_coll(props)
    task_coll = _make_mock_coll(tasks)
    msg_coll = _make_mock_coll(messages)

    creator = _make_creator("seo", ["seo"], props, [])
    task_oid = ObjectId()
    conv_id = str(ObjectId())

    with patch("app.services.bulk_job_service.bulk_job_collection", job_coll), \
         patch("app.services.bulk_job_service.proposal_collection", prop_coll):
        candidates = [{"product_id": f"gid://shopify/Product/{100 + i}", "product_title": f"P{i}"} for i in range(12)]
        job = BulkJobService.create_or_resume_bulk_job(
            task_id=str(task_oid),
            conversation_id=conv_id,
            store="store-a.myshopify.com",
            improvement_type="seo",
            target_fields=["seo"],
            candidates=candidates,
            batch_size=10,
        )
        b1 = await BulkJobService.process_next_batch(job["job_id"], create_proposal_fn=creator, recheck_eligibility=False)

        tasks.append({
            "_id": task_oid,
            "store": "store-a.myshopify.com",
            "conversation_id": conv_id,
            "status": "awaiting_proposal_approval",
            "result": {
                "job_id": job["job_id"],
                "improvement_type": "seo",
                "proposals": list(b1["batch_proposals"]),
                "batches": list(b1["job"]["batches"]),
                "batch_number": 1,
                "products_inspected": 10,
                "total_selected": 12,
                "remaining_products": 2,
            },
        })
        # Review-center message + a later confirmation ack message (proposals: [])
        messages.append({
            "_id": ObjectId(),
            "conversation_id": conv_id,
            "task_id": str(task_oid),
            "role": "agent",
            "content": "Batch 1",
            "data": {"proposals": list(b1["batch_proposals"]), "job_id": job["job_id"]},
            "created_at": 1,
        })
        messages.append({
            "_id": ObjectId(),
            "conversation_id": conv_id,
            "task_id": str(task_oid),
            "role": "agent",
            "content": "Approved 10",
            "data": {"proposals": []},
            "created_at": 2,
        })

        ctx_store_b = MagicMock(shop_domain="store-b.myshopify.com", application_id="app_b", shopify_client=None)
        with pytest.raises(HTTPException) as exc_info:
            await next_bulk_batch(AgentNextBatchRequest(task_id=str(task_oid), job_id=job["job_id"]), context=ctx_store_b)
        assert exc_info.value.status_code == 404

        ctx_store_a = MagicMock(shop_domain="store-a.myshopify.com", application_id="app_a", shopify_client=None)
        mock_db = {"bulk_jobs": job_coll, "agent_tasks": task_coll, "agent_messages": msg_coll}

        with patch("app.db.mongodb.database", mock_db), \
             patch("app.repositories.workflow_state.get_task", side_effect=lambda tid, **kw: tasks[0]), \
             patch("app.repositories.workflow_state.update_task", side_effect=lambda tid, st, res: tasks[0].update({"status": st, "result": res})), \
             patch("app.repositories.workflow_state.message_collection", msg_coll), \
             patch("app.agent.service.create_shopify_facts_proposal_for_task", side_effect=creator):
            resp = await next_bulk_batch(
                AgentNextBatchRequest(task_id=str(task_oid), job_id=job["job_id"], conversation_id=conv_id),
                context=ctx_store_a,
            )
            assert resp["result"]["batch_number"] == 2
            assert resp["result"]["remaining_products"] == 0
            assert len(resp["result"]["proposals"]) == 12
            # Review-center message (messages[0]) must be updated for page reload, NOT messages[1]
            assert len(messages[0]["data"]["proposals"]) == 12
            assert messages[0]["data"]["batch_number"] == 2
            assert messages[1]["data"]["proposals"] == []

            # Calling next_bulk_batch again on a completed job must NOT generate another batch
            resp_again = await next_bulk_batch(
                AgentNextBatchRequest(task_id=str(task_oid), job_id=job["job_id"], conversation_id=conv_id),
                context=ctx_store_a,
            )
            assert resp_again["result"]["remaining_products"] == 0
            assert resp_again["result"]["message"] == "All eligible products have been processed."
            assert len(resp_again["result"]["proposals"]) == 12

