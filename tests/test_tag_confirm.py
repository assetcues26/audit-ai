"""A tag number that was read and not scanned passes only when the photos of that time alone show it
(docs/AUDIT_LOGIC.md section 6, services/tag_confirm.py)."""

import pytest

from app.core import config
from app.prompts.loader import load_prompt
from tests.conftest import TAG, audit_reply, b64
from tests.test_audit_api import (
    NO_AUDIT_TAG, PROCESSING, SIX_CHECKS, STANDARD_PHOTOS, TAG_CHECKS, entries, photos, post, standard_case,
    statuses, tag_photo,
)

UNREADABLE_AUDIT_TAG = "The tag in the audit photos could not be read. Upload a clear close-up of the tag."
UNREADABLE_TAGGING_TAG = (
    "The tag number in the tagging photos could not be read, so it could not be compared with the tag at audit.")


def alone(*numbers, visible=True):
    """A reply of the tag confirmation call about one photo."""
    return {"photos": [{"photo": "PHOTO 1", "tag_visible": visible, "numbers": list(numbers)}]}


def case(fake_gemini, fake_scan, *, scanned=("tagging",), registered=None, **reply):
    """The audit call reads the same number at both times. `scanned`: the times whose tag was also scanned."""
    t1, t2, a1, a2 = photos(4)
    if "tagging" in scanned:
        fake_scan.set(t1, TAG)
    if "audit" in scanned:
        fake_scan.set(a2, TAG)
    fake_gemini.replies["audit"] = audit_reply(reply.pop("photo_entries", STANDARD_PHOTOS), **reply)
    body = {"TaggingImages": [b64(t1), b64(t2)], "AuditImages": [b64(a1), b64(a2)]}
    if registered:
        body["TagNumber"] = registered
    return body, {"T1": t1, "T2": t2, "A1": a1, "A2": a2}


def labels(fake_gemini):
    return [c["label"] for c in fake_gemini.calls]


# --- the audit photos --------------------------------------------------------------------------
def test_no_tag_in_the_audit_photos_is_never_a_pass(fake_gemini, fake_scan):
    """The bug: the audit call copied the number, the place and the label of the tagging photos."""
    body, _ = case(fake_gemini, fake_scan)
    fake_gemini.replies["tag_confirm_audit"] = alone(visible=False)
    resp = post(body).json()
    assert resp["finalverdict"] == "FAIL" and resp["finalverdict_reason"] == TAG_CHECKS
    assert resp["msg"] == NO_AUDIT_TAG
    for key in TAG_CHECKS:
        assert resp["checks"][key]["status"] == "FAIL" and resp["checks"][key]["reason"] == NO_AUDIT_TAG
        assert resp["checks"][key]["audit"] == "Not clearly visible"  # nothing copied is shown
    check = resp["checks"]["tagnumber"]
    assert (check["tagging"], check["tagging_source"], check["audit_source"]) == (TAG, "decoded", None)
    assert labels(fake_gemini) == ["audit", "tag_confirm_audit"]
    assert "tag_confirm" in resp["timings_ms"] and resp["llm_usage"]["llm_calls"] == 2


@pytest.mark.parametrize("numbers", [(), ("[]",)])  # Gemini sometimes writes the empty list as text
def test_tag_that_cannot_be_read_in_the_audit_photos_alone_fails(fake_gemini, fake_scan, numbers):
    body, _ = case(fake_gemini, fake_scan)
    fake_gemini.replies["tag_confirm_audit"] = alone(*numbers)
    resp = post(body).json()
    assert resp["finalverdict"] == "FAIL" and resp["finalverdict_reason"] == ["tagnumber"]
    assert resp["msg"] == UNREADABLE_AUDIT_TAG and resp["checks"]["tagnumber"]["audit"] == "Not readable"


def test_same_number_read_again_passes(fake_gemini, fake_scan):
    body, _ = case(fake_gemini, fake_scan)
    fake_gemini.replies["tag_confirm_audit"] = alone(TAG)
    resp = post(body).json()
    assert resp["finalverdict"] == "PASS" and all(statuses(resp)[key] == "PASS" for key in SIX_CHECKS)
    assert resp["checks"]["tagnumber"]["audit_source"] == "vision" and resp["error"] is None


