
from urllib.parse import urlparse, parse_qs
import secrets
from app.db import close_pool
from app.db import pool
from app.errors import APIError
from app.services.user_auth import (
    signup,
    verify_email,
    login,
    logout,
    get_current_user,
)


def expect_api_error(fn, label):
    try:
        fn()
    except APIError:
        print(f"PASS {label}")
        return

    raise AssertionError(f"Expected APIError: {label}")


def main():
    email = f"auth-test-{secrets.token_hex(6)}@example.com"
    password = "TestPassword123!"

    # 1. Signup
    result = signup(
        name="Authentication Test",
        email=email,
        password=password
    )

    assert result["user"]["email"] == email
    assert "verification_url" in result

    print("PASS signup")

    # 2. Verify Sandbox plan
    with pool().connection() as conn:
        account = conn.execute(
            """
            SELECT plan_id
            FROM accounts
            WHERE id = %s
            """,
            (result["account_id"],)
        ).fetchone()

    assert account["plan_id"] == "sandbox"
    print("PASS sandbox account creation")

    # 3. Duplicate signup
    expect_api_error(
        lambda: signup(
            "Duplicate User",
            email,
            password
        ),
        "duplicate email rejection"
    )

    # 4. Unverified login
    expect_api_error(
        lambda: login(email, password),
        "unverified login rejection"
    )

    # 5. Email verification
    verification_url = result["verification_url"]
    token = parse_qs(urlparse(verification_url).query)["token"][0]

    verify_email(token)
    print("PASS email verification")

    # 6. Reusing verification token
    expect_api_error(
        lambda: verify_email(token),
        "verification token single-use protection"
    )

    # 7. Login
    login_result = login(email, password)
    session_token = login_result["session_token"]

    assert login_result["user"]["email"] == email
    print("PASS login")

    # 8. Session validation
    current_user = get_current_user(session_token)

    assert current_user["email"] == email
    assert current_user["account_id"] == result["account_id"]

    print("PASS session validation")

    # 9. Logout
    logout(session_token)

    expect_api_error(
        lambda: get_current_user(session_token),
        "logout invalidates session"
    )

    print("\nALL USER AUTHENTICATION TESTS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        close_pool()
