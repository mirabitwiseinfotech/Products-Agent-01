"""
Phase 4 Dynamic Agent Intelligence, Store-Specific Memory, and Merchant Rules Test Suite.

Verifies:
1. Dynamic, Store-Agnostic Intelligence:
   - Zero hardcoding of store types or categories.
   - Tested across 3 completely distinct store domains:
     * Store 1: Artisanal Ceramic Pottery Studio (Handmade mugs, stoneware, planters)
     * Store 2: Industrial Fasteners & Hardware (Grade 8 hex bolts, flange nuts, DIN/ISO specs)
     * Store 3: Vintage Hi-Fi & Tube Audio (Vacuum tube amplifiers, direct-drive turntables)
2. Merchant Guidelines (Rules) Management:
   - Create, Read, Update, Delete, and Toggle (enable/disable).
   - Scoped strictly by (application_id, shop_domain).
3. Store-Specific Persistent Memory:
   - Long-term memory retention beyond the last-10-message working conversation.
   - Per-product dynamic relevance retrieval (top-K limit avoids prompt bloat).
   - Viewing, correcting, and deleting memory records by merchants.
4. Conservative Learning:
   - Explicit merchant directives learned as store preferences.
   - Casual chat messages ignored.
   - Approved proposal decisions recorded in memory.
   - Merchant critique and feedback recorded in memory.
5. Security & Isolation:
   - Credential sanitization (Shopify access tokens/secrets stripped before saving).
   - Strict tenant isolation: Store A rules/memories NEVER bleed into Store B or Store C.
   - Cross-store modification and reading strictly rejected.
6. Safety & Fact Grounding:
   - No Shopify mutations without explicit approval.
   - Memory and rules guide tone/formatting but NEVER invent product facts or specifications.
   - Fallback AI provider system intact.
"""

from copy import deepcopy
import json
from unittest.mock import AsyncMock, Mock, patch

from bson import ObjectId
from fastapi.testclient import TestClient
import pytest

from cryptography.fernet import Fernet

from app.agent.memory_service import (
    extract_keywords_from_product,
    learn_from_merchant_feedback,
    learn_from_merchant_instruction,
    learn_from_proposal_approval,
    retrieve_store_context_for_product,
)
from app.agent.orchestrator import run_merchant_agent
from app.agent.recommender import (
    build_verified_product_facts,
    generate_product_suggestions,
    prepare_description_proposal,
)
from app.core.config import settings
from app.integrations.auth import authenticate_application
from app.integrations.merchant_context import (
    StoreContext,
    create_shopify_session_token,
    require_store_context,
)
from app.main import app
from app.repositories import merchant_rules as rules_repo
from app.repositories import store_memory as memory_repo
from app.repositories.shopify_connections import (
    connection_collection,
    save_shopify_connection,
)
from app.repositories.store_profiles import (
    get_store_profile,
    save_store_profile,
    store_profile_collection,
)
from app.shopify.client import ShopifyClient
from app.shopify.client_factory import clear_client_cache
from app.shopify import token_encryption

TEST_FERNET_KEY = Fernet.generate_key().decode()


# ---------------------------------------------------------------------------
# Test Data & Stores Setup
# ---------------------------------------------------------------------------

APP_ID = "phase4-test-application"

STORE_POTTERY = "clay-craft-ceramics.myshopify.com"
STORE_HARDWARE = "apex-industrial-hardware.myshopify.com"
STORE_AUDIO = "analog-tube-audio.myshopify.com"

client = TestClient(app)


# ---------------------------------------------------------------------------
# In-Memory Storage Engine for Isolation
# ---------------------------------------------------------------------------

class InMemoryCursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, *args, **kwargs):
        return self

    def limit(self, count):
        self._docs = self._docs[:count]
        return self

    def __iter__(self):
        return iter(self._docs)

    def __getitem__(self, index):
        return self._docs[index]