@pytest.mark.parametrize("number, status, words", [
    ("1000999911", "FAIL", "the tagging photos show 1000856200, but the audit photos show 1000999911"),
    ("1000856208", "REVIEW", "The tag numbers differ by one character: 1000856200"),
])
def test_another_number_read_alone_is_judged_by_the_usual_rules(fake_gemini, fake_scan, number, status, words):
    body, _ = case(fake_gemini, fake_scan)
    fake_gemini.replies["tag_confirm_audit"] = alone(number)
    check = post(body).json()["checks"]["tagnumber"]
    assert (check["status"], check["audit"]) == (status, number) and words in check["reason"]


def test_a_tag_with_two_numbers_is_confirmed_by_either(fake_gemini, fake_scan):
    body, _ = case(fake_gemini, fake_scan)
    fake_gemini.replies["tag_confirm_audit"] = alone("4410-22222-XX", TAG)
    assert post(body).json()["finalverdict"] == "PASS"


def test_a_matching_registered_number_does_not_replace_the_proof(fake_gemini, fake_scan):
    body, _ = case(fake_gemini, fake_scan, registered=TAG)
    fake_gemini.replies["tag_confirm_audit"] = alone(visible=False)
    assert post(body).json()["checks"]["tagnumber"]["status"] == "FAIL"


def test_makers_barcode_does_not_take_the_place_of_the_missing_tag(fake_gemini, fake_scan):
    body, sent = case(fake_gemini, fake_scan)
    fake_scan.set(sent["A1"], "5CD2479STB")
    fake_gemini.replies["tag_confirm_audit"] = alone(visible=False)
    resp = post(body).json()
    assert resp["msg"] == NO_AUDIT_TAG and resp["checks"]["tagnumber"]["audit"] == "Not clearly visible"


# --- the tagging photos ------------------------------------------------------------------------
@pytest.mark.parametrize("visible", [True, False])
def test_tagging_number_that_is_not_confirmed_is_a_review(fake_gemini, fake_scan, visible):
    body, _ = case(fake_gemini, fake_scan, scanned=("audit",))
    fake_gemini.replies["tag_confirm_tagging"] = alone(visible=visible)
    resp = post(body).json()
    assert resp["finalverdict"] == "REVIEW" and resp["finalverdict_reason"] == ["tagnumber"]
    assert resp["msg"] == UNREADABLE_TAGGING_TAG and resp["checks"]["tagnumber"]["tagging"] == "Not readable"


def test_registered_number_still_passes_when_the_tagging_tag_is_not_confirmed(fake_gemini, fake_scan):
    body, _ = case(fake_gemini, fake_scan, scanned=("audit",), registered=TAG)
    fake_gemini.replies["tag_confirm_tagging"] = alone(visible=False)
    resp = post(body).json()
    assert resp["finalverdict"] == "PASS" and resp["checks"]["tagnumber"]["tagging"] == "Not readable"


# --- when the call is made, and what it is given -----------------------------------------------
def test_each_time_is_sent_alone_and_nothing_is_given_away(fake_gemini, fake_scan):
    body, _ = case(fake_gemini, fake_scan, scanned=(), registered=TAG)
    tag = post(body).json()["checks"]["tagnumber"]
    assert (tag["status"], tag["tagging_source"], tag["audit_source"]) == ("PASS", "vision", "vision")
    calls = [c for c in fake_gemini.calls if c["label"].startswith("tag_confirm_")]
    assert sorted(c["label"] for c in calls) == ["tag_confirm_audit", "tag_confirm_tagging"]
    whole = next(c for c in fake_gemini.calls if c["label"] == "audit")
    pictures = {p.label: p.data for p in whole["parts"] if hasattr(p, "data")}
    for call in calls:
        slot = call["label"].rsplit("_", 1)[1].upper()
        assert call["image_labels"] == ["PHOTO 1", "PHOTO 2"]  # it does not say which time it is
        assert [p.data for p in call["parts"] if hasattr(p, "data")] == [
            pictures[f"{slot} PHOTO 1"], pictures[f"{slot} PHOTO 2"]]  # only the photos of that time
        assert call["text"] == load_prompt("tag_confirm.md")
        assert TAG not in call["text"] and call["timeout_sec"] == 10
    prompt = load_prompt("tag_confirm.md").lower()
    assert "tagging" not in prompt and "audit" not in prompt


