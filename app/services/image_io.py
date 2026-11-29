"""
Safe handling of uploaded images: size limits, format validation, pixel
limits (decompression-bomb guard), EXIF orientation, and memory-bounded
loading. The original upload is stored untouched under a random name.
"""
import os
import uuid

from PIL import Image, ImageOps, UnidentifiedImageError

from app.services.anpr_config import IMAGE_MAX_BYTES, IMAGE_MAX_PIXELS, MB
from app.utils.storage import UPLOADS_DIR, ensure_dirs, remove_quietly

# Pillow only warns between MAX and 2*MAX; we enforce our own limit explicitly
# before decoding, and keep Pillow's hard stop as a backstop.
Image.MAX_IMAGE_PIXELS = IMAGE_MAX_PIXELS

ALLOWED_FORMATS = {"JPEG": ".jpg", "MPO": ".jpg", "PNG": ".png", "WEBP": ".webp", "BMP": ".bmp"}
_CHUNK = 1024 * 1024


class ImageValidationError(Exception):
    def __init__(self, code, message, http_status=400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status

    def to_response(self):
        return {"success": False, "error_code": self.code, "message": self.message}


def _looks_like_heif(path):
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
        return head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"mif1", b"msf1", b"heim", b"hevc")
    except OSError:
        return False


def inspect_image(path):
    """Validate without decoding pixel data. Returns (format, width, height)."""
    if os.path.getsize(path) == 0:
        raise ImageValidationError("INVALID_FILE", "The uploaded file is empty.")
    try:
        with Image.open(path) as img:
            fmt, (w, h) = img.format, img.size
            if fmt not in ALLOWED_FORMATS:
                raise ImageValidationError(
                    "UNSUPPORTED_FORMAT",
                    f"Unsupported image format ({fmt}). Please upload JPEG, PNG, WEBP or BMP.", 415)
            if w * h > IMAGE_MAX_PIXELS:
                raise ImageValidationError(
                    "IMAGE_TOO_LARGE",
                    f"Image is {w}x{h} ({w * h / 1e6:.1f} MP). Maximum is "
                    f"{IMAGE_MAX_PIXELS / 1e6:.0f} MP - please resize it and try again.", 413)
            img.verify()  # structural integrity check, no full decode
    except ImageValidationError:
        raise
    except Image.DecompressionBombError:
        raise ImageValidationError("IMAGE_TOO_LARGE", "Image resolution is too large to process safely.", 413)
    except UnidentifiedImageError:
        if _looks_like_heif(path):
            raise ImageValidationError(
                "UNSUPPORTED_FORMAT",
                "HEIC/HEIF photos are not supported. Please export the photo as JPEG and upload again.", 415)
        raise ImageValidationError("INVALID_FILE", "The uploaded file is not a readable image.")
    except (OSError, SyntaxError, ValueError) as e:
        raise ImageValidationError("INVALID_FILE", f"The image file is damaged or incomplete ({e}).")
    return fmt, w, h


def check_decodable(path, fmt):
    """
    Pillow's verify() does not notice a truncated JPEG. Decode it at 1/8
    scale (reads the whole file, ~1/64 of the memory of a full decode) so a
    damaged upload is rejected at upload time with a clear error.
    PNG/WEBP/BMP integrity is already covered by verify().
    """
    if fmt not in ("JPEG", "MPO"):
        return
    try:
        with Image.open(path) as img:
            w, h = img.size
            img.draft("RGB", (max(1, w // 8), max(1, h // 8)))
            img.load()
    except (OSError, ValueError, SyntaxError) as e:
        raise ImageValidationError("INVALID_FILE", f"The image file is damaged or incomplete ({e}).")


def save_image_upload(upload):
    """
    Stream an UploadFile to uploads/<uuid>.<ext>, enforcing the size limit,
    then validate it. Returns the saved path. Invalid uploads are deleted
    (they are not evidence); valid originals are kept permanently.
    """
    ensure_dirs()
    token = uuid.uuid4().hex
    part = os.path.join(UPLOADS_DIR, f"{token}.part")
    size = 0
    try:
        with open(part, "wb") as out:
            while True:
                chunk = upload.file.read(_CHUNK)
                if not chunk:
                    break
                size += len(chunk)
                if size > IMAGE_MAX_BYTES:
                    raise ImageValidationError(
                        "IMAGE_TOO_LARGE",
                        f"Image file is larger than {IMAGE_MAX_BYTES // MB} MB.", 413)
                out.write(chunk)
        fmt, _w, _h = inspect_image(part)
        check_decodable(part, fmt)
        final = os.path.join(UPLOADS_DIR, token + ALLOWED_FORMATS[fmt])
        os.replace(part, final)
        return final
    except BaseException:
        remove_quietly(part)
        raise


def load_image_rgb(path):
    """
    Decode an image (already validated) as an RGB PIL image with EXIF
    orientation applied in place. Peak memory ~ 3 bytes/pixel (<=120 MB at
    the 40 MP limit) - no extra full-size copies are made.
    """
    _fmt, w, h = inspect_image(path)
    img = Image.open(path)
    try:
        img.draft("RGB", (w, h))  # JPEG: decode straight to RGB
        img.load()
    except (OSError, ValueError) as e:
        img.close()
        raise ImageValidationError("INVALID_FILE", f"The image could not be decoded ({e}).")
    ImageOps.exif_transpose(img, in_place=True)
    if img.mode != "RGB":
        converted = img.convert("RGB")
        img.close()
        img = converted
    return img
