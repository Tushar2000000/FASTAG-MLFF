"""
Reject oversized uploads from the Content-Length header, before the body
is received and spooled to disk. The streaming copy in image_io /
video_jobs still enforces the exact limit for requests without the header.
"""
import json

from app.services.anpr_config import IMAGE_MAX_BYTES, MB, VIDEO_MAX_BYTES

_MULTIPART_OVERHEAD = 1 * MB
_LIMITS = {
    "/scan-video": (VIDEO_MAX_BYTES, "VIDEO_TOO_LARGE", "Video"),
    "/scan-image": (IMAGE_MAX_BYTES, "IMAGE_TOO_LARGE", "Image"),
    "/scan-vehicle": (IMAGE_MAX_BYTES, "IMAGE_TOO_LARGE", "Image"),
    "/upload": (IMAGE_MAX_BYTES, "IMAGE_TOO_LARGE", "Image"),
}


class UploadSizeLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("method") == "POST":
            rule = _LIMITS.get(scope.get("path", "").rstrip("/") or "/")
            if rule:
                limit, code, kind = rule
                length = None
                for name, value in scope.get("headers", []):
                    if name == b"content-length":
                        try:
                            length = int(value)
                        except ValueError:
                            pass
                        break
                if length is not None and length > limit + _MULTIPART_OVERHEAD:
                    body = json.dumps({"success": False, "error_code": code,
                                       "message": f"{kind} file is larger than {limit // MB} MB."}).encode()
                    await send({"type": "http.response.start", "status": 413,
                                "headers": [(b"content-type", b"application/json"),
                                            (b"content-length", str(len(body)).encode()),
                                            (b"connection", b"close")]})
                    await send({"type": "http.response.body", "body": body})
                    return
        await self.app(scope, receive, send)
