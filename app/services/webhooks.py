
import ipaddress
import secrets
import socket

from urllib.parse import urlparse

from psycopg.types.json import Jsonb

from app.config import settings
from app.db import pool
from app.errors import APIError
from app.ids import new_id
from app.security import encrypt_secret


SUPPORTED_EVENTS = {
    "generation.queued",
    "generation.running",
    "generation.succeeded",
    "generation.failed",
}


def validate_webhook_url(url):
    if (
        not isinstance(url, str)
        or not url
        or len(url) > 2048
        or any(ord(char) < 32 or ord(char) == 127 for char in url)
    ):
        raise APIError(
            400,
            "invalid_request_error",
            "invalid_webhook_url",
            "A valid webhook URL is required."
        )

    try:
        parsed = urlparse(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        raise APIError(
            400,
            "invalid_request_error",
            "invalid_webhook_url",
            "The webhook URL is malformed."
        )

    if (
        parsed.scheme not in ("https", "http")
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise APIError(
            400,
            "invalid_request_error",
            "invalid_webhook_url",
            "The webhook URL must be a valid HTTP or HTTPS URL."
        )

    if parsed.scheme == "http" and not settings.webhook_allow_http:
        raise APIError(
            400,
            "invalid_request_error",
            "https_required",
            "Webhook endpoints must use HTTPS."
        )

    hostname = hostname.rstrip(".").lower()

    if (
        not hostname
        or hostname == "localhost"
        or hostname.endswith(".localhost")
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
        or "%" in hostname
    ):
        raise APIError(
            400,
            "invalid_request_error",
            "unsafe_webhook_host",
            "Local and internal hosts are not allowed."
        )

    port = port or (443 if parsed.scheme == "https" else 80)

    if not 1 <= port <= 65535:
        raise APIError(
            400,
            "invalid_request_error",
            "invalid_webhook_port",
            "The webhook port is invalid."
        )

    try:
        try:
            literal_ip = ipaddress.ip_address(hostname)
            addresses = [literal_ip]
        except ValueError:
            records = socket.getaddrinfo(
                hostname,
                port,
                type=socket.SOCK_STREAM
            )

            addresses = list({
                ipaddress.ip_address(record[4][0].split("%")[0])
                for record in records
            })

    except (socket.gaierror, ValueError, OSError):
        raise APIError(
            400,
            "invalid_request_error",
            "webhook_dns_failed",
            "The webhook hostname could not be resolved."
        )

    if not addresses:
        raise APIError(
            400,
            "invalid_request_error",
            "webhook_dns_failed",
            "The webhook hostname has no valid addresses."
        )

    for address in addresses:
        checked_address = (
            address.ipv4_mapped
            if isinstance(address, ipaddress.IPv6Address)
            else address
        )

        if not (checked_address or address).is_global:
            raise APIError(
                400,
                "invalid_request_error",
                "unsafe_webhook_host",
                "Webhook URLs cannot resolve to private or non-public IP addresses."
            )

    return url


def create_endpoint(account_id, url, events, created_by=None):
    validate_webhook_url(url)

    if (
        not isinstance(events, list)
        or not events
        or any(not isinstance(event, str) for event in events)
        or len(events) != len(set(events))
        or not set(events).issubset(SUPPORTED_EVENTS)
    ):
        raise APIError(
            400,
            "invalid_request_error",
            "invalid_webhook_events",
            "At least one valid, supported webhook event is required."
        )

    if not settings.encryption_key:
        raise APIError(
            500,
            "configuration_error",
            "encryption_key_missing",
            "Webhook secret encryption is not configured."
        )

    endpoint_id = new_id("wh")
    secret = f"whsec_{secrets.token_urlsafe(32)}"
    encrypted_secret = encrypt_secret(
        secret,
        settings.encryption_key
    )

    with pool().connection() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                INSERT INTO webhook_endpoints (
                    id, account_id, url, secret_enc, events
                )
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, url, events, enabled, created_at
                """,
                (
                    endpoint_id,
                    account_id,
                    url,
                    encrypted_secret,
                    events
                )
            ).fetchone()

            conn.execute(
                """
                INSERT INTO audit_log (
                    account_id, user_id, action,
                    resource_type, resource_id, metadata
                )
                VALUES (
                    %s, %s, 'webhook.created',
                    'webhook_endpoint', %s, %s
                )
                """,
                (
                    account_id,
                    created_by,
                    endpoint_id,
                    Jsonb({"events": events})
                )
            )

    return {
        **dict(row),
        "secret": secret
    }


def list_endpoints(account_id):
    with pool().connection() as conn:
        rows = conn.execute(
            """
            SELECT id, url, events, enabled, created_at
            FROM webhook_endpoints
            WHERE account_id = %s
            ORDER BY created_at DESC
            """,
            (account_id,)
        ).fetchall()

    return [dict(row) for row in rows]


def set_endpoint_enabled(account_id, endpoint_id, enabled, user_id=None):
    if not isinstance(enabled, bool):
        raise APIError(
            400,
            "invalid_request_error",
            "invalid_enabled_value",
            "Enabled must be a boolean."
        )

    with pool().connection() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                UPDATE webhook_endpoints
                SET enabled = %s
                WHERE id = %s AND account_id = %s
                RETURNING id, url, events, enabled, created_at
                """,
                (enabled, endpoint_id, account_id)
            ).fetchone()

            if not row:
                raise APIError(
                    404,
                    "not_found_error",
                    "webhook_not_found",
                    "Webhook endpoint not found."
                )

            conn.execute(
                """
                INSERT INTO audit_log (
                    account_id, user_id, action,
                    resource_type, resource_id, metadata
                )
                VALUES (%s, %s, %s, 'webhook_endpoint', %s, %s)
                """,
                (
                    account_id,
                    user_id,
                    "webhook.enabled" if enabled else "webhook.disabled",
                    endpoint_id,
                    Jsonb({"enabled": enabled})
                )
            )

    return dict(row)