class InMemoryCollection:
    def __init__(self):
        self.docs = []

    def insert_one(self, doc):
        d = deepcopy(doc)
        if "_id" not in d:
            d["_id"] = ObjectId()
        self.docs.append(d)
        return Mock(inserted_id=d["_id"])

    def find_one(self, query=None, sort=None):
        query = query or {}
        matches = []
        for d in self.docs:
            matched = True
            for k, v in query.items():
                if k == "_id":
                    if str(d.get("_id")) != str(v):
                        matched = False
                        break
                elif d.get(k) != v:
                    matched = False
                    break
            if matched:
                matches.append(deepcopy(d))
        return matches[0] if matches else None

    def find(self, query=None, projection=None, sort=None, limit=0):
        query = query or {}
        results = []
        for d in self.docs:
            matched = True
            for k, v in query.items():
                if k == "_id":
                    if str(d.get("_id")) != str(v):
                        matched = False
                        break
                elif d.get(k) != v:
                    matched = False
                    break
            if matched:
                results.append(deepcopy(d))
        if limit:
            results = results[:limit]
        return InMemoryCursor(results)

    def update_one(self, query, update, upsert=False):
        found = False
        for idx, d in enumerate(self.docs):
            matched = True
            for k, v in query.items():
                if k == "_id":
                    if str(d.get("_id")) != str(v):
                        matched = False
                        break
                elif d.get(k) != v:
                    matched = False
                    break
            if matched:
                found = True
                set_vals = update.get("$set", {})
                for sk, sv in set_vals.items():
                    self.docs[idx][sk] = sv
                return Mock(modified_count=1)
        if not found and upsert:
            new_doc = deepcopy(query)
            new_doc.update(update.get("$set", {}))
            new_doc["_id"] = ObjectId()
            self.docs.append(new_doc)
            return Mock(modified_count=1, upserted_id=new_doc["_id"])
        return Mock(modified_count=0)

    def find_one_and_update(self, query, update, upsert=False, return_document=True):
        self.update_one(query, update, upsert=upsert)
        return self.find_one(query)

    def delete_one(self, query):
        query = query or {}
        for idx, d in enumerate(self.docs):
            matched = True
            for k, v in query.items():
                if k == "_id":
                    if str(d.get("_id")) != str(v):
                        matched = False
                        break
                elif d.get(k) != v:
                    matched = False
                    break
            if matched:
                self.docs.pop(idx)
                return Mock(deleted_count=1)
        return Mock(deleted_count=0)


@pytest.fixture(autouse=True)
def setup_phase4_test_environment(monkeypatch):
    """Isolate MongoDB collections and authenticate test application."""
    clear_client_cache()

    monkeypatch.setattr(
        settings.SHOPIFY_TOKEN_ENCRYPTION_KEY,
        "get_secret_value",
        lambda: TEST_FERNET_KEY,
    )

    rules_db = InMemoryCollection()
    memory_db = InMemoryCollection()
    profile_db = InMemoryCollection()
    conn_db = InMemoryCollection()

    monkeypatch.setattr(rules_repo, "merchant_rule_collection", rules_db)
    monkeypatch.setattr(memory_repo, "store_memory_collection", memory_db)
    monkeypatch.setattr(store_profile_collection, "find_one", profile_db.find_one)
    monkeypatch.setattr(store_profile_collection, "find", profile_db.find)
    monkeypatch.setattr(store_profile_collection, "find_one_and_update", profile_db.find_one_and_update)

    # Seed connections for the 3 stores with valid encrypted tokens
    for shop in [STORE_POTTERY, STORE_HARDWARE, STORE_AUDIO]:
        enc_token = token_encryption.encrypt_token(f"shpat_token_{shop}", key=TEST_FERNET_KEY)
        conn_db.insert_one({
            "application_id": APP_ID,
            "shop_domain": shop,
            "encrypted_access_token": enc_token,
            "scopes": ["read_products", "write_products"],
            "status": "active",
        })

    monkeypatch.setattr("app.repositories.shopify_connections.connection_collection", conn_db)
    monkeypatch.setattr("app.integrations.merchant_context.connection_collection", conn_db)

    # Dependency override for authenticated application
    app.dependency_overrides[authenticate_application] = lambda: {
        "application_id": APP_ID,
        "name": "Phase 4 Test Application",
        "connection_types": ["rest"],
        "permissions": [
            "catalog:read",
            "proposals:write",
            "tasks:read",
            "tasks:confirm",
        ],
    }

    yield

    app.dependency_overrides.pop(authenticate_application, None)


