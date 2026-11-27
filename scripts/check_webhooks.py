
import socket
from unittest.mock import patch

from cryptography.fernet import Fernet

from app.config import settings
from app.db import pool, close_pool
from app.errors import APIError
from app.security import decrypt_secret
from app.services.webhooks import (
    create_endpoint,
    list_endpoints,
    set_endpoint_enabled,
    validate_webhook_url,
)


try:
    settings.encryption_key = Fernet.generate_key().decode()

    public_dns_result = [
        (
            socket.AF_INET,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            ("93.184.216.34", 443),
        )
    ]

    with pool().connection() as conn:
        account_a = conn.execute(
            """
            INSERT INTO accounts (name, plan_id, period_start)
            VALUES ('webhook_test_a', 'starter', date_trunc('month', now()))
            RETURNING id
            """
        ).fetchone()["id"]

        account_b = conn.execute(
            """
            INSERT INTO accounts (name, plan_id, period_start)
            VALUES ('webhook_test_b', 'starter', date_trunc('month', now()))
            RETURNING id
            """
        ).fetchone()["id"]

    with patch(
        "app.services.webhooks.socket.getaddrinfo",
        return_value=public_dns_result
    ):
        endpoint = create_endpoint(
            account_id=account_a,
            url="https://example.com/webhook",
            events=["generation.succeeded", "generation.failed"]
        )

    assert endpoint["secret"].startswith("whsec_")
    print("Endpoint creation: PASSED")

    with pool().connection() as conn:
        stored = conn.execute(
            """
            SELECT secret_enc
            FROM webhook_endpoints
            WHERE id = %s
            """,
            (endpoint["id"],)
        ).fetchone()["secret_enc"]

    assert stored != endpoint["secret"]
    assert decrypt_secret(stored, settings.encryption_key) == endpoint["secret"]
    print("Encrypted secret storage: PASSED")

    endpoints = list_endpoints(account_a)
    assert any(item["id"] == endpoint["id"] for item in endpoints)
    print("Endpoint listing: PASSED")

    disabled = set_endpoint_enabled(account_a, endpoint["id"], False)
    assert disabled["enabled"] is False
    print("Endpoint disabling: PASSED")

    enabled = set_endpoint_enabled(account_a, endpoint["id"], True)
    assert enabled["enabled"] is True
    print("Endpoint enabling: PASSED")

    try:
        set_endpoint_enabled(account_b, endpoint["id"], False)
        raise AssertionError("Cross-account access was allowed")
    except APIError as exc:
        assert exc.code == "webhook_not_found"

    print("Cross-account isolation: PASSED")

    invalid_urls = [
        "http://example.com/webhook",
        "http://127.0.0.1/webhook",
        "https://localhost/webhook",
        "https://192.168.1.10/webhook",
        "https://user:password@example.com/webhook",
    ]

    for url in invalid_urls:
        try:
            validate_webhook_url(url)
            raise AssertionError(f"Unsafe URL accepted: {url}")
        except APIError:
            pass

    print("Unsafe URL rejection: PASSED")
    print("Webhook endpoint tests: PASSED")

finally:
    close_pool()