def test_no_extra_call_when_both_tags_were_scanned(fake_gemini, fake_scan):
    assert post(standard_case(fake_gemini, fake_scan)).json()["finalverdict"] == "PASS"
    assert labels(fake_gemini) == ["audit"]


def test_no_extra_call_when_the_tag_number_does_not_pass(fake_gemini, fake_scan):
    for number in ("1000999911", "1000856208", "UNREADABLE"):
        fake_gemini.calls.clear()
        body, _ = case(fake_gemini, fake_scan, photo_entries=entries(A2=tag_photo("AUDIT PHOTO 2", number)))
        assert post(body).json()["checks"]["tagnumber"]["status"] != "PASS"
        assert labels(fake_gemini) == ["audit"]


def test_the_check_can_be_switched_off(fake_gemini, fake_scan, monkeypatch):
    monkeypatch.setattr(config, "TAG_CONFIRM_ENABLED", False)
    body, _ = case(fake_gemini, fake_scan)
    assert post(body).json()["finalverdict"] == "PASS" and labels(fake_gemini) == ["audit"]


# --- the call itself goes wrong ----------------------------------------------------------------
@pytest.mark.parametrize("reply, code", [
    (RuntimeError("boom"), "API_FAILURE"), ("not json", "INVALID_REPLY"), ({"photos": []}, "INVALID_REPLY"),
])
def test_a_failed_call_is_never_a_pass_and_never_blames_the_photos(fake_gemini, fake_scan, reply, code):
    body, _ = case(fake_gemini, fake_scan)
    fake_gemini.replies["tag_confirm_audit"] = reply
    resp = post(body).json()
    assert resp["finalverdict"] == "FAIL" and resp["finalverdict_reason"] == ["checks_incomplete"]
    assert resp["checks"]["tagnumber"]["status"] is None
    assert resp["error"] == f"TAG_CONFIRM_FAILED: {code}"
    assert resp["msg"] == f"The tag number check could not be completed. {PROCESSING}"
    assert len(fake_gemini.calls_for("tag_confirm_audit")) == 2  # one retry


def test_a_failed_call_does_not_hide_a_tag_that_is_missing_at_the_other_time(fake_gemini, fake_scan):
    body, _ = case(fake_gemini, fake_scan, scanned=())
    fake_gemini.replies["tag_confirm_tagging"] = RuntimeError("boom")
    fake_gemini.replies["tag_confirm_audit"] = alone(visible=False)
    resp = post(body).json()
    assert resp["checks"]["tagnumber"]["status"] == "FAIL" and resp["error"] is None
    assert resp["msg"] == NO_AUDIT_TAG


@pytest.mark.parametrize("reply", [
    {"photos": [{"photo": "PHOTO 9", "tag_visible": "true", "numbers": TAG}]},           # a value, not a list
    {"photos": [{"tag_visible": True, "numbers": [None, 5, {"a": 1}, "10-Oct-2026", int(TAG)]}, "x"]},
    {"photos": [{"photo": "PHOTO 1", "tag_visible": False, "numbers": ["1000 856 200"]}]},  # spaces
])
def test_values_of_the_wrong_kind_never_break_the_audit(fake_gemini, fake_scan, reply):
    body, _ = case(fake_gemini, fake_scan)
    fake_gemini.replies["tag_confirm_audit"] = reply
    resp = post(body)
    assert resp.status_code == 200 and resp.json()["checks"]["tagnumber"]["status"] == "PASS"
