
import socket
from unittest.mock import patch

from cryptography.fernet import Fernet

from app.config import settings
from app.db import pool, close_pool
from app.services.webhooks import create_endpoint
from app.services.webhook_delivery import (
    enqueue_event,
    claim_delivery,
    finish_delivery,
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
        account_id = conn.execute(
            """
            INSERT INTO accounts (name, plan_id, period_start)
            VALUES ('webhook_delivery_test', 'starter', date_trunc('month', now()))
            RETURNING id
            """
        ).fetchone()["id"]

    with patch(
        "app.services.webhooks.socket.getaddrinfo",
        return_value=public_dns_result
    ):
        endpoint = create_endpoint(
            account_id,
            "https://example.com/webhook",
            ["generation.succeeded"]
        )

    event = enqueue_event(
        account_id,
        "generation.succeeded",
        {"job_id": "job_test_123", "status": "succeeded"}
    )

    assert event["deliveries_created"] == 1
    print("Event enqueueing: PASSED")

    with pool().connection() as conn:
        conn.execute(
            """
            UPDATE webhook_deliveries
            SET next_attempt_at = now() - interval '100 years'
            WHERE event_id = %s
              AND endpoint_id = %s
            """,
            (event["event_id"], endpoint["id"])
        )

    claimed = claim_delivery(endpoint["id"])

    assert claimed is not None
    assert claimed["delivery"]["event_id"] == event["event_id"]
    assert claimed["delivery"]["attempts"] == 1
    print("Delivery claiming: PASSED")

    delivery_id = claimed["delivery"]["id"]

    finish_delivery(
        delivery_id,
        False,
        "Simulated HTTP 500"
    )

    with pool().connection() as conn:
        retry = conn.execute(
            """
            SELECT status, attempts, last_error, next_attempt_at
            FROM webhook_deliveries
            WHERE id = %s
            """,
            (delivery_id,)
        ).fetchone()

    assert retry["status"] == "pending"
    assert retry["attempts"] == 1
    assert retry["last_error"] == "Simulated HTTP 500"
    print("Failed delivery retry scheduling: PASSED")

    with pool().connection() as conn:
        conn.execute(
            """
            UPDATE webhook_deliveries
            SET next_attempt_at = now() - interval '1 second'
            WHERE id = %s
            """,
            (delivery_id,)
        )

    retry_claim = claim_delivery(endpoint["id"])

    assert retry_claim is not None
    assert retry_claim["delivery"]["id"] == delivery_id
    assert retry_claim["delivery"]["attempts"] == 2
    print("Retry claiming and attempt counting: PASSED")

    finish_delivery(delivery_id, True)

    with pool().connection() as conn:
        completed = conn.execute(
            """
            SELECT status, attempts, locked_until
            FROM webhook_deliveries
            WHERE id = %s
            """,
            (delivery_id,)
        ).fetchone()

    assert completed["status"] == "succeeded"
    assert completed["attempts"] == 2
    assert completed["locked_until"] is None
    print("Successful delivery completion: PASSED")

    print("Webhook delivery queue tests: PASSED")

finally:
    close_pool()
