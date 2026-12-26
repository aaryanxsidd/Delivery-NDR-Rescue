
from unittest.mock import patch, Mock

from app.services.tms_client import TMSClient


def test_get_shipment_retries_after_server_errors():
    client = TMSClient()
    client.api_key = "test-key"

    # Simulate two failures followed by success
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

    # Confirm that the request was attempted three times
    assert mock_get.call_count == 3

from app.services.tms_client import RateLimiter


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

    # Third request should wait 60 seconds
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

    # First response: server asks us to wait 5 seconds
    first_response = Mock(status_code=429)
    first_response.headers = {"Retry-After": "5"}

    # Second response: successful request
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

    # Verify that the client waited for the requested 5 seconds
    mock_sleep.assert_called_once_with(5)