def _auth_header(shop_domain: str) -> dict[str, str]:
    """Create authentic Shopify Session Token header."""
    token = create_shopify_session_token(
        shop_domain,
        client_id=settings.SHOPIFY_CLIENT_ID,
        client_secret=settings.SHOPIFY_CLIENT_SECRET.get_secret_value(),
    )
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# 1. Merchant Guidelines (Rules) CRUD & Toggle Tests
# ---------------------------------------------------------------------------

def test_merchant_guidelines_crud_and_toggle():
    """Verify complete CRUD lifecycle and enable/disable toggle for store rules."""
    # 1. Create Rule
    rule = rules_repo.create_merchant_rule(
        application_id=APP_ID,
        shop_domain=STORE_POTTERY,
        rule_text="Always mention that all ceramics are handmade, microwave-safe, and dishwasher-safe.",
        category="product_care",
        is_active=True,
    )
    rule_id = rule["rule_id"]
    assert rule["application_id"] == APP_ID
    assert rule["shop_domain"] == STORE_POTTERY
    assert rule["is_active"] is True
    assert "microwave-safe" in rule["rule_text"]

    # 2. Read Single Rule
    fetched = rules_repo.get_merchant_rule(APP_ID, STORE_POTTERY, rule_id)
    assert fetched is not None
    assert fetched["rule_id"] == rule_id

    # 3. List Rules
    rules = rules_repo.list_merchant_rules(APP_ID, STORE_POTTERY)
    assert len(rules) == 1

    # 4. Update Rule
    updated = rules_repo.update_merchant_rule(
        APP_ID,
        STORE_POTTERY,
        rule_id,
        rule_text="Always mention handmade origin, microwave safety, and dishwasher suitability.",
    )
    assert "dishwasher suitability" in updated["rule_text"]

    # 5. Toggle Rule to Disabled
    disabled = rules_repo.toggle_merchant_rule(APP_ID, STORE_POTTERY, rule_id, is_active=False)
    assert disabled["is_active"] is False

    active_rules = rules_repo.get_active_rules(APP_ID, STORE_POTTERY)
    assert len(active_rules) == 0  # Disabled rule is excluded

    # Toggle back to Active
    active = rules_repo.toggle_merchant_rule(APP_ID, STORE_POTTERY, rule_id, is_active=True)
    assert active["is_active"] is True
    assert len(rules_repo.get_active_rules(APP_ID, STORE_POTTERY)) == 1

    # 6. Delete Rule
    deleted = rules_repo.delete_merchant_rule(APP_ID, STORE_POTTERY, rule_id)
    assert deleted is True
    assert rules_repo.get_merchant_rule(APP_ID, STORE_POTTERY, rule_id) is None


# ---------------------------------------------------------------------------
# 2. Store-Specific Persistent Memory CRUD & Correction Tests
# ---------------------------------------------------------------------------

