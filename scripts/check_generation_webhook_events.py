
from app.db import pool, close_pool
from app.ids import new_id
from app.security import generate_api_key


try:
    with pool().connection() as conn:
        account_id = conn.execute(
            """
            INSERT INTO accounts (name, plan_id, period_start)
            VALUES ('generation_webhook_test', 'starter', date_trunc('month', now()))
            RETURNING id
            """
        ).fetchone()["id"]

        raw_key, prefix, key_hash = generate_api_key("test")
        key_id = new_id("key")

        conn.execute(
            """
            INSERT INTO api_keys (
                id, account_id, name, mode, scopes,
                prefix, key_hash
            )
            VALUES (%s, %s, 'Webhook test key', 'test',
                    ARRAY['generations:write'], %s, %s)
            """,
            (key_id, account_id, prefix, key_hash)
        )

        endpoint_ids = []

        for index in range(2):
            endpoint_id = new_id("wh")
            endpoint_ids.append(endpoint_id)

            conn.execute(
                """
                INSERT INTO webhook_endpoints (
                    id, account_id, url, secret_enc, events
                )
                VALUES (
                    %s, %s, %s, 'test-encrypted-secret',
                    ARRAY[
                        'generation.queued',
                        'generation.running',
                        'generation.succeeded',
                        'generation.failed'
                    ]
                )
                """,
                (
                    endpoint_id,
                    account_id,
                    f"https://example{index}.com/webhook"
                )
            )

    def create_job():
        job_id = new_id("job")

        with pool().connection() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    id, account_id, key_id, mode, status,
                    prompt, duration_sec, license
                )
                VALUES (%s, %s, %s, 'test', 'queued',
                        'Webhook test', 60, 'royalty_free')
                """,
                (job_id, account_id, key_id)
            )

        return job_id

    def event_count(job_id, event_type):
        with pool().connection() as conn:
            return conn.execute(
                """
                SELECT COUNT(*) AS total
                FROM webhook_deliveries
                WHERE payload->'data'->>'job_id' = %s
                  AND payload->>'type' = %s
                """,
                (job_id, event_type)
            ).fetchone()["total"]

    def event_ids(job_id, event_type):
        with pool().connection() as conn:
            return conn.execute(
                """
                SELECT DISTINCT event_id
                FROM webhook_deliveries
                WHERE payload->'data'->>'job_id' = %s
                  AND payload->>'type' = %s
                """,
                (job_id, event_type)
            ).fetchall()

    job_id = create_job()

    assert event_count(job_id, "generation.queued") == 2
    queued_ids = event_ids(job_id, "generation.queued")
    assert len(queued_ids) == 1
    print("Queued event and multi-endpoint delivery: PASSED")

    with pool().connection() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'running' WHERE id = %s",
            (job_id,)
        )

    assert event_count(job_id, "generation.running") == 2
    print("Running event: PASSED")

    with pool().connection() as conn:
        conn.execute(
            """
            UPDATE jobs
            SET status = 'succeeded', completed_at = now()
            WHERE id = %s
            """,
            (job_id,)
        )

    assert event_count(job_id, "generation.succeeded") == 2
    print("Succeeded event: PASSED")

    failed_job_id = create_job()

    with pool().connection() as conn:
        conn.execute(
            """
            UPDATE jobs
            SET status = 'failed',
                error_code = 'provider_error',
                completed_at = now()
            WHERE id = %s
            """,
            (failed_job_id,)
        )

    assert event_count(failed_job_id, "generation.queued") == 2
    assert event_count(failed_job_id, "generation.failed") == 2
    print("Failed event: PASSED")

    rollback_job_id = new_id("job")

    try:
        with pool().connection() as conn:
            with conn.transaction():
                conn.execute(
                    """
                    INSERT INTO jobs (
                        id, account_id, key_id, mode, status,
                        prompt, duration_sec, license
                    )
                    VALUES (%s, %s, %s, 'test', 'queued',
                            'Rollback test', 60, 'royalty_free')
                    """,
                    (rollback_job_id, account_id, key_id)
                )
                raise RuntimeError("Simulated rollback")
    except RuntimeError:
        pass

    with pool().connection() as conn:
        job_exists = conn.execute(
            "SELECT 1 FROM jobs WHERE id = %s",
            (rollback_job_id,)
        ).fetchone()

        delivery_exists = conn.execute(
            """
            SELECT 1
            FROM webhook_deliveries
            WHERE payload->'data'->>'job_id' = %s
            """,
            (rollback_job_id,)
        ).fetchone()

    assert job_exists is None
    assert delivery_exists is None
    print("Transaction rollback protection: PASSED")

    print("Generation webhook event tests: PASSED")

finally:
    close_pool()
