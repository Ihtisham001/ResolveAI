import re

import pytest
from fastapi.testclient import TestClient


def test_valid_incoming_request_id_is_propagated(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "trace-abc_123.x"})

    assert response.headers["X-Request-ID"] == "trace-abc_123.x"


@pytest.mark.parametrize(
    "unsafe_id",
    [
        "has spaces",
        "x" * 65,  # too long
        "inject\tvalue",
        "semi;colon",
        "",
    ],
)
def test_unsafe_incoming_request_id_is_replaced(client: TestClient, unsafe_id: str) -> None:
    response = client.get("/health", headers={"X-Request-ID": unsafe_id})

    returned = response.headers["X-Request-ID"]
    assert returned != unsafe_id
    assert re.fullmatch(r"[0-9a-f]{32}", returned)
