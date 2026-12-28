"""Room for opened photos (docs/AUDIT_LOGIC.md section 4): usual photos are opened together, big ones
wait, and the barcode scan opens a JPEG in black and white."""

import threading
import time
from contextlib import contextmanager
from io import BytesIO

import pytest
from PIL import Image

from app.core.constants import TAGGING
from app.services import barcode_decode, barcode_scan, image_prep, photo_memory
from app.services.image_prep import Photo, prepare_photo
from app.services.photo_memory import ROOM_PIXELS, room_for
from tests.conftest import make_photo

USUAL = 2304 * 1296
PHONE = 4000 * 3000


def most_open_at_once(*photos: int) -> int:
    """Open photos of these pixel counts, each in its own thread. Returns the most open together."""
    count = {"now": 0, "most": 0}
    lock = threading.Lock()

    def work(pixels):
        with room_for(pixels):
            with lock:
                count["now"] += 1
                count["most"] = max(count["most"], count["now"])
            time.sleep(0.1)
            with lock:
                count["now"] -= 1

    threads = [threading.Thread(target=work, args=(p,), daemon=True) for p in photos]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not any(t.is_alive() for t in threads), "a photo never got its turn"
    assert photo_memory._pixels_open == 0
    return count["most"]


def test_the_five_usual_photos_of_an_audit_are_opened_together():
    assert most_open_at_once(*[USUAL] * 5) == 5


def test_phone_photos_are_opened_two_at_a_time():
    assert most_open_at_once(*[PHONE] * 5) == 2


def test_a_photo_bigger_than_the_room_is_opened_alone():
    assert most_open_at_once(ROOM_PIXELS * 2, ROOM_PIXELS * 2, USUAL) == 1


def test_a_waiting_big_photo_is_not_overtaken_by_a_small_one():
    order = []

    def work(name, pixels):
        with room_for(pixels):
            order.append(name)

    with room_for(PHONE * 2):
        big = threading.Thread(target=work, args=("big", PHONE), daemon=True)
        big.start()
        time.sleep(0.1)
        small = threading.Thread(target=work, args=("small", 1000), daemon=True)
        small.start()
        time.sleep(0.1)
        assert order == []  # the small photo would fit, but the big one came first
    big.join(timeout=10)
    small.join(timeout=10)
    assert order == ["big", "small"]


def test_the_room_is_given_back_after_an_error():
    with pytest.raises(ValueError):
        with room_for(PHONE):
            raise ValueError("broken photo")
    assert photo_memory._pixels_open == 0


@pytest.fixture
def asked(monkeypatch):
    """The pixels that the preparation and the barcode scan asked room for."""
    pixels_asked = []

    @contextmanager
    def record(pixels):
        pixels_asked.append(pixels)
        yield

    monkeypatch.setattr(image_prep, "room_for", record)
    monkeypatch.setattr(barcode_scan, "room_for", record)
    return pixels_asked


@pytest.fixture
def scanned(monkeypatch):
    """What zxing was given: the mode and the size of each picture."""
    pictures = []

    class FakeZxing:
        def read_barcodes(self, image):
            pictures.append((image.mode, image.size))
            return []

    monkeypatch.setattr(barcode_decode, "_zxing", FakeZxing())
    return pictures


def test_the_preparation_asks_room_for_every_pixel(asked):
    prepare_photo(Photo(slot=TAGGING, number=1, original=make_photo(size=(2000, 1500))))
    assert asked == [2000 * 1500]


def test_a_jpeg_is_scanned_in_black_and_white_at_full_size(asked, scanned):
    barcode_scan.scan_bytes(make_photo(size=(1600, 1200)))
    assert scanned == [("L", (1600, 1200))]
    assert asked == [1600 * 1200]


def test_a_png_is_scanned_in_colour_as_before(asked, scanned):
    out = BytesIO()
    Image.open(BytesIO(make_photo(size=(640, 480)))).save(out, format="PNG")
    barcode_scan.scan_bytes(out.getvalue())
    assert scanned == [("RGB", (640, 480))]
    assert asked == [640 * 480]


def test_a_real_code_is_read_from_a_colour_photo():
    zxingcpp = pytest.importorskip("zxingcpp")
    code = Image.fromarray(zxingcpp.create_barcode("100000142", zxingcpp.QRCode).to_image(scale=6))
    photo = Image.new("RGB", (1200, 900), (170, 60, 60))
    photo.paste(code, (300, 200))
    out = BytesIO()
    photo.save(out, format="JPEG", quality=85)
    assert barcode_scan.scan_bytes(out.getvalue()) == [{"value": "100000142", "format": "QRCODE"}]


def test_only_a_photo_bigger_than_the_room_is_opened_at_half_size(monkeypatch):
    opened_at = []
    real_check = image_prep.is_frame_unusable

    def spy(image):
        opened_at.append(image.size)
        return real_check(image)

    monkeypatch.setattr(image_prep, "is_frame_unusable", spy)
    data = make_photo(size=(2000, 1500))
    usual = prepare_photo(Photo(slot=TAGGING, number=1, original=data))
    monkeypatch.setattr(image_prep, "ROOM_PIXELS", 2_000_000)
    huge = prepare_photo(Photo(slot=TAGGING, number=1, original=data))
    assert opened_at == [(2000, 1500), (1000, 750)]
    assert usual.original_size == huge.original_size == (2000, 1500)
    assert usual.resized_size == huge.resized_size == (896, 672)
