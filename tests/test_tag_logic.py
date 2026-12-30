"""Tag number rules: decode first, vision second, compared in code (docs/AUDIT_LOGIC.md, section 5)."""

from app.core.constants import FAIL, PASS, REVIEW
from app.services.tag_logic import (
    DECODE, VISION, TagReading, decide_tag_number, different_maker_codes, edit_distance, is_tag_like,
    maker_codes, numbers_match, reading_source, set_aside_in_both, split_other_codes, two_tags,
)

TAG = "1000856200"


def R(value, source=DECODE, photo="tagging photo 1"):
    return TagReading(value, source, photo)


def decide(tagging, audit, registered=None, tv=True, av=True):
    return decide_tag_number(
        tagging, audit, registered=registered, tagging_tag_visible=tv, audit_tag_visible=av
    )


class TestMakerCodes:
    def test_letters_and_digits_only_in_capitals(self):
        assert maker_codes(["3klmnp7", "3KLMNP7"], []) == ["3KLMNP7"]
        for other in ("https://example.com/3KLMNP7", "www.example.com/12", "5397184000000", "KEYBOARD", "A12", "AB 12345", "", None):
            assert maker_codes([other], []) == []

    def test_only_the_first_of_several_values_counts(self):
        assert maker_codes(["5CD1111AAA,1A2B3CD#ABC,15-xx0000AA"], []) == ["5CD1111AAA"]

    def test_the_asset_tag_is_never_a_maker_code(self):
        assert maker_codes(["AB12345", "CD67890", "3KLMNP7"], ["ab12345"]) == ["3KLMNP7"]
        assert maker_codes(["3KLMNP7"], [TAG, None, "Not readable"]) == ["3KLMNP7"]

    def test_different_codes(self):
        assert different_maker_codes(["3KLMNP7"], ["3KLMNP8"]) == ("3KLMNP7", "3KLMNP8")  # a scan is exact
        assert different_maker_codes(["3KLMNP7"], ["3KLMNP7"]) is None
        assert different_maker_codes(["3KLMNP7", "A1B2C3D4"], ["3KLMNP7", "Z9Y8X7W6"]) is None  # one in common
        assert different_maker_codes(["3KLMNP7"], ["5CD1111AAA"]) is None  # another kind of code
        assert different_maker_codes(["3KLMNP7"], []) is None and different_maker_codes([], ["3KLMNP7"]) is None


class TestTable:
    def test_decode_decode_same_passes(self):
        d = decide([R(TAG)], [R(TAG, photo="audit photo 2")])
        assert d.status == PASS
        assert d.reason == "The tag number is the same in the tagging photos and the audit photos."

    def test_decode_decode_one_character_off_fails(self):
        d = decide([R(TAG)], [R("1000856201")])
        assert d.status == FAIL
        assert d.reason == (
            "The tag number does not match: the tagging photos show 1000856200, "
            "but the audit photos show 1000856201.")

    def test_decode_vision_one_character_off_is_review(self):
        d = decide([R(TAG)], [R("1000856208", VISION)])
        assert d.status == REVIEW
        assert d.reason == (
            "The tag numbers differ by one character: 1000856200 in the tagging photos and 1000856208 "
            "in the audit photos. Please check the tag.")

    def test_vision_vision_two_characters_off_is_review(self):
        d = decide([R(TAG, VISION)], [R("1000856288", VISION)])
        assert d.status == REVIEW
        assert "two characters" in d.reason

    def test_clearly_different_with_vision_fails(self):
        assert decide([R(TAG, VISION)], [R("2000999911")]).status == FAIL

    def test_different_length_fails(self):
        assert decide([R(TAG)], [R("100085620", VISION)]).status == FAIL

    def test_zero_run_tolerance_for_vision_reads(self):
        assert decide([R("1000006295")], [R("10000006295", VISION)]).status == PASS

    def test_no_zero_run_tolerance_between_two_decodes(self):
        assert decide([R("1000006295")], [R("10000006295")]).status == FAIL

    def test_second_code_in_the_same_photo_does_not_stop_a_match(self):
        d = decide([R("8901234567890"), R(TAG)], [R(TAG, photo="audit photo 1")])
        assert d.status == PASS


