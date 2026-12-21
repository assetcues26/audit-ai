"""Photo preparation: resize, blank gate, EXIF orientation, reused-photo fingerprint."""

from io import BytesIO

from PIL import Image

from app.core import config
from app.core.constants import AUDIT, TAGGING
from app.services.image_hash import find_reused_photos
from app.services.image_prep import Photo, prepare_photo
from tests.conftest import make_photo


def prepared(data, slot=TAGGING, number=1):
    return prepare_photo(Photo(slot=slot, number=number, original=data))


def test_large_photo_is_resized_to_the_max_edge():
    p = prepared(make_photo(size=(2000, 1500)))
    assert max(p.resized_size) == config.IMAGE_MAX_EDGE
    assert Image.open(BytesIO(p.jpeg)).format == "JPEG"
    assert p.original_size == (2000, 1500)


def test_small_photo_keeps_its_size():
    p = prepared(make_photo(size=(320, 240)))
    assert p.resized_size == (320, 240)


def test_black_and_flat_frames_are_blank():
    assert prepared(make_photo(color=(0, 0, 0))).blank_reason.startswith("unlit frame")
    assert prepared(make_photo(color=(200, 200, 200))).blank_reason.startswith("flat frame")
    assert prepared(make_photo()).blank_reason is None


def test_unreadable_and_oversized_files(monkeypatch):
    assert prepared(b"not an image").open_error == "not a readable image"
    monkeypatch.setattr(config, "MAX_IMAGE_MB", 0)
    assert prepared(make_photo(size=(320, 240))).open_error == "larger than 0 MB"


def test_exif_orientation_is_applied():
    image = Image.frombytes("RGB", (400, 200), bytes(range(256)) * (400 * 200 * 3 // 256) + bytes(400 * 200 * 3 % 256))
    exif = image.getexif()
    exif[0x0112] = 6  # rotate 90 degrees
    out = BytesIO()
    image.save(out, format="JPEG", exif=exif)
    p = prepared(out.getvalue())
    assert p.resized_size == (200, 400)


def test_reused_photo_is_found_even_after_re_saving():
    original = make_photo(size=(640, 480), shapes_seed=3)
    resaved = BytesIO()
    Image.open(BytesIO(original)).save(resaved, format="JPEG", quality=60)
    photos = [
        prepared(original, TAGGING, 1),
        prepared(make_photo(size=(640, 480), shapes_seed=4), TAGGING, 2),
        prepared(resaved.getvalue(), AUDIT, 1),
        prepared(make_photo(size=(640, 480), shapes_seed=5), AUDIT, 2),
    ]
    found = find_reused_photos(photos)
    assert [(a.short_id, t.short_id) for a, t, _ in found] == [("A1", "T1")]


def test_reused_photo_check_can_be_switched_off(monkeypatch):
    data = make_photo(size=(320, 240))
    monkeypatch.setattr(config, "REUSED_PHOTO_CHECK_ENABLED", False)
    assert find_reused_photos([prepared(data, TAGGING, 1), prepared(data, AUDIT, 1)]) == []
