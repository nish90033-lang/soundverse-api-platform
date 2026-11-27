
import http.client
import ipaddress
import json
import socket
import ssl
import time

from urllib.parse import urlparse

from psycopg.types.json import Jsonb

from app.config import settings
from app.db import pool
from app.ids import new_id
from app.security import decrypt_secret, sign_webhook


WEBHOOK_MAX_ATTEMPTS = 8
WEBHOOK_TIMEOUT = 10
WEBHOOK_LEASE_SECONDS = 60


def enqueue_event(account_id, event_type, data):
    event_id = new_id("evt")
    payload = {
        "id": event_id,
        "type": event_type,
        "created": int(time.time()),
        "data": data,
    }

    with pool().connection() as conn:
        with conn.transaction():
            endpoints = conn.execute(
                """
                SELECT id
                FROM webhook_endpoints
                WHERE account_id = %s
                  AND enabled = TRUE
                  AND %s = ANY(events)
                """,
                (account_id, event_type)
            ).fetchall()

            for endpoint in endpoints:
                conn.execute(
                    """
                    INSERT INTO webhook_deliveries (
                        id, endpoint_id, event_id, payload
                    )
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        new_id("whd"),
                        endpoint["id"],
                        event_id,
                        Jsonb(payload)
                    )
                )

    return {
        "event_id": event_id,
        "deliveries_created": len(endpoints)
    }



def claim_delivery(endpoint_id=None):
    with pool().connection() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                SELECT d.id
                FROM webhook_deliveries d
                JOIN webhook_endpoints e ON e.id = d.endpoint_id
                WHERE d.status = 'pending'
                  AND d.next_attempt_at <= now()
                  AND (
                      d.locked_until IS NULL
                      OR d.locked_until < now()
                  )
                  AND e.enabled = TRUE
                  AND (%s::TEXT IS NULL OR d.endpoint_id = %s::TEXT)
                ORDER BY d.next_attempt_at, d.created_at
                LIMIT 1
                FOR UPDATE OF d SKIP LOCKED
                """,
                (endpoint_id, endpoint_id)
            ).fetchone()

            if not row:
                return None

            delivery = conn.execute(
                """
                UPDATE webhook_deliveries
                SET attempts = attempts + 1,
                    locked_until = now() + (%s * interval '1 second')
                WHERE id = %s
                RETURNING *
                """,
                (WEBHOOK_LEASE_SECONDS, row["id"])
            ).fetchone()

            endpoint = conn.execute(
                """
                SELECT url, secret_enc
                FROM webhook_endpoints
                WHERE id = %s
                """,
                (delivery["endpoint_id"],)
            ).fetchone()

            return {
                "delivery": dict(delivery),
                "endpoint": dict(endpoint)
            }