class TestUnreadable:
    def test_audit_tag_visible_but_unreadable_fails(self):
        d = decide([R(TAG)], [], av=True)
        assert d.status == FAIL
        assert d.reason == "The tag in the audit photos could not be read. Upload a clear close-up of the tag."
        assert d.audit == "Not readable"

    def test_no_audit_tag_fails(self):
        d = decide([R(TAG)], [], av=False)
        assert d.status == FAIL
        assert d.reason == "No tag could be seen clearly in the audit photos. Upload a close-up of the tag."

    def test_tagging_unreadable_without_registered_is_review(self):
        d = decide([], [R(TAG)], tv=True)
        assert d.status == REVIEW
        assert d.reason == (
            "The tag number in the tagging photos could not be read, so it could not be compared with the tag at audit.")
        assert (d.tagging, d.audit) == ("Not readable", TAG)

    def test_tagging_unreadable_with_registered_uses_registered(self):
        assert decide([], [R(TAG)], registered=TAG).status == PASS
        assert decide([], [R("1000856201")], registered=TAG).status == FAIL

    def test_no_tag_at_tagging_is_not_checked(self):
        """Some assets have no tag when they are tagged: whatever the audit photos show, nothing is compared."""
        two_tags_at_audit = [R(TAG, photo="audit photo 1"), R("2000999911", photo="audit photo 2")]
        for audit, visible, shown in (
            ([R(TAG)], True, TAG), ([], True, "Not readable"), ([], False, "Not clearly visible"),
            (two_tags_at_audit, True, TAG),
        ):
            d = decide([], audit, tv=False, av=visible)
            assert d.status is None
            assert d.reason == "No tag could be seen clearly in the tagging photos, so the tag was not checked."
            assert (d.tagging, d.audit) == ("Not clearly visible", shown)

    def test_no_tag_at_tagging_still_compares_the_audit_tag_with_a_registered_number(self):
        d = decide([], [R(TAG)], registered=TAG, tv=False)
        assert (d.status, d.tagging, d.audit) == (PASS, "Not clearly visible", TAG)
        assert d.reason == (
            "The tag number in the audit photos matches the registered tag number. "
            "No tag could be seen clearly in the tagging photos.")
        d = decide([], [R("2000999911")], registered=TAG, tv=False)
        assert (d.status, d.tagging) == (FAIL, "Not clearly visible")
        assert decide([], [R("1000856208", VISION)], registered=TAG, tv=False).status == REVIEW

    def test_no_tag_at_tagging_and_no_number_at_audit_is_not_checked_with_a_registered_number(self):
        for visible in (True, False):
            assert decide([], [], registered=TAG, tv=False, av=visible).status is None

    def test_unreadable_tagging_tag_is_not_a_missing_one(self):
        d = decide([], [], tv=True, av=False)
        assert d.reason == "No tag could be seen clearly in the audit photos. Upload a close-up of the tag."
        assert (d.status, d.tagging, d.audit) == (FAIL, "Not readable", "Not clearly visible")

    def test_unreadable_tag_at_both_times_is_shown_for_both(self):
        d = decide([], [], tv=True, av=True)
        assert (d.status, d.tagging, d.audit) == (FAIL, "Not readable", "Not readable")
        assert d.reason == "The tag in the audit photos could not be read. Upload a clear close-up of the tag."

    def test_tagging_value_is_never_empty_when_audit_shows_two_tags(self):
        two = [R("10000001"), R("20000002", photo=2)]
        d = decide([], two, tv=True)
        assert (d.status, d.tagging, d.audit) == (FAIL, "Not readable", "10000001 and 20000002")
        d = decide([], two, registered="10000001", tv=False)
        assert (d.status, d.tagging, d.audit) == (FAIL, "Not clearly visible", "10000001 and 20000002")

    def test_date_stamp_is_never_a_tag(self):
        d = decide([R(TAG)], [R("22-Oct-2026", VISION)], av=True)
        assert d.status == FAIL
        assert "could not be read" in d.reason


