import json
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app import database
from app.config import settings
from app.main import app
from app.models.agent_decision import ActionType
from app.services.brand_policy import (
    BrandPolicy,
    DEFAULT_BRAND_POLICY,
    get_brand_policy,
    is_action_allowed,
    load_brand_policies,
    validate_brand_config,
)
from app.services.conversation_service import ConversationService
from tests.conftest import authenticate_client


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "brand_policy.db")
    database.init_db()


def test_brand_policy_validation_and_safe_defaults():
    assert get_brand_policy(None) == DEFAULT_BRAND_POLICY
    assert get_brand_policy("UnknownBrand123").display_name == "UnknownBrand123"
    assert is_action_allowed("UnknownBrand123", "prepaid") is True

    # Invalid configurations must raise ValueError
    with pytest.raises(ValueError, match="brand_id"):
        validate_brand_config(BrandPolicy(brand_id="", display_name="X"))
    with pytest.raises(ValueError, match="supported_languages"):
        validate_brand_config(
            BrandPolicy(brand_id="b1", display_name="B1", supported_languages=())
        )
    with pytest.raises(ValueError, match="Unsupported languages"):
        validate_brand_config(
            BrandPolicy(brand_id="b1", display_name="B1", supported_languages=("fr",))
        )
    with pytest.raises(ValueError, match="Invalid tone"):
        validate_brand_config(
            BrandPolicy(brand_id="b1", display_name="B1", tone="aggressive")
        )
    with pytest.raises(ValueError, match="both allowed and disabled"):
        validate_brand_config(
            BrandPolicy(
                brand_id="b1",
                display_name="B1",
                allowed_actions=frozenset({"reattempt", "opt_out"}),
                disabled_actions=frozenset({"reattempt"}),
            )
        )
    with pytest.raises(ValueError, match="opt_out"):
        validate_brand_config(
            BrandPolicy(
                brand_id="b1",
                display_name="B1",
                allowed_actions=frozenset({"reattempt"}),
                disabled_actions=frozenset({"opt_out"}),
            )
        )


def test_multiple_brands_and_json_override_enforcement(monkeypatch):
    custom_json = json.dumps({
        "AcmeGadgets": {
            "brand_id": "acme_gadgets",
            "display_name": "Acme Gadgets",
            "supported_languages": ["en", "hinglish"],
            "tone": "concise",
            "disabled_actions": ["rto"],
        }
    })
    monkeypatch.setattr(settings, "BRAND_POLICIES_JSON", custom_json)
    policies = load_brand_policies(settings.BRAND_POLICIES_JSON)
    assert is_action_allowed("AcmeGadgets", "rto", overrides=policies) is False
    assert is_action_allowed("AcmeGadgets", "prepaid", overrides=policies) is True
    assert is_action_allowed("Wakefit", "rto", overrides=policies) is True

    # ConversationService blocks prepaid for no_prepaid_brand without calling TMS
    database.init_db()
    database.upsert_ndr_records([
        {
            "ndr_id": "NDR-BRAND-1",
            "awb": "AWB-NOPREPAID",
            "brand": "no_prepaid_brand",
            "reason_code": "COD_NOT_READY",
            "status": "open",
        }
    ])
    database.create_conversation("cid-brand-1", "AWB-NOPREPAID", brand="no_prepaid_brand")

    mock_tms = MagicMock()
    svc = ConversationService(mock_tms, conversation_id="cid-brand-1", brand="no_prepaid_brand")
    svc.process_message("AWB-NOPREPAID", "I want to pay online")
    decision = svc.process_message("AWB-NOPREPAID", "Yes")
    assert decision.action == ActionType.REDIRECT
    assert "COD-Only Direct" in decision.response
    mock_tms.convert_to_prepaid.assert_not_called()


def test_operations_api_blocks_disabled_brand_action_with_403():
    database.init_db()
    database.upsert_ndr_records([
        {
            "ndr_id": "NDR-BRAND-2",
            "awb": "AWB-BRAND-OPS",
            "brand": "no_prepaid_brand",
            "reason_code": "COD_NOT_READY",
            "status": "open",
        }
    ])

    client = authenticate_client(TestClient(app))
    res_brands = client.get("/api/ops/brands")
    assert res_brands.status_code == 200
    assert any(b["brand_id"] == "no_prepaid_brand" for b in res_brands.json()["brands"])

    res = client.post(
        "/api/ops/ndr/AWB-BRAND-OPS/prepaid",
        json={"idempotency_key": "brand-block-key-1"},
    )
    assert res.status_code == 403
    assert "disabled by brand policy" in res.json()["detail"]