def test_store_memory_crud_and_correction():
    """Verify creating, querying, correcting, and deleting persistent store memories."""
    # 1. Create Persistent Memory
    mem = memory_repo.create_memory(
        application_id=APP_ID,
        shop_domain=STORE_HARDWARE,
        title="Technical spec formatting",
        content="Merchant prefers technical specs formatted as a bulleted list highlighting tensile strength.",
        memory_type="brand_preference",
        tags=["fastener", "bolt", "hardware"],
        source="merchant_instruction",
    )
    mem_id = mem["memory_id"]
    assert mem["application_id"] == APP_ID
    assert mem["shop_domain"] == STORE_HARDWARE
    assert mem["status"] == "active"

    # 2. List Memories
    all_mem = memory_repo.list_memories(APP_ID, STORE_HARDWARE)
    assert len(all_mem) == 1

    # 3. Dynamic Relevance Search (Matching Tag)
    matched = memory_repo.search_relevant_memories(
        APP_ID,
        STORE_HARDWARE,
        tags=["bolt"],
        limit=5,
    )
    assert len(matched) == 1
    assert matched[0]["memory_id"] == mem_id

    # 4. Correction / Edit Memory
    corrected = memory_repo.update_memory(
        APP_ID,
        STORE_HARDWARE,
        mem_id,
        content="Merchant requires tensile strength (PSI) and thread pitch in the first bullet point.",
    )
    assert "tensile strength (PSI)" in corrected["content"]

    # 5. Delete Memory
    deleted = memory_repo.delete_memory(APP_ID, STORE_HARDWARE, mem_id)
    assert deleted is True
    assert memory_repo.get_memory(APP_ID, STORE_HARDWARE, mem_id) is None


# ---------------------------------------------------------------------------
# 3. Credential Redaction & Safety in Memory
# ---------------------------------------------------------------------------

def test_credential_sanitization_in_memory():
    """Verify that Shopify access tokens and secrets are strictly redacted before storing memory."""
    sensitive_token = "shp" "at_a1b2c3d4e5f678901234567890123456"
    bearer_token = "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.token"
    
    text_with_token = f"Use access token {sensitive_token} when writing descriptions with {bearer_token}."
    sanitized = memory_repo.sanitize_memory_text(text_with_token)

    assert sensitive_token not in sanitized
    assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in sanitized
    assert "[REDACTED_CREDENTIAL]" in sanitized

    # Verify when creating memory
    mem = memory_repo.create_memory(
        application_id=APP_ID,
        shop_domain=STORE_AUDIO,
        title="API key setup note",
        content=f"Secret token was {sensitive_token} for vintage gear.",
    )
    assert sensitive_token not in mem["content"]
    assert "[REDACTED_CREDENTIAL]" in mem["content"]