class TestRegistered:
    def test_audit_decode_differs_from_registered_fails(self):
        d = decide([R(TAG)], [R("1000856201")], registered=TAG)
        assert d.status == FAIL
        assert d.reason == (
            "The tag number does not match: the registered tag number is 1000856200, "
            "but the audit photos show 1000856201.")

    def test_audit_vision_near_miss_of_registered_is_review(self):
        d = decide([R(TAG)], [R("1000856208", VISION)], registered=TAG)
        assert d.status == REVIEW
        assert d.reason == (
            "The tag number in the audit photos (1000856208) differs from the registered tag number "
            "(1000856200) by one character. Please check the tag.")

    def test_all_three_match(self):
        d = decide([R(TAG)], [R(TAG)], registered=TAG)
        assert d.status == PASS
        assert d.reason == (
            "The tag number is the same in the tagging photos and the audit photos, "
            "and it matches the registered tag number.")

    def test_audit_matches_registered_but_tagging_differs_is_review(self):
        d = decide([R("1000999911")], [R(TAG, photo="audit photo 1")], registered=TAG)
        assert d.status == REVIEW
        assert d.reason == (
            "The tag number in the audit photos matches the registered tag number 1000856200, "
            "but the tagging photos show 1000999911. Please check the tagging record of this asset.")


class TestTwoTags:
    """Two clearly different tag numbers in the photos of one slot always fail."""

    def test_two_different_numbers_in_two_photos(self):
        assert two_tags([R("10000142", photo="t 1"), R("10001882", photo="t 2")]) is not None
        assert two_tags([R("10000142", VISION, photo="t 1"), R("10001882", VISION, photo="t 2")]) is not None

    def test_near_miss_with_a_read_is_one_tag_misread(self):
        assert two_tags([R(TAG, photo="a 1"), R("1000856208", VISION, photo="a 2")]) is None

    def test_two_decodes_one_character_apart_are_two_tags(self):
        assert two_tags([R(TAG, photo="a 1"), R("1000856201", photo="a 2")]) is not None

    def test_two_values_from_the_same_photo_are_not_two_tags(self):
        assert two_tags([R("10000142", photo="t 1"), R("10001882", VISION, photo="t 1")]) is None

    def test_tagging_photos_with_two_tag_numbers_fail(self):
        tagging = [R("10000142", VISION, photo="tagging photo 1"), R("10001882", VISION, photo="tagging photo 2")]
        d = decide(tagging, [R("10000142", photo="audit photo 1")], registered="10000142")
        assert d.status == FAIL
        assert d.reason == (
            "The tagging photos show two different tag numbers (10000142 and 10001882). "
            "The tagging record of this asset needs to be corrected.")
        assert (d.tagging, d.audit) == ("10000142 and 10001882", "10000142")

    def test_audit_photos_with_two_tag_numbers_fail_first(self):
        tagging = [R("10000142", photo="tagging photo 1"), R("10001882", photo="tagging photo 2")]
        audit = [R("10000142", photo="audit photo 1"), R("10009999", photo="audit photo 2")]
        d = decide(tagging, audit)
        assert d.status == FAIL
        assert d.reason == (
            "The audit photos show two different tag numbers (10000142 and 10009999). "
            "Upload photos of one asset only.")

    def test_makers_barcode_is_not_a_second_tag(self):
        audit = [R("5CD2479STB", photo="audit photo 1"), R("10000058", VISION, photo="audit photo 2")]
        d = decide([R("10000058", VISION)], audit)
        assert d.status == PASS


