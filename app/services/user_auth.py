
import secrets
from datetime import datetime, timedelta, timezone

from psycopg.errors import UniqueViolation

from ..config import settings
from ..db import pool
from ..errors import APIError
from ..ids import new_id
from ..security import hash_password, sha256, verify_password


SESSION_DAYS = 7
VERIFICATION_HOURS = 24
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15


def _new_token():
    return secrets.token_urlsafe(32)


def _verification_url(token):
    return (
        f"{settings.public_base_url.rstrip('/')}"
        f"/verify-email?token={token}"
    )


def signup(name, email, password):
    name = name.strip()
    email = email.strip().lower()

    if not name:
        raise APIError(
            422, "validation_error", "invalid_name",
            "Name cannot be empty."
        )

    if len(password) < 8:
        raise APIError(
            422, "validation_error", "weak_password",
            "Password must contain at least 8 characters."
        )

    verification_token = _new_token()
    verification_url = _verification_url(verification_token)

    try:
        with pool().connection() as conn:
            existing = conn.execute(
                "SELECT id FROM users WHERE LOWER(email) = LOWER(%s)",
                (email,)
            ).fetchone()

            if existing:
                raise APIError(
                    409, "conflict_error", "email_already_registered",
                    "An account with this email already exists."
                )

            account = conn.execute(
                """
                INSERT INTO accounts (
                    name, plan_id, period_start
                )
                VALUES (%s, 'sandbox', now())
                RETURNING id
                """,
                (name,)
            ).fetchone()

            user = conn.execute(
                """
                INSERT INTO users (
                    account_id, email, password_hash, role
                )
                VALUES (%s, %s, %s, 'owner')
                RETURNING id, account_id, email, role
                """,
                (
                    account["id"],
                    email,
                    hash_password(password)
                )
            ).fetchone()

            conn.execute(
                """
                INSERT INTO email_tokens (
                    user_id, token_hash, expires_at
                )
                VALUES (%s, %s, now() + interval '24 hours')
                """,
                (user["id"], sha256(verification_token))
            )

            conn.execute(
                """
                INSERT INTO emails (recipient, subject, body)
                VALUES (%s, %s, %s)
                """,
                (
                    email,
                    "Verify your Soundverse account",
                    (
                        "Welcome to Soundverse!\n\n"
                        "Verify your email using this link:\n"
                        f"{verification_url}\n\n"
                        "This link expires in 24 hours."
                    )
                )
            )

            conn.execute(
                """
                INSERT INTO audit_log (
                    account_id, user_id, action,
                    resource_type, resource_id
                )
                VALUES (%s, %s, 'user.signup', 'user', %s)
                """,
                (account["id"], user["id"], str(user["id"]))
            )

    except UniqueViolation:
        raise APIError(
            409, "conflict_error", "email_already_registered",
            "An account with this email already exists."
        )

    result = {
        "message": "Account created. Please verify your email.",
        "user": {
            "id": str(user["id"]),
            "email": user["email"],
            "role": user["role"]
        },
        "account_id": str(user["account_id"])
    }

    # Development convenience. Never expose verification tokens in production.
    if settings.dev_mode:
        result["verification_url"] = verification_url

    return result


def verify_email(token):
    if not token:
        raise APIError(
            400, "authentication_error", "invalid_verification_token",
            "Verification token is invalid or expired."
        )

    with pool().connection() as conn:
        row = conn.execute(
            """
            SELECT et.id, et.user_id
            FROM email_tokens et
            WHERE et.token_hash = %s
              AND et.used_at IS NULL
              AND et.expires_at > now()
            FOR UPDATE
            """,
            (sha256(token),)
        ).fetchone()

        if not row:
            raise APIError(
                400, "authentication_error", "invalid_verification_token",
                "Verification token is invalid or expired."
            )

        conn.execute(
            """
            UPDATE users
            SET email_verified_at = COALESCE(email_verified_at, now())
            WHERE id = %s
            """,
            (row["user_id"],)
        )

        conn.execute(
            "UPDATE email_tokens SET used_at = now() WHERE id = %s",
            (row["id"],)
        )

        conn.execute(
            """
            INSERT INTO audit_log (user_id, action, resource_type, resource_id)
            VALUES (%s, 'user.email_verified', 'user', %s)
            """,
            (row["user_id"], str(row["user_id"]))
        )

    return {"message": "Email verified successfully."}