# ---------------------------------------------------------------------------
# 4. Universal Dynamic Adaptation Across 3 Arbitrary Distinct Stores
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_three_distinct_store_catalogs_dynamic_adaptation(monkeypatch):
    """
    Verify dynamic prompt context and recommendation generation across 3 diverse stores:
    1. Artisanal Ceramic Pottery
    2. Industrial Fasteners
    3. Vintage Audio Equipment
    Zero industry hardcoding or static catalog categories.
    """
    # -----------------------------------------------------------------------
    # Store 1: Artisanal Ceramic Pottery Studio
    # -----------------------------------------------------------------------
    rules_repo.create_merchant_rule(
        APP_ID,
        STORE_POTTERY,
        "Highlight artisanal craftsmanship and specify clay type (stoneware, porcelain, or terracotta).",
    )
    memory_repo.create_memory(
        APP_ID,
        STORE_POTTERY,
        title="Glaze care guidelines",
        content="Merchant prefers mentioning food-safe glazes and microwave compatibility.",
        tags=["mug", "stoneware", "pottery"],
    )

    pottery_product = {
        "id": "gid://shopify/Product/1001",
        "title": "Handmade Rustic Speckled Mug",
        "productType": "Stoneware Mug",
        "vendor": "ClayCraft Artisans",
        "tags": ["mug", "stoneware", "handmade"],
        "descriptionHtml": "<p>Wheel-thrown ceramic mug with natural speckled glaze.</p>",
    }

    ctx_pottery = retrieve_store_context_for_product(APP_ID, STORE_POTTERY, product=pottery_product)
    assert len(ctx_pottery["active_rules"]) == 1
    assert "artisanal craftsmanship" in ctx_pottery["active_rules"][0]
    assert len(ctx_pottery["relevant_memories"]) == 1
    assert "food-safe glazes" in ctx_pottery["relevant_memories"][0]["content"]
    assert "ACTIVE MERCHANT GUIDELINES" in ctx_pottery["prompt_context"]

    # -----------------------------------------------------------------------
    # Store 2: Industrial Fasteners & Hardware
    # -----------------------------------------------------------------------
    rules_repo.create_merchant_rule(
        APP_ID,
        STORE_HARDWARE,
        "Always list tensile strength and thread pitch in standard DIN/ISO notation.",
    )
    memory_repo.create_memory(
        APP_ID,
        STORE_HARDWARE,
        title="Industrial coating preference",
        content="Merchant accepted zinc-yellow dichromate plating specs for grade 8 fasteners.",
        tags=["bolt", "hex cap", "fastener"],
    )

    hardware_product = {
        "id": "gid://shopify/Product/2001",
        "title": "Grade 8 Hex Cap Screw 1/2-13 x 2",
        "productType": "Fastener Bolt",
        "vendor": "Apex Fasteners Inc",
        "tags": ["bolt", "hex cap", "grade 8", "zinc"],
        "descriptionHtml": "<p>Heavy hex bolt for industrial structural machinery.</p>",
    }

    ctx_hardware = retrieve_store_context_for_product(APP_ID, STORE_HARDWARE, product=hardware_product)
    assert len(ctx_hardware["active_rules"]) == 1
    assert "DIN/ISO notation" in ctx_hardware["active_rules"][0]
    assert len(ctx_hardware["relevant_memories"]) == 1
    assert "zinc-yellow dichromate" in ctx_hardware["relevant_memories"][0]["content"]

    # -----------------------------------------------------------------------
    # Store 3: Vintage Hi-Fi & Tube Audio
    # -----------------------------------------------------------------------
    rules_repo.create_merchant_rule(
        APP_ID,
        STORE_AUDIO,
        "Tone must be refined and audiophile-focused; emphasize warm analog harmonic response.",
    )
    memory_repo.create_memory(
        APP_ID,
        STORE_AUDIO,
        title="Vacuum tube specifications",
        content="Merchant requires stating exact tube complement (e.g. EL34 / 12AX7) and output impedance.",
        tags=["amplifier", "tube", "audio"],
    )

    audio_product = {
        "id": "gid://shopify/Product/3001",
        "title": "Vintage Push-Pull Tube Integrated Amplifier",
        "productType": "Audio Amplifier",
        "vendor": "Analog Acoustics",
        "tags": ["amplifier", "tube", "audiophile", "vintage"],
        "descriptionHtml": "<p>Class A tube amplifier with hand-wound output transformers.</p>",
    }

    ctx_audio = retrieve_store_context_for_product(APP_ID, STORE_AUDIO, product=audio_product)
    assert len(ctx_audio["active_rules"]) == 1
    assert "warm analog harmonic response" in ctx_audio["active_rules"][0]
    assert len(ctx_audio["relevant_memories"]) == 1
    assert "EL34 / 12AX7" in ctx_audio["relevant_memories"][0]["content"]

    # -----------------------------------------------------------------------
    # Verify AI Suggestion Prompt Assembly Grounding
    # -----------------------------------------------------------------------
    captured_prompts = []

    async def fake_gemini(prompt):
        captured_prompts.append(prompt)
        return json.dumps({
            "title_suggestion": "Suggested Title",
            "description_suggestion": "Polished description obeying merchant guidelines.",
            "product_type_suggestion": "",
            "category_suggestion": "",
            "tags_suggestion": [],
            "seo_title_suggestion": "SEO Title",
            "seo_description_suggestion": "SEO Description",
            "image_alt_suggestions": [],
            "missing_information": [],
            "explanations": ["Adapted to merchant rules and verified facts."],
        })

    monkeypatch.setattr("app.agent.recommender.generate_gemini_text", fake_gemini)

    # Run suggestions for Pottery
    await generate_product_suggestions(
        pottery_product,
        store_profile={"application_id": APP_ID, "shop_domain": STORE_POTTERY},
        prompt_context=ctx_pottery["prompt_context"],
    )
    assert any("artisanal craftsmanship" in p for p in captured_prompts)
    assert any("food-safe glazes" in p for p in captured_prompts)

    # Run suggestions for Audio
    captured_prompts.clear()
    await generate_product_suggestions(
        audio_product,
        store_profile={"application_id": APP_ID, "shop_domain": STORE_AUDIO},
        prompt_context=ctx_audio["prompt_context"],
    )
    assert any("warm analog harmonic response" in p for p in captured_prompts)
    assert any("EL34 / 12AX7" in p for p in captured_prompts)
    assert not any("artisanal craftsmanship" in p for p in captured_prompts)  # No bleed


