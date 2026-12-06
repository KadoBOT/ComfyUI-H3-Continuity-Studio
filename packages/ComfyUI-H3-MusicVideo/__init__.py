from .h3_music_video import routes
from .h3_music_video.extension import comfy_entrypoint

routes.register()

WEB_DIRECTORY = "./web"

__all__ = ["WEB_DIRECTORY", "comfy_entrypoint"]
