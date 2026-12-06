"""API errors: always {"error": {"code", "message", "fields"?}}."""

from fastapi import Request
from fastapi.responses import JSONResponse


class V1Error(Exception):
    def __init__(self, status: int, code: str, message: str, fields: dict[str, str] | None = None, **extra):
        super().__init__(message)
        self.status, self.code, self.message, self.fields, self.extra = status, code, message, fields, extra

    def body(self) -> dict:
        err = {"code": self.code, "message": self.message}
        if self.fields:
            err["fields"] = self.fields
        err.update(self.extra)
        return {"error": err}


async def v1_error_handler(request: Request, exc: V1Error) -> JSONResponse:
    return JSONResponse(exc.body(), status_code=exc.status)


def validation_error(fields: dict[str, str]) -> V1Error:
    return V1Error(422, "validation_error", "Some fields need attention.", fields)
