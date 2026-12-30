"""Photo preparation: resize, blank gate, EXIF orientation, reused-photo fingerprint."""

from io import BytesIO

import pytest
from PIL import Image

from app.core import config
from app.core.constants import AUDIT, TAGGING
from app.services import image_prep
from app.services.image_hash import find_repeated_photos, find_reused_photos
from app.services.image_prep import Photo, prepare_photo
from tests.conftest import make_photo, png_header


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


def saved_as(kind: str, mode: str) -> bytes:
    out = BytesIO()
    image = Image.open(BytesIO(make_photo(size=(320, 240)))).convert(mode)
    more = {"save_all": True, "append_images": [image.copy()]} if kind == "MPO" else {}
    image.save(out, format=kind, **more)
    return out.getvalue()


def test_a_picture_with_too_many_pixels_is_dropped_before_it_is_opened():
    # These files hold no picture at all. Without the limit the answer would be "not a readable image".
    p = prepared(png_header(5000, 4001))
    assert p.open_error == "larger than 20 megapixels"
    assert not p.opened
    assert prepared(png_header(5000, 4000)).open_error == "not a readable image"


def test_the_usual_phone_photos_are_under_the_jpeg_limit():
    for size in ((4032, 3024), (8064, 6048), (8160, 6120), (8192, 6144)):  # 12, 48 and 50 megapixels
        assert size[0] * size[1] < image_prep.MAX_PIXELS_JPEG


@pytest.mark.parametrize("kind, mode, limit", [
    ("JPEG", "RGB", "jpeg"), ("JPEG", "L", "jpeg"), ("MPO", "RGB", "jpeg"),
    ("JPEG", "CMYK", "other"), ("PNG", "RGB", "other"), ("PNG", "RGBA", "other"), ("WEBP", "RGB", "other"),
])
def test_which_limit_counts_for_which_format(monkeypatch, kind, mode, limit):
    data = saved_as(kind, mode)
    assert prepared(data).opened
    monkeypatch.setattr(image_prep, "MAX_PIXELS_JPEG", 2_000_000 if limit == "other" else 0)
    monkeypatch.setattr(image_prep, "MAX_PIXELS_OTHER", 2_000_000 if limit == "jpeg" else 0)
    assert prepared(data).open_error == "larger than 0 megapixels"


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


def test_photo_uploaded_twice_in_one_set_is_found_even_after_re_saving():
    original = make_photo(size=(640, 480), shapes_seed=3)
    resaved = BytesIO()
    Image.open(BytesIO(original)).save(resaved, format="JPEG", quality=60)
    photos = [
        prepared(original, TAGGING, 1),  # the same picture at the other time: the reused-photo check's job
        prepared(make_photo(size=(640, 480), shapes_seed=4), AUDIT, 1),
        prepared(original, AUDIT, 2),
        prepared(resaved.getvalue(), AUDIT, 3),  # audit photo 2 again, re-saved
    ]
    found = find_repeated_photos(photos)
    assert [(later.short_id, earlier.short_id) for later, earlier, _ in found] == [("A3", "A2")]


def test_blank_photos_are_not_reported_as_the_same_picture():
    black = make_photo(color=(0, 0, 0))
    assert find_repeated_photos([prepared(black, AUDIT, 1), prepared(black, AUDIT, 2)]) == []


def test_repeated_photo_check_follows_the_reused_photo_switch(monkeypatch):
    data = make_photo(size=(320, 240))
    photos = [prepared(data, TAGGING, 1), prepared(data, TAGGING, 2)]
    assert [(later.short_id, earlier.short_id, d) for later, earlier, d in find_repeated_photos(photos)] == [
        ("T2", "T1", 0)]
    monkeypatch.setattr(config, "REUSED_PHOTO_CHECK_ENABLED", False)
    assert find_repeated_photos(photos) == []
