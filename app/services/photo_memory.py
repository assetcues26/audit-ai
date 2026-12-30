"""Room for opened photos: limits how much memory the photos of all audits use together.

An opened photo is many times bigger than its file: a phone photo of 12 megapixels needs up to 100 MB
while it is prepared, also when its file is under 1 MB. Photos are opened together as long as they fit
in ROOM_PIXELS. A photo that does not fit waits until another one is closed (docs/AUDIT_LOGIC.md
section 4).
"""

from __future__ import annotations

import threading
from contextlib import contextmanager

# Room for the 5 photos of an audit at about 5 megapixels each, or for two phone photos of 12 to 13
# megapixels. The preparation needs up to 8 bytes per pixel: about 210 MB when the room is full.
ROOM_PIXELS = 26_000_000

# The most pixels one photo may have. A picture with a tiny file can still need more memory than the
# server has. The barcode scan of a JPEG needs about a third of the memory of other formats.
MAX_PIXELS_JPEG = 55_000_000  # phone photos have 12 to 50 megapixels
MAX_PIXELS_OTHER = 20_000_000

_turn = threading.Lock()  # first come, first served: a waiting big photo is not overtaken by small ones
_room = threading.Condition()
_pixels_open = 0


@contextmanager
def room_for(pixels: int):
    """Wait until a photo of this many pixels fits, and keep its place until it is closed.

    A photo that is bigger than the whole room is opened alone.
    """
    global _pixels_open
    with _turn, _room:
        _room.wait_for(lambda: _pixels_open == 0 or _pixels_open + pixels <= ROOM_PIXELS)
        _pixels_open += pixels
    try:
        yield
    finally:
        with _room:
            _pixels_open -= pixels
            _room.notify_all()