class TestOtherCodes:
    """A maker's barcode beside the asset tag: the check passes on the tag number only."""

    def test_maker_barcode_is_set_aside(self):
        kept, others = split_other_codes([R("5CD2479STB"), R("10000058", VISION)])
        assert [r.value for r in kept] == ["10000058"]
        assert [r.value for r in others] == ["5CD2479STB"]

    def test_tag_passes_on_the_read_number_and_the_other_code_is_only_logged(self):
        d = decide([R("10000058", VISION)], [R("5CD2479STB"), R("10000058", VISION)])
        assert d.status == PASS
        assert (d.tagging, d.audit) == ("10000058", "10000058")
        assert "other codes set aside=['5CD2479STB (decode, tagging photo 1)']" in d.detail

    def test_code_set_aside_at_tagging_is_set_aside_at_audit_too(self):
        # The audit tag is too blurry to read: the maker's code there is not taken as the tag.
        d = decide([R("5CD2479STB"), R("10000058", VISION)], [R("5CD2479STB", photo="audit photo 2")])
        assert d.status == FAIL
        assert d.reason == "The tag in the audit photos could not be read. Upload a clear close-up of the tag."
        assert (d.tagging, d.audit) == ("10000058", "Not readable")

    def test_code_set_aside_at_audit_is_set_aside_at_tagging_too(self):
        d = decide([R("5CD2479STB")], [R("5CD2479STB", photo="audit photo 2"), R("10000058", VISION, photo="audit photo 2")])
        assert d.status == REVIEW
        assert "tagging photos could not be read" in d.reason
        assert d.audit == "10000058"

    def test_scan_equal_to_the_registered_number_is_never_set_aside(self):
        # Gemini misreads the tagging tag (3 characters off), but the scan equals the TagNumber.
        d = decide([R("10000058"), R("1000856", VISION)], [R("10000058", photo="audit photo 2")],
                   registered="10000058")
        assert d.status == PASS
        assert (d.tagging, d.audit) == ("10000058", "10000058")

    def test_a_slot_with_its_own_read_keeps_judging_its_own_codes(self):
        tagging = [R("10000058"), R("10000059", VISION)]
        audit = [R("10000058", photo="audit photo 2"), R("1000856", VISION, photo="audit photo 2")]
        kept_tagging, kept_audit, others = set_aside_in_both(tagging, audit)
        assert [r.value for r in kept_tagging] == ["10000058", "10000059"]  # its own read accepted the scan
        assert [r.value for r in kept_audit] == ["1000856"]
        assert [r.value for r in others] == ["10000058"]

    def test_same_maker_code_in_both_slots_never_passes_two_different_tags(self):
        d = decide([R("5CD2479STB"), R("10000058", VISION)], [R("5CD2479STB"), R("10000912", VISION)])
        assert d.status == FAIL
        assert d.reason == (
            "The tag number does not match: the tagging photos show 10000058, but the audit photos show 10000912.")

    def test_scan_of_the_tag_is_used_when_the_read_is_a_character_or_two_off(self):
        d = decide([R(TAG)], [R(TAG), R("1000856208", VISION)])
        assert d.status == PASS and d.audit == TAG
        assert split_other_codes([R(TAG), R("100085620", VISION)])[1] == []  # a dropped digit

    def test_scan_with_the_same_form_as_the_read_number_is_still_the_tag(self):
        # The scan and the read disagree, but the scan looks like a tag number: the scan decides.
        d = decide([R(TAG)], [R("1000999911"), R(TAG, VISION)])
        assert d.status == FAIL
        assert d.reason == (
            "The tag number does not match: the tagging photos show 1000856200, but the audit photos show 1000999911.")

    def test_nothing_is_set_aside_without_a_read_or_without_a_scan(self):
        assert split_other_codes([R("5CD2479STB")])[1] == []
        assert split_other_codes([R("10000058", VISION)])[1] == []
        assert decide([R("5CD2479STB")], [R("5CD2479STB")]).status == PASS  # no read to compare with


class TestHelpers:
    def test_tag_like(self):
        assert is_tag_like(TAG)
        assert is_tag_like("FA/012864")
        assert not is_tag_like("https://m.example.com/x")
        assert not is_tag_like("S3")
        assert not is_tag_like("19/09/2026")

    def test_printed_code_rule(self):
        assert numbers_match("40000456", "JLHL-DOM40000456", exact=False)
        assert not numbers_match("40000456", "40000456-1/40000457", exact=False)

    def test_edit_distance(self):
        assert edit_distance("5CD2479STB", "5CD2479STB") == 0
        assert edit_distance("5CD2479STB", "5CD2479ST8") == 1
        assert edit_distance("5CD2479STB", "5CD2479") == 3

    def test_reading_source(self):
        readings = [R(TAG), R(TAG, VISION), R("10000058", VISION)]
        assert reading_source(TAG, readings) == "decoded"
        assert reading_source("10000058", readings) == "vision"
        assert reading_source("Not readable", readings) is None
        assert reading_source(None, readings) is None

    def test_reasons_never_name_the_reader(self):
        for d in (
            decide([R(TAG)], [R("1000856208", VISION)]),
            decide([R(TAG)], [R("1000856201")]),
            decide([R(TAG)], [], av=True),
            decide([], [R(TAG)], tv=False),
            decide([], [], tv=False, av=False),
            decide([], [], tv=False, av=True),
            decide([R("10000142", photo="t 1"), R("10001882", photo="t 2")], [R("10000142")]),
        ):
            low = d.reason.lower()
            assert all(word not in low for word in ("zxing", "gemini", "decode", "vision", "scan"))
