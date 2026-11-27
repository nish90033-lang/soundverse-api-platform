
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ..errors import APIError
from .auth import authenticate
from .rate_limit import enforce_rate_limit

bearer = HTTPBearer(auto_error=False)


def api_auth(required_scope=None, poll=False):
    def dependency(credentials: HTTPAuthorizationCredentials = Depends(bearer)):
        if not credentials:
            raise APIError(
                401,
                "authentication_error",
                "missing_api_key",
                "Send 'Authorization: Bearer <key>'."
            )

        ctx = authenticate(f"Bearer {credentials.credentials}")

        if required_scope and required_scope not in ctx["scopes"]:
            raise APIError(
                403,
                "permission_error",
                "insufficient_scope",
                f"Required scope: {required_scope}"
            )

        enforce_rate_limit(ctx, poll=poll)

        return ctx

    return dependency
