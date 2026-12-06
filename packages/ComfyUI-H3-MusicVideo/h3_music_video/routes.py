"""HTTP routes for ComfyUI-H3-MusicVideo strictly under `/h3mv/*`."""

from aiohttp import web

from . import __version__, tiers

HEALTH_ROUTE = "/h3mv/health"
CAPABILITIES_ROUTE = "/h3mv/capabilities"
ROUTES = (HEALTH_ROUTE, CAPABILITIES_ROUTE)

_registered = False


async def health_handler(request):
    return web.json_response({"ok": True, "package": "ComfyUI-H3-MusicVideo", "version": __version__})


async def capabilities_handler(request):
    return web.json_response({"ok": True, "version": __version__, **tiers.capabilities()})


def register(server=None) -> bool:
    """Idempotently register `/h3mv/*` routes without touching `/h3c/*`."""
    global _registered
    if server is None:
        try:
            from server import PromptServer
            server = PromptServer.instance
        except Exception:
            return False
    if server is None or not hasattr(server, "routes"):
        return False
    if getattr(server, "_h3mv_routes_registered", False):
        return False
    server.routes.get(HEALTH_ROUTE)(health_handler)
    server.routes.get(CAPABILITIES_ROUTE)(capabilities_handler)
    server._h3mv_routes_registered = True
    _registered = True
    return True