def login(email, password):
    email = email.strip().lower()

    invalid_credentials = APIError(
        401, "authentication_error", "invalid_credentials",
        "Email or password is incorrect."
    )

    failure = False
    locked = False
    unverified = False
    result = None

    with pool().connection() as conn:
        user = conn.execute(
            """
            SELECT id, account_id, email, password_hash, role,
                   email_verified_at, failed_logins, locked_until
            FROM users
            WHERE LOWER(email) = LOWER(%s)
            FOR UPDATE
            """,
            (email,)
        ).fetchone()

        if not user:
            failure = True

        else:
            now = datetime.now(timezone.utc)

            if user["locked_until"] and user["locked_until"] > now:
                locked = True

            elif not verify_password(password, user["password_hash"]):
                failure = True

                if user["locked_until"] and user["locked_until"] <= now:
                    conn.execute(
                        """
                        UPDATE users
                        SET failed_logins = 1, locked_until = NULL
                        WHERE id = %s
                        """,
                        (user["id"],)
                    )
                else:
                    conn.execute(
                        """
                        UPDATE users
                        SET failed_logins = failed_logins + 1,
                            locked_until = CASE
                                WHEN failed_logins + 1 >= %s
                                THEN now() + interval '15 minutes'
                                ELSE NULL
                            END
                        WHERE id = %s
                        """,
                        (MAX_FAILED_LOGINS, user["id"])
                    )

            elif not user["email_verified_at"]:
                unverified = True

            else:
                conn.execute(
                    """
                    UPDATE users
                    SET failed_logins = 0, locked_until = NULL
                    WHERE id = %s
                    """,
                    (user["id"],)
                )

                session_token = _new_token()

                conn.execute(
                    """
                    INSERT INTO sessions (user_id, token_hash, expires_at)
                    VALUES (%s, %s, now() + interval '7 days')
                    """,
                    (user["id"], sha256(session_token))
                )

                conn.execute(
                    """
                    INSERT INTO audit_log (
                        account_id, user_id, action,
                        resource_type, resource_id
                    )
                    VALUES (%s, %s, 'user.login', 'session', %s)
                    """,
                    (
                        user["account_id"],
                        user["id"],
                        sha256(session_token)
                    )
                )

                result = {
                    "message": "Login successful.",
                    "session_token": session_token,
                    "expires_in": SESSION_DAYS * 24 * 60 * 60,
                    "user": {
                        "id": str(user["id"]),
                        "email": user["email"],
                        "role": user["role"]
                    },
                    "account_id": str(user["account_id"])
                }

    # Raise only after the transaction commits.
    if locked:
        raise APIError(
            429, "authentication_error", "account_temporarily_locked",
            "Too many failed login attempts. Try again later."
        )

    if failure:
        raise invalid_credentials

    if unverified:
        raise APIError(
            403, "authentication_error", "email_not_verified",
            "Please verify your email before logging in."
        )

    return result



def logout(session_token):
    if not session_token:
        return {"message": "Logged out."}

    with pool().connection() as conn:
        conn.execute(
            "DELETE FROM sessions WHERE token_hash = %s",
            (sha256(session_token),)
        )

    return {"message": "Logged out successfully."}


def get_current_user(session_token):
    if not session_token:
        raise APIError(
            401, "authentication_error", "missing_session",
            "Please log in."
        )

    with pool().connection() as conn:
        row = conn.execute(
            """
            SELECT
                u.id, u.account_id, u.email, u.role,
                u.email_verified_at, s.expires_at
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = %s
              AND s.expires_at > now()
            """,
            (sha256(session_token),)
        ).fetchone()

        if not row:
            raise APIError(
                401, "authentication_error", "invalid_session",
                "Session is invalid or expired. Please log in again."
            )

    if not row["email_verified_at"]:
        raise APIError(
            403, "authentication_error", "email_not_verified",
            "Please verify your email."
        )

    return {
        "user_id": str(row["id"]),
        "account_id": str(row["account_id"]),
        "email": row["email"],
        "role": row["role"]
    }