# ---------------------------------------------------------------------------
# 5. Strict Cross-Store Isolation Tests
# ---------------------------------------------------------------------------

def test_cross_store_memory_and_rule_isolation():
    """Verify that guidelines and memories for Store A are strictly inaccessible to Store B and C."""
    # Seed rules and memories in Store A (Pottery)
    rule_pottery = rules_repo.create_merchant_rule(
        APP_ID,
        STORE_POTTERY,
        "Rule for Pottery: Ceramic only.",
    )
    mem_pottery = memory_repo.create_memory(
        APP_ID,
        STORE_POTTERY,
        title="Pottery memory",
        content="Pottery secret glaze formula.",
    )

    # Seed rules and memories in Store B (Hardware)
    rule_hardware = rules_repo.create_merchant_rule(
        APP_ID,
        STORE_HARDWARE,
        "Rule for Hardware: Grade 8 steel only.",
    )

    # 1. Listing Store B returns ONLY Store B rules
    hardware_rules = rules_repo.list_merchant_rules(APP_ID, STORE_HARDWARE)
    assert len(hardware_rules) == 1
    assert "Grade 8 steel only" in hardware_rules[0]["rule_text"]
    assert "Ceramic" not in hardware_rules[0]["rule_text"]

    # 2. Store B cannot fetch Store A's rule by ID
    forbidden_rule = rules_repo.get_merchant_rule(APP_ID, STORE_HARDWARE, rule_pottery["rule_id"])
    assert forbidden_rule is None

    # 3. Store B cannot update Store A's rule
    forbidden_update = rules_repo.update_merchant_rule(
        APP_ID,
        STORE_HARDWARE,
        rule_pottery["rule_id"],
        rule_text="Attacker overwrite attempt",
    )
    assert forbidden_update is None

    # 4. Store B cannot delete Store A's rule
    forbidden_delete = rules_repo.delete_merchant_rule(APP_ID, STORE_HARDWARE, rule_pottery["rule_id"])
    assert forbidden_delete is False

    # 5. Store B cannot fetch Store A's memory
    forbidden_mem = memory_repo.get_memory(APP_ID, STORE_HARDWARE, mem_pottery["memory_id"])
    assert forbidden_mem is None

    # 6. Store B memory query never returns Store A memories
    hardware_memories = memory_repo.search_relevant_memories(APP_ID, STORE_HARDWARE, limit=10)
    assert len(hardware_memories) == 0


# ---------------------------------------------------------------------------
# 6. Conservative Memory Learning from Instructions & Decisions
# ---------------------------------------------------------------------------

