"""One artifact version per request (docs/design/d4-request-path.md)."""

from starlette.types import ASGIApp, Receive, Scope, Send

from app.services.query_engine import CatalogQueryEngine


class ServedVersionMiddleware:
    """Pins the query engine for the whole request, so the rows, the explanation and the ETag of a response come from
    one version even if another one is loaded while the request runs.

    Plain ASGI, outside the ETag middleware: the pin is a context variable, which reaches the inner middleware and the
    threads that run the endpoints because both start from a copy of this context.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":  # the lifespan loads the engine itself
            await self.app(scope, receive, send)
            return
        with CatalogQueryEngine.pinned():
            await self.app(scope, receive, send)
