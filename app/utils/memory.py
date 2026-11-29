"""
Return freed heap memory to the operating system.

The detector and OCR engines allocate large temporary buffers per image.
glibc keeps freed memory in its arenas, so the process size ratchets up
over time (measured: +370 MB over 30 varied images, removed by malloc_trim).
Calling this after each image scan / periodically during video keeps the
resident size close to what is actually in use. No-op off Linux/glibc.
"""
import ctypes
import gc

try:
    _libc = ctypes.CDLL("libc.so.6")
    _trim = _libc.malloc_trim
except (OSError, AttributeError):
    _trim = None


def release_memory():
    gc.collect()
    if _trim is not None:
        try:
            _trim(0)
        except Exception:
            pass
