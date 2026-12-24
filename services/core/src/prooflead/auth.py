"""Who sends a request. The token checks do not exist yet, so no request gets access."""

from fastapi import Request

from prooflead.db import AccessContext
from prooflead.errors import ApiError


async def current(request: Request) -> AccessContext:
    raise ApiError(401, "unauthorized", "Sign in to continue.")