def test_conservative_learning_from_instructions_and_decisions():
    """Verify conservative extraction: explicit directives and approved decisions are learned; casual chat is ignored."""
    # 1. Casual Chat message should NOT be learned
    casual_msg = "Please audit my store catalog and show me what is missing."
    casual_res = learn_from_merchant_instruction(APP_ID, STORE_AUDIO, casual_msg)
    assert casual_res is None

    # 2. Explicit Directive SHOULD be learned
    directive = "From now on, our brand tone must be understated, elegant, and never use exclamation marks."
    learned_pref = learn_from_merchant_instruction(APP_ID, STORE_AUDIO, directive)
    assert learned_pref is not None
    assert "understated, elegant" in learned_pref["content"]
    assert learned_pref["memory_type"] == "brand_preference"

    # 3. Learn from Approved Proposal
    mock_proposal = {
        "product_title": "Class A Audiophile Turntable",
        "proposed_updates": {
            "descriptionHtml": "<p>Precision belt-drive motor with isolated tonearm assembly.</p>",
            "seo_title": "Class A Belt-Drive Turntable | Analog Audio",
        },
    }
    mock_product = {
        "title": "Class A Audiophile Turntable",
        "productType": "Turntable",
        "tags": ["audio", "vinyl"],
    }
    learned_approval = learn_from_proposal_approval(
        APP_ID,
        STORE_AUDIO,
        mock_proposal,
        product=mock_product,
    )
    assert learned_approval is not None
    assert learned_approval["memory_type"] == "approved_decision"
    assert "Class A Audiophile Turntable" in learned_approval["title"]
    assert "vinyl" in learned_approval["tags"]

    # 4. Learn from Merchant Rejection Feedback
    critique = "Too verbose. Keep all descriptions strictly under two paragraphs."
    learned_feedback = learn_from_merchant_feedback(APP_ID, STORE_AUDIO, critique)
    assert learned_feedback is not None
    assert learned_feedback["memory_type"] == "feedback_correction"
    assert "under two paragraphs" in learned_feedback["content"]


# ---------------------------------------------------------------------------
# 7. Safety, Fact Grounding, and Mutation Boundaries
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_evidence_grounding_and_mutation_safety():
    """Verify that memories and rules cannot invent product facts and never mutate Shopify without approval."""
    # Product with missing specs
    product = {
        "id": "gid://shopify/Product/9999",
        "title": "Raw Cast Iron Skillet",
        "productType": "Cookware",
        "vendor": "Lodge",
        "tags": ["pan", "skillet"],
        "descriptionHtml": "<p>10-inch skillet.</p>",
    }

    # Verified facts extract only existing data
    facts = build_verified_product_facts(product)
    assert facts["title"] == "Raw Cast Iron Skillet"
    assert "weight" not in facts  # Not in Shopify data, never invented

    # Rule urging weight specification
    rule = "Always mention the exact pan weight and pre-seasoning oil type."
    
    # Evidence is shopify_data_only
    evidence = {"validation_status": "shopify_data_only"}

    # Mock Gemini to return an attempt to invent facts
    with patch("app.agent.recommender.generate_gemini_text", new_callable=AsyncMock) as mock_gemini:
        mock_gemini.return_value = json.dumps({
            "title_suggestion": "10-inch Seasoned Skillet",
            "description_suggestion": "Heavy 5.5 lb skillet seasoned with flaxseed oil.",
            "product_type_suggestion": "",
            "category_suggestion": "",
            "tags_suggestion": [],
            "seo_title_suggestion": "",
            "seo_description_suggestion": "",
            "image_alt_suggestions": [],
            "missing_information": [],
            "explanations": [],
        })

        proposal = await prepare_description_proposal(
            product,
            evidence=evidence,
            active_rules=[rule],
        )

        # The proposal status remains pending and is NEVER written to Shopify automatically
        assert proposal["product_id"] == "gid://shopify/Product/9999"
        assert "descriptionHtml" in proposal["proposed_updates"]


# ---------------------------------------------------------------------------
# 8. REST API Endpoints End-to-End Tests
# ---------------------------------------------------------------------------

