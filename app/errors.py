
from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException


class APIError(Exception):
    def __init__(
        self, status, type_, code, message,
        headers=None, details=None
    ):
        self.status = status
        self.type = type_
        self.code = code
        self.message = message
        self.headers = headers or {}
        self.details = details


async def api_error_handler(request: Request, exc: APIError):
    err = {
        "type": exc.type,
        "code": exc.code,
        "message": exc.message,
        "request_id": getattr(request.state, "request_id", None),
    }

    if exc.details is not None:
        err["details"] = exc.details

    return JSONResponse(
        {"error": err},
        status_code=exc.status,
        headers=exc.headers,
    )


async def validation_error_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        {"error": {
            "type": "invalid_request_error",
            "code": "validation_failed",
            "message": "Request validation failed.",
            "request_id": getattr(request.state, "request_id", None),
        }},
        status_code=422,
    )


async def http_error_handler(request: Request, exc: StarletteHTTPException):
    return JSONResponse(
        {"error": {
            "type": "invalid_request_error",
            "code": "http_error",
            "message": str(exc.detail),
            "request_id": getattr(request.state, "request_id", None),
        }},
        status_code=exc.status_code,
        headers=exc.headers,
    )


async def internal_error_handler(request: Request, exc: Exception):
    return JSONResponse(
        {"error": {
            "type": "api_error",
            "code": "internal_error",
            "message": "An unexpected error occurred.",
            "request_id": getattr(request.state, "request_id", None),
        }},
        status_code=500,
    )