def finish_delivery(delivery_id, success, error=None):
    with pool().connection() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                SELECT attempts
                FROM webhook_deliveries
                WHERE id = %s
                FOR UPDATE
                """,
                (delivery_id,)
            ).fetchone()

            if not row:
                return False

            attempts = row["attempts"]

            if success:
                conn.execute(
                    """
                    UPDATE webhook_deliveries
                    SET status = 'succeeded',
                        locked_until = NULL,
                        last_error = NULL
                    WHERE id = %s
                    """,
                    (delivery_id,)
                )
                return True

            if attempts >= WEBHOOK_MAX_ATTEMPTS:
                status = "failed"
                delay = 0
            else:
                status = "pending"
                delay = min(3600, 5 * (2 ** (attempts - 1)))
                delay = int(delay * settings.webhook_backoff_scale)
                delay = max(1, min(3600, delay))

            conn.execute(
                """
                UPDATE webhook_deliveries
                SET status = %s,
                    next_attempt_at = now() + (%s * interval '1 second'),
                    locked_until = NULL,
                    last_error = %s
                WHERE id = %s
                """,
                (
                    status,
                    delay,
                    (error or "delivery_failed")[:1000],
                    delivery_id
                )
            )

            return True


def resolve_webhook_target(url):
    if not isinstance(url, str) or len(url) > 2048:
        raise ValueError("Invalid webhook URL.")

    try:
        parsed = urlparse(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Malformed webhook URL.") from exc

    if (
        parsed.scheme not in ("https", "http")
        or not hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise ValueError("Invalid webhook URL.")

    if parsed.scheme == "http" and not settings.webhook_allow_http:
        raise ValueError("Webhook endpoints must use HTTPS.")

    hostname = hostname.rstrip(".").lower()

    if (
        hostname == "localhost"
        or hostname.endswith(".localhost")
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
    ):
        raise ValueError("Local and internal hosts are not allowed.")

    port = port or (443 if parsed.scheme == "https" else 80)

    try:
        literal_ip = ipaddress.ip_address(hostname)
        addresses = [literal_ip]
    except ValueError:
        try:
            records = socket.getaddrinfo(
                hostname,
                port,
                type=socket.SOCK_STREAM
            )
        except (socket.gaierror, OSError) as exc:
            raise ValueError("Webhook hostname resolution failed.") from exc

        addresses = list({
            ipaddress.ip_address(record[4][0].split("%")[0])
            for record in records
        })

    if not addresses:
        raise ValueError("Webhook hostname has no addresses.")

    if any(not address.is_global for address in addresses):
        raise ValueError("Webhook hostname resolves to a non-public IP.")

    target_ip = str(addresses[0])

    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    host_header = f"[{hostname}]" if ":" in hostname else hostname

    if port not in (80, 443):
        host_header = f"{host_header}:{port}"

    return {
        "scheme": parsed.scheme,
        "hostname": hostname,
        "port": port,
        "ip": target_ip,
        "path": path,
        "host_header": host_header
    }


class PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, hostname, port, target_ip, timeout):
        super().__init__(hostname, port, timeout=timeout)
        self.target_ip = target_ip

    def connect(self):
        self.sock = socket.create_connection(
            (self.target_ip, self.port),
            self.timeout
        )


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, hostname, port, target_ip, timeout):
        super().__init__(hostname, port, timeout=timeout)
        self.target_ip = target_ip
        self.context = ssl.create_default_context()

    def connect(self):
        raw_socket = socket.create_connection(
            (self.target_ip, self.port),
            self.timeout
        )

        try:
            self.sock = self.context.wrap_socket(
                raw_socket,
                server_hostname=self.host
            )
        except Exception:
            raw_socket.close()
            raise


def send_pinned_request(target, body, headers):
    if target["scheme"] == "https":
        connection = PinnedHTTPSConnection(
            target["hostname"],
            target["port"],
            target["ip"],
            WEBHOOK_TIMEOUT
        )
    else:
        connection = PinnedHTTPConnection(
            target["hostname"],
            target["port"],
            target["ip"],
            WEBHOOK_TIMEOUT
        )

    headers = {
        **headers,
        "Host": target["host_header"],
        "Connection": "close"
    }

    try:
        connection.request(
            "POST",
            target["path"],
            body=body,
            headers=headers
        )

        response = connection.getresponse()
        status = response.status
        response.read(1024)

        return status

    finally:
        connection.close()


def deliver_one():
    claimed = claim_delivery()

    if not claimed:
        return False

    delivery = claimed["delivery"]
    endpoint = claimed["endpoint"]
    delivery_id = delivery["id"]

    try:
        target = resolve_webhook_target(endpoint["url"])

        if not settings.encryption_key:
            raise RuntimeError("Webhook encryption key is not configured.")

        secret = decrypt_secret(
            endpoint["secret_enc"],
            settings.encryption_key
        )

        body = json.dumps(
            delivery["payload"],
            separators=(",", ":"),
            sort_keys=True
        ).encode()

        timestamp = int(time.time())
        signature = sign_webhook(secret, body, timestamp)

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "Soundverse-Webhooks/1.0",
            "X-Soundverse-Event": delivery["event_id"],
            "X-Soundverse-Delivery": delivery_id,
            "X-Soundverse-Signature": signature,
        }

        status = send_pinned_request(target, body, headers)

        if 200 <= status < 300:
            finish_delivery(delivery_id, True)
            return True

        raise RuntimeError(f"Webhook returned HTTP {status}")

    except Exception as exc:
        finish_delivery(
            delivery_id,
            False,
            f"{type(exc).__name__}: {exc}"
        )
        return True


def run_webhook_worker(stop_event=None, poll_interval=2):
    while stop_event is None or not stop_event.is_set():
        processed = deliver_one()

        if not processed:
            if stop_event is not None:
                stop_event.wait(poll_interval)
            else:
                time.sleep(poll_interval)


def delivery_status(account_id, delivery_id):
    with pool().connection() as conn:
        row = conn.execute(
            """
            SELECT
                d.id,
                d.event_id,
                d.status,
                d.attempts,
                d.next_attempt_at,
                d.last_error,
                d.created_at
            FROM webhook_deliveries d
            JOIN webhook_endpoints e ON e.id = d.endpoint_id
            WHERE d.id = %s
              AND e.account_id = %s
            """,
            (delivery_id, account_id)
        ).fetchone()

    return dict(row) if row else None
