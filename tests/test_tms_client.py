
from unittest.mock import patch, Mock

import httpx
import pytest

from app.services.tms_client import TMSClient, RateLimiter


def test_get_shipment_retries_after_server_errors():
    client = TMSClient()
    client.api_key = "test-key"

    first_response = Mock(status_code=500)
    second_response = Mock(status_code=500)
    third_response = Mock(status_code=200)

    third_response.json.return_value = {
        "awb": "TEST123",
        "status": "in_transit"
    }

    with patch(
        "app.services.tms_client.httpx.get",
        side_effect=[
            first_response,
            second_response,
            third_response
        ]
    ) as mock_get:

        with patch("app.services.tms_client.time.sleep"):
            result = client.get_shipment("TEST123")

    assert result["awb"] == "TEST123"
    assert result["status"] == "in_transit"
    assert mock_get.call_count == 3


def test_rate_limiter_waits_when_limit_is_reached():
    limiter = RateLimiter(
        max_requests=2,
        window_seconds=60
    )

    with patch(
        "app.services.tms_client.time.monotonic",
        side_effect=[0, 0, 0, 60]
    ):
        with patch(
            "app.services.tms_client.time.sleep"
        ) as mock_sleep:

            limiter.acquire()
            limiter.acquire()
            limiter.acquire()

    mock_sleep.assert_called_once_with(60)


def test_get_all_ndrs_fetches_multiple_pages():
    client = TMSClient()
    client.api_key = "test-key"

    first_response = Mock(status_code=200)
    first_response.json.return_value = {
        "ndrs": [{"awb": "TEST001"}],
        "next_page": 2
    }

    second_response = Mock(status_code=200)
    second_response.json.return_value = {
        "ndrs": [{"awb": "TEST002"}],
        "next_page": None
    }

    with patch(
        "app.services.tms_client.httpx.get",
        side_effect=[first_response, second_response]
    ) as mock_get:

        result = client.get_all_ndrs()

    assert len(result) == 2
    assert result[0]["awb"] == "TEST001"
    assert result[1]["awb"] == "TEST002"
    assert mock_get.call_count == 2


def test_get_shipment_retries_after_rate_limit():
    client = TMSClient()
    client.api_key = "test-key"

    first_response = Mock(status_code=429)
    first_response.headers = {"Retry-After": "5"}

    second_response = Mock(status_code=200)
    second_response.json.return_value = {
        "awb": "TEST123",
        "status": "in_transit"
    }

    with patch(
        "app.services.tms_client.httpx.get",
        side_effect=[first_response, second_response]
    ) as mock_get:

        with patch(
            "app.services.tms_client.time.sleep"
        ) as mock_sleep:

            result = client.get_shipment("TEST123")

    assert result["awb"] == "TEST123"
    assert mock_get.call_count == 2
    mock_sleep.assert_called_once_with(5)


def test_reattempt_shipment_sends_idempotency_key():
    client = TMSClient()
    client.api_key = "test-key"

    response = Mock(status_code=200)
    response.json.return_value = {
        "message": "Reattempt scheduled",
        "awb": "TEST123"
    }

    with patch(
        "app.services.tms_client.httpx.post",
        return_value=response
    ) as mock_post:

        result = client.reattempt_shipment(
            awb="TEST123",
            date="2026-12-28",
            slot="morning",
            note="Customer requested morning delivery",
            idempotency_key="test-operation-123"
        )

    assert result["awb"] == "TEST123"

    request_headers = mock_post.call_args.kwargs["headers"]
    assert request_headers["Idempotency-Key"] == "test-operation-123"


def test_reattempt_reuses_idempotency_key_on_retry():
    client = TMSClient()
    client.api_key = "test-key"

    first_response = Mock(status_code=500)

    second_response = Mock(status_code=200)
    second_response.json.return_value = {
        "awb": "TEST123",
        "message": "Reattempt scheduled"
    }

    with patch(
        "app.services.tms_client.httpx.post",
        side_effect=[first_response, second_response]
    ) as mock_post:

        with patch("app.services.tms_client.time.sleep"):
            result = client.reattempt_shipment(
                awb="TEST123",
                date="2026-12-28",
                slot="morning",
                note="Customer requested morning delivery",
                idempotency_key="test-operation-123"
            )

    assert result["awb"] == "TEST123"
    assert mock_post.call_count == 2

    first_headers = mock_post.call_args_list[0].kwargs["headers"]
    second_headers = mock_post.call_args_list[1].kwargs["headers"]

    assert first_headers["Idempotency-Key"] == "test-operation-123"
    assert second_headers["Idempotency-Key"] == "test-operation-123"


def test_write_request_sends_idempotency_key():
    client = TMSClient()
    client.api_key = "test-key"

    response = Mock(status_code=200)
    response.json.return_value = {
        "message": "Success"
    }

    with patch(
        "app.services.tms_client.httpx.post",
        return_value=response
    ) as mock_post:

        result = client._write_request(
            url="https://example.com/test",
            payload={"test": True},
            idempotency_key="operation-123"
        )

    assert result["message"] == "Success"

    request_headers = mock_post.call_args.kwargs["headers"]
    assert request_headers["Idempotency-Key"] == "operation-123"