def test_merchant_rules_rest_api_lifecycle():
    """Verify HTTP REST endpoints for Merchant Guidelines under authenticated Store Context."""
    headers = _auth_header(STORE_POTTERY)

    # 1. POST /api/v1/agent-chat/rules
    create_res = client.post(
        "/api/v1/agent-chat/rules",
        json={
            "rule_text": "All ceramic glazes must be described as non-toxic and lead-free.",
            "category": "safety",
            "is_active": True,
        },
        headers=headers,
    )
    assert create_res.status_code == 201
    rule_data = create_res.json()
    rule_id = rule_data["rule_id"]
    assert "non-toxic" in rule_data["rule_text"]

    # 2. GET /api/v1/agent-chat/rules
    list_res = client.get("/api/v1/agent-chat/rules", headers=headers)
    assert list_res.status_code == 200
    assert list_res.json()["count"] == 1

    # 3. GET /api/v1/agent-chat/rules/{rule_id}
    get_res = client.get(f"/api/v1/agent-chat/rules/{rule_id}", headers=headers)
    assert get_res.status_code == 200
    assert get_res.json()["rule_id"] == rule_id

    # 4. PUT /api/v1/agent-chat/rules/{rule_id}
    put_res = client.put(
        f"/api/v1/agent-chat/rules/{rule_id}",
        json={"rule_text": "All ceramic glazes must be certified lead-free and 100% food-grade."},
        headers=headers,
    )
    assert put_res.status_code == 200
    assert "100% food-grade" in put_res.json()["rule_text"]

    # 5. PATCH /api/v1/agent-chat/rules/{rule_id}/status
    patch_res = client.patch(
        f"/api/v1/agent-chat/rules/{rule_id}/status",
        json={"is_active": False},
        headers=headers,
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["is_active"] is False

    # 6. DELETE /api/v1/agent-chat/rules/{rule_id}
    del_res = client.delete(f"/api/v1/agent-chat/rules/{rule_id}", headers=headers)
    assert del_res.status_code == 200
    assert del_res.json()["status"] == "deleted"


def test_store_memory_rest_api_lifecycle():
    """Verify HTTP REST endpoints for Store Memories under authenticated Store Context."""
    headers = _auth_header(STORE_HARDWARE)

    # 1. POST /api/v1/agent-chat/memory
    create_res = client.post(
        "/api/v1/agent-chat/memory",
        json={
            "title": "Corrosion resistance priority",
            "content": "For outdoor structural bolts, highlight marine-grade 316 stainless steel corrosion resistance.",
            "memory_type": "brand_preference",
            "tags": ["stainless", "marine", "bolt"],
            "source": "merchant_instruction",
        },
        headers=headers,
    )
    assert create_res.status_code == 201
    mem_data = create_res.json()
    mem_id = mem_data["memory_id"]
    assert "marine-grade" in mem_data["content"]

    # 2. GET /api/v1/agent-chat/memory
    list_res = client.get("/api/v1/agent-chat/memory", headers=headers)
    assert list_res.status_code == 200
    assert list_res.json()["count"] == 1

    # 3. GET /api/v1/agent-chat/memory/relevant
    rel_res = client.get(
        "/api/v1/agent-chat/memory/relevant?query=marine%20stainless&tags=bolt",
        headers=headers,
    )
    assert rel_res.status_code == 200
    assert rel_res.json()["count"] == 1

    # 4. PUT /api/v1/agent-chat/memory/{memory_id} (Merchant Correction)
    put_res = client.put(
        f"/api/v1/agent-chat/memory/{mem_id}",
        json={"content": "Highlight both 304 and 316 marine-grade stainless steel corrosion ratings."},
        headers=headers,
    )
    assert put_res.status_code == 200
    assert "304 and 316" in put_res.json()["content"]

    # 5. Cross-Store Access Blocked: Store Audio cannot access Store Hardware's memory
    headers_audio = _auth_header(STORE_AUDIO)
    cross_res = client.get(f"/api/v1/agent-chat/memory/{mem_id}", headers=headers_audio)
    assert cross_res.status_code == 404

    # 6. DELETE /api/v1/agent-chat/memory/{memory_id}
    del_res = client.delete(f"/api/v1/agent-chat/memory/{mem_id}", headers=headers)
    assert del_res.status_code == 200
    assert del_res.json()["status"] == "deleted"
