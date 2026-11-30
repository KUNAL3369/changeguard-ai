from fastapi import FastAPI, Request
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException


class APIError(Exception):
    def __init__(
        self, status: int, code: str, message: str, details: dict[str, object] | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}


def is_versioned_route(request: Request) -> bool:
    # Match the ASGI route path without reconstructing it from request headers.
    path = request.scope["path"]
    return path == "/api/v1" or path.startswith("/api/v1/")


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(APIError)
    async def api_error(request: Request, exc: APIError) -> JSONResponse:
        headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
        return JSONResponse(
            {"error": {"code": exc.code, "message": exc.message, "details": exc.details}},
            status_code=exc.status,
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        if is_versioned_route(request):
            return JSONResponse(
                {
                    "error": {
                        "code": "validation_error",
                        "message": "Invalid request",
                        "details": {},
                    }
                },
                status_code=422,
            )
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        if is_versioned_route(request):
            code, message = {
                404: ("not_found", "Resource not found"),
                405: ("method_not_allowed", "Method not allowed"),
            }.get(exc.status_code, ("http_error", "Request failed"))
            return JSONResponse(
                {"error": {"code": code, "message": message, "details": {}}},
                status_code=exc.status_code,
                headers=exc.headers,
            )
        return await http_exception_handler(request, exc)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        if is_versioned_route(request):
            return JSONResponse(
                {
                    "error": {
                        "code": "database_unavailable",
                        "message": "Database operation failed",
                        "details": {},
                    }
                },
                status_code=503,
            )
        raise exc