def test_update_address_sends_correct_payload():
    client = TMSClient()
    client.api_key = "test-key"

    response = Mock(status_code=200)
    response.json.return_value = {
        "message": "Address updated",
        "awb": "TEST123"
    }

    with patch(
        "app.services.tms_client.httpx.post",
        return_value=response
    ) as mock_post:

        result = client.update_address(
            awb="TEST123",
            line1="House 10, Main Road",
            landmark="Near City Mall",
            city="Bhubaneswar",
            pincode="751001",
            idempotency_key="address-update-123"
        )

    assert result["awb"] == "TEST123"

    request = mock_post.call_args

    assert request.kwargs["json"]["line1"] == "House 10, Main Road"
    assert request.kwargs["json"]["landmark"] == "Near City Mall"
    assert request.kwargs["json"]["city"] == "Bhubaneswar"
    assert request.kwargs["json"]["pincode"] == "751001"


def test_convert_to_prepaid_sends_correct_payload():
    client = TMSClient()
    client.api_key = "test-key"

    response = Mock(status_code=200)
    response.json.return_value = {
        "message": "Payment link generated",
        "awb": "TEST123"
    }

    with patch(
        "app.services.tms_client.httpx.post",
        return_value=response
    ) as mock_post:

        result = client.convert_to_prepaid(
            awb="TEST123",
            idempotency_key="prepaid-operation-123"
        )

    assert result["awb"] == "TEST123"

    request = mock_post.call_args

    assert request.kwargs["json"] == {
        "mode": "prepaid"
    }

    assert request.kwargs["headers"]["Idempotency-Key"] == (
        "prepaid-operation-123"
    )


def test_mark_rto_sends_correct_payload():
    client = TMSClient()
    client.api_key = "test-key"

    response = Mock(status_code=200)
    response.json.return_value = {
        "message": "Shipment marked for RTO",
        "awb": "TEST123"
    }

    with patch(
        "app.services.tms_client.httpx.post",
        return_value=response
    ) as mock_post:

        result = client.mark_rto(
            awb="TEST123",
            reason="Customer refused delivery",
            idempotency_key="rto-operation-123"
        )

    assert result["awb"] == "TEST123"

    request = mock_post.call_args

    assert request.kwargs["json"] == {
        "reason": "Customer refused delivery"
    }

    assert request.kwargs["headers"]["Idempotency-Key"] == (
        "rto-operation-123"
    )


def test_opt_out_sends_empty_payload_and_idempotency_key():
    client = TMSClient()
    client.api_key = "test-key"

    response = Mock(status_code=200)
    response.json.return_value = {
        "message": "Customer opted out",
        "awb": "TEST123"
    }

    with patch(
        "app.services.tms_client.httpx.post",
        return_value=response
    ) as mock_post:

        result = client.opt_out_customer(
            awb="TEST123",
            idempotency_key="optout-operation-123"
        )

    assert result["awb"] == "TEST123"

    request = mock_post.call_args

    assert request.kwargs["json"] == {}

    assert request.kwargs["headers"]["Idempotency-Key"] == (
        "optout-operation-123"
    )


def test_pincode_rejects_invalid_format():
    client = TMSClient()

    with pytest.raises(ValueError, match="exactly 6 digits"):
        client.check_pincode_serviceability("41102")


def test_pincode_rejects_non_numeric_value():
    client = TMSClient()

    with pytest.raises(ValueError, match="exactly 6 digits"):
        client.check_pincode_serviceability("ABCDEF")


def test_pincode_serviceability_calls_correct_endpoint(monkeypatch):
    from app.services import tms_client

    monkeypatch.setattr(
        tms_client.settings,
        "TMS_API_KEY",
        "test-key"
    )

    requested_urls = []

    def mock_get(url, headers, timeout):
        requested_urls.append(url)

        return httpx.Response(
            200,
            json={"serviceable": True},
            request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(tms_client.httpx, "get", mock_get)

    client = TMSClient()

    result = client.check_pincode_serviceability("411021")

    assert result == {"serviceable": True}
    assert requested_urls == [
        f"{client.base_url}/v1/pincodes/411021"
    ]


def test_pincode_serviceability_returns_true_for_serviceable_pincode(monkeypatch):
    from app.services import tms_client

    monkeypatch.setattr(
        tms_client.settings,
        "TMS_API_KEY",
        "test-key"
    )

    def mock_get(url, headers, timeout):
        return httpx.Response(
            200,
            json={"serviceable": True},
            request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(tms_client.httpx, "get", mock_get)

    client = TMSClient()

    result = client.check_pincode_serviceability("411021")

    assert result["serviceable"] is True


def test_pincode_serviceability_returns_false_for_unserviceable_pincode(monkeypatch):
    from app.services import tms_client

    monkeypatch.setattr(
        tms_client.settings,
        "TMS_API_KEY",
        "test-key"
    )

    def mock_get(url, headers, timeout):
        return httpx.Response(
            200,
            json={"serviceable": False},
            request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(tms_client.httpx, "get", mock_get)

    client = TMSClient()

    result = client.check_pincode_serviceability("999999")

    assert result["serviceable"] is False
