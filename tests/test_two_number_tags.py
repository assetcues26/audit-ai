"""Tags that show two numbers, and the second scan of enlarged photos (docs/AUDIT_LOGIC.md section 6)."""

import time
from io import BytesIO

import pytest
from PIL import Image

from app.core import config
from app.core.constants import FAIL, PASS, REVIEW
from app.services import barcode_scan
from app.services.tag_logic import DECODE, VISION, TagReading, decide_tag_number
from tests.conftest import audit_reply, b64
from tests.test_audit_api import entries, photos, post, tag_photo

QR, PRINT = "20003344", "4410-22222-XX"
OTHER_QR, OTHER_PRINT = "20007788", "4410-39517-XX"


def scan(value, photo, qr=True):
    return TagReading(value, DECODE, photo, qr=qr)


def read(value, photo):
    return TagReading(value, VISION, photo)


def decide(tagging, audit, registered=None):
    return decide_tag_number(
        tagging, audit, registered=registered, tagging_tag_visible=True, audit_tag_visible=True)


def both(qr, printed, photo):
    return [scan(qr, photo), read(printed, photo)]


class TestScannedAtBothTimes:
    def test_same_tag_passes_and_shows_the_qr_number(self):
        for audit in (both(QR, PRINT, "a 1"), both(QR, QR, "a 1")):
            d = decide(both(QR, PRINT, "t 1"), audit)
            assert (d.status, d.tagging, d.audit) == (PASS, QR, QR)

    def test_different_tags_fail(self):
        d = decide(both(QR, PRINT, "t 1"), both(OTHER_QR, OTHER_PRINT, "a 1"))
        assert (d.status, d.tagging, d.audit) == (FAIL, QR, OTHER_QR)

    def test_same_code_beside_different_numbers_is_a_review(self):
        for first, second in ((PRINT, OTHER_PRINT), ("10001882", "10000142")):
            d = decide(both("12345678901", first, "t 1"), both("12345678901", second, "a 1"))
            assert d.status == REVIEW
            assert d.reason == (
                "The number 12345678901 is the same in the tagging photos and the audit photos, but another number "
                f"on the tag is different: {first} in the tagging photos and {second} in the audit photos. "
                "Please check the tag.")

    def test_printed_number_misread_by_one_character_still_passes(self):
        assert decide(both(QR, PRINT, "t 1"), both(QR, "4410-22223-XX", "a 1")).status == PASS


class TestScannedAtOneTime:
    def test_other_time_read_as_the_qr_number_passes(self):
        assert decide(both(QR, PRINT, "t 1"), [read(QR, "a 1")]).status == PASS
        assert decide([read(QR, "t 1")], both(QR, PRINT, "a 1")).status == PASS

    def test_other_time_read_as_the_same_printed_number_is_a_review(self):
        d = decide(both(QR, PRINT, "t 1"), [read(PRINT, "a 1")])
        assert (d.status, d.tagging, d.audit) == (REVIEW, QR, PRINT)
        assert d.reason == (
            f"The tag has two numbers. The tagging photos show {QR} and {PRINT}, but only {PRINT} could be read "
            "in the audit photos. Please check the tag.")
        d = decide([read(PRINT, "t 1")], both(QR, PRINT, "a 1"))
        assert (d.status, d.tagging, d.audit) == (REVIEW, PRINT, QR)
        assert "The audit photos show" in d.reason and "in the tagging photos" in d.reason

    def test_other_time_read_as_another_number_fails(self):
        for other in (OTHER_PRINT, OTHER_QR):
            assert decide(both(QR, PRINT, "t 1"), [read(other, "a 1")]).status == FAIL

    def test_not_scanned_at_all_is_as_before(self):
        assert decide([read(PRINT, "t 1")], [read(PRINT, "a 1")]).status == PASS


