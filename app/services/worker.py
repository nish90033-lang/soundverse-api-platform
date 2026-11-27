
import socket
import time
import threading

from app.config import settings
from app.db import pool
from app.services.generations import refund_generation
from app.services.storage import get_storage
from app.providers.registry import providers_for
from app.providers.base import ProviderSubmissionUnknown


def claim_job(worker_id, job_id=None):
    exhausted_job_id = None

    with pool().connection() as conn:
        with conn.transaction():
            exhausted = conn.execute(
                """
                SELECT id
                FROM jobs
                WHERE status = 'running'
                  AND locked_until < now()
                  AND attempts >= %s
                  AND (%s::TEXT IS NULL OR id = %s::TEXT)
                ORDER BY created_at
                LIMIT 1
                FOR UPDATE SKIP LOCKED
                """,
                (settings.max_attempts, job_id, job_id)
            ).fetchone()

            if exhausted:
                exhausted_job_id = exhausted["id"]
            else:
                job = conn.execute(
                    """
                    SELECT id
                    FROM jobs
                    WHERE (
                        status = 'queued'
                        OR (
                            status = 'running'
                            AND locked_until < now()
                            AND attempts < %s
                        )
                    )
                    AND (%s::TEXT IS NULL OR id = %s::TEXT)
                    ORDER BY created_at
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                    """,
                    (settings.max_attempts, job_id, job_id)
                ).fetchone()

                if not job:
                    return None

                row = conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'running',
                        worker_id = %s,
                        locked_until = now() + (%s * interval '1 second'),
                        started_at = COALESCE(started_at, now()),
                        attempts = attempts + 1
                    WHERE id = %s
                    RETURNING *
                    """,
                    (worker_id, settings.lease_seconds, job["id"])
                ).fetchone()

                return dict(row)

    if exhausted_job_id:
        refund_generation(
            exhausted_job_id,
            "worker_attempts_exhausted",
            "Worker lease expired and maximum attempts were exhausted."
        )

    return None


def renew_lease(job_id, worker_id):
    with pool().connection() as conn:
        result = conn.execute(
            """
            UPDATE jobs
            SET locked_until = now() + (%s * interval '1 second')
            WHERE id = %s
              AND worker_id = %s
              AND status = 'running'
              AND locked_until > now()
            """,
            (settings.lease_seconds, job_id, worker_id)
        )

        return result.rowcount == 1


def lease_heartbeat(job_id, worker_id, stop_event):
    interval = max(1, settings.lease_seconds / 3)

    while not stop_event.wait(interval):
        try:
            if not renew_lease(job_id, worker_id):
                return
        except Exception:
            return


def mark_manual_review(job_id, worker_id, error_code, message):
    """
    Stop automatic retries and refunds when the provider may already
    have accepted or completed a paid generation.
    """
    with pool().connection() as conn:
        result = conn.execute(
            """
            UPDATE jobs
            SET status = 'failed',
                error_code = %s,
                error_message = %s,
                completed_at = now(),
                locked_until = NULL,
                worker_id = NULL
            WHERE id = %s
              AND status = 'running'
              AND worker_id = %s
            """,
            (
                error_code,
                str(message)[:1000],
                job_id,
                worker_id
            )
        )

        return result.rowcount == 1


def process_job(job):
    worker_id = job["worker_id"]
    job_id = job["id"]
    stop_event = threading.Event()

    heartbeat = threading.Thread(
        target=lease_heartbeat,
        args=(job_id, worker_id, stop_event),
        daemon=True
    )
    heartbeat.start()

    try:
        providers = providers_for(job["mode"], job["license"])

        if not providers:
            refund_generation(
                job_id,
                "provider_unavailable",
                "No provider supports the requested license.",
                worker_id=worker_id
            )
            return

        last_error = None

        for provider in providers:
            # Only provider-generation errors are eligible for failover.
            try:
                result = provider.generate(
                    prompt=job["prompt"],
                    duration_sec=job["duration_sec"],
                    instrumental=job["instrumental"],
                    timeout=settings.provider_timeout
                )

            except ProviderSubmissionUnknown as exc:
                mark_manual_review(
                    job_id,
                    worker_id,
                    "provider_submission_unknown",
                    str(exc)
                )
                return

            except Exception as exc:
                last_error = exc
                continue

            # The provider returned audio successfully. Do not try another
            # provider if storage or database persistence now fails.
            try:
                storage = get_storage()
                output_key = storage.save(result.audio, result.format)

                with pool().connection() as conn:
                    updated = conn.execute(
                        """
                        UPDATE jobs
                        SET status = 'succeeded',
                            model = %s,
                            output_key = %s,
                            output_duration_sec = %s,
                            output_format = %s,
                            completed_at = now(),
                            locked_until = NULL,
                            worker_id = NULL,
                            error_code = NULL,
                            error_message = NULL
                        WHERE id = %s
                          AND status = 'running'
                          AND worker_id = %s
                          AND locked_until > now()
                        """,
                        (
                            result.model,
                            output_key,
                            result.duration_sec,
                            result.format,
                            job_id,
                            worker_id
                        )
                    )

                if updated.rowcount != 1:
                    return

                return

            except Exception as exc:
                mark_manual_review(
                    job_id,
                    worker_id,
                    "provider_result_persistence_failed",
                    f"Provider returned audio, but saving the result failed: {exc}"
                )
                return

        if last_error is not None:
            refund_generation(
                job_id,
                getattr(last_error, "code", "provider_error"),
                str(last_error)[:1000],
                worker_id=worker_id
            )

    finally:
        stop_event.set()
        heartbeat.join(timeout=2)


def run_worker(stop_event=None, poll_interval=1):
    worker_id = f"{socket.gethostname()}-{id(stop_event)}"

    while stop_event is None or not stop_event.is_set():
        job = claim_job(worker_id)

        if job is None:
            time.sleep(poll_interval)
            continue

        process_job(job)


def run_workers(count=None):
    count = count or settings.worker_threads
    stop_event = threading.Event()
    threads = []

    for index in range(count):
        thread = threading.Thread(
            target=run_worker,
            args=(stop_event,),
            name=f"soundverse-worker-{index + 1}",
            daemon=True
        )
        thread.start()
        threads.append(thread)

    return stop_event, threads