class TestWhenTheReadIsReplaced:
    def test_two_photos_of_one_tag_are_not_two_tags(self):
        tagging = [*both(QR, PRINT, "t 1"), read(PRINT, "t 2")]
        d = decide(tagging, both(QR, PRINT, "a 1"))
        assert (d.status, d.tagging) == (PASS, QR)
        tagging = [*both(QR, PRINT, "t 1"), read(OTHER_PRINT, "t 2")]
        assert "two different tag numbers" in decide(tagging, both(QR, PRINT, "a 1")).reason

    def test_a_read_that_fits_the_registered_number_is_kept(self):
        d = decide(both(QR, PRINT, "t 1"), both(QR, PRINT, "a 1"), registered=PRINT)
        assert (d.status, d.tagging, d.audit) == (PASS, PRINT, PRINT)
        assert decide(both(QR, PRINT, "t 1"), both(QR, PRINT, "a 1"), registered=QR).status == PASS

    @pytest.mark.parametrize("codes", [
        [scan(QR, "t 1", qr=False)],                    # not a QR code
        [scan("9ABCD1234", "t 1")],                     # not only digits
        [scan(QR, "t 1"), scan("9ABCD1234", "t 1")],    # two codes in the photo
        [scan(QR, "t 2")],                              # found in another photo than the read
    ])
    def test_other_codes_are_set_aside_as_before(self, codes):
        d = decide([*codes, read(PRINT, "t 1")], [read(PRINT, "a 1")])
        assert (d.status, d.tagging) == (PASS, PRINT)


# --- the whole audit ---------------------------------------------------------------------------
def two_number_case(fake_gemini, tagging_read, audit_read):
    t1, t2, a1, a2 = photos(4)
    fake_gemini.replies["audit"] = audit_reply(
        entries(T1=tag_photo("TAGGING PHOTO 1", tagging_read), A2=tag_photo("AUDIT PHOTO 2", audit_read)))
    return (t1, a2), {"TaggingImages": [b64(t1), b64(t2)], "AuditImages": [b64(a1), b64(a2)]}


def test_code_found_by_the_second_scan_is_used(fake_gemini, fake_scan):
    (t1, a2), body = two_number_case(fake_gemini, PRINT, QR)
    fake_scan.set(a2, QR)
    fake_scan.set_enlarged(t1, QR)
    resp = post(body).json()
    check = resp["checks"]["tagnumber"]
    assert (check["status"], check["tagging"], check["audit"]) == ("PASS", QR, QR)
    assert (check["tagging_source"], check["audit_source"]) == ("decoded", "decoded")
    assert resp["finalverdict"] == "PASS" and resp["llm_usage"]["llm_calls"] == 1
    assert fake_scan.enlarged_calls == 2  # the two tagging photos; the audit photos had their code


def test_no_second_scan_when_both_times_have_their_code(fake_gemini, fake_scan):
    (t1, a2), body = two_number_case(fake_gemini, QR, QR)
    fake_scan.set(t1, QR)
    fake_scan.set(a2, QR)
    assert post(body).json()["finalverdict"] == "PASS"
    assert fake_scan.enlarged_calls == 0


def test_a_slow_second_scan_is_not_waited_for(fake_gemini, fake_scan, monkeypatch):
    (_t1, a2), body = two_number_case(fake_gemini, PRINT, PRINT)
    fake_scan.set(a2, QR)

    def slow(_raw):
        time.sleep(0.6)
        return [{"value": QR, "format": "QRCODE"}]

    monkeypatch.setattr(barcode_scan, "scan_enlarged", slow)
    monkeypatch.setattr(config, "BARCODE_SECOND_SCAN_WAIT_SEC", 0.1)
    resp = post(body).json()
    check = resp["checks"]["tagnumber"]
    assert (check["status"], check["tagging"], check["audit"]) == ("REVIEW", PRINT, QR)
    assert resp["timings_ms"]["zxing_wait"] < 500


def test_the_second_scan_can_be_switched_off(fake_gemini, fake_scan, monkeypatch):
    monkeypatch.setattr(config, "BARCODE_SECOND_SCAN_WAIT_SEC", 0)
    (_, _), body = two_number_case(fake_gemini, PRINT, PRINT)
    assert post(body).json()["finalverdict"] == "PASS"
    assert fake_scan.enlarged_calls == 0


# --- the scanner itself ------------------------------------------------------------------------
def test_the_enlarged_scan_reads_a_real_qr_code_and_skips_a_big_photo(monkeypatch):
    zxingcpp = pytest.importorskip("zxingcpp")
    code = Image.fromarray(zxingcpp.create_barcode(QR, zxingcpp.QRCode).to_image(scale=3))
    photo = Image.new("RGB", (900, 700), (170, 60, 60))
    photo.paste(code, (300, 200))
    out = BytesIO()
    photo.save(out, format="JPEG", quality=85)
    assert barcode_scan.scan_enlarged(out.getvalue()) == [{"value": QR, "format": "QRCODE"}]
    assert barcode_scan.scan_enlarged(b"not a photo") == []
    monkeypatch.setattr(barcode_scan, "ENLARGE_MAX_PIXELS", 1000)
    assert barcode_scan.scan_enlarged(out.getvalue()) == []
