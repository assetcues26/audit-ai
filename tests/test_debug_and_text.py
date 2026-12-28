"""Debug file (local, text only, never breaks an audit), output text rules, version check."""

import json

from fastapi.testclient import TestClient

import app as app_package
from app.core import config
from app.main import app
from app.utils.debug_file import write_debug_file
from app.utils.text import as_sentence, join_sentences, to_safe_text
from tests.conftest import TAG, audit_reply, b64, make_photo, photo_entry

client = TestClient(app)


def _case(fake_gemini):
    t1, a1 = make_photo(size=(320, 240)), make_photo(size=(320, 240))
    fake_gemini.replies["audit"] = audit_reply([
        photo_entry("TAGGING PHOTO 1", tag=TAG), photo_entry("AUDIT PHOTO 1", tag=TAG)])
    return {"CustomerId": "C-77", "TagNumber": TAG, "TaggingImages": [b64(t1)], "AuditImages": [b64(a1)]}


def test_debug_file_is_written_when_enabled(fake_gemini, fake_scan, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "AUDIT_DEBUG_FILE_ENABLED", True)
    monkeypatch.setattr(config, "AUDIT_DEBUG_DIR", tmp_path)
    body = _case(fake_gemini)
    resp = client.post("/api/audit-ai", json=body)
    assert resp.status_code == 200
    files = list(tmp_path.rglob("audit-*_*.json"))
    assert len(files) == 1
    assert files[0].name.startswith(resp.json()["request_id"])
    text = files[0].read_text(encoding="utf-8")
    record = json.loads(text)
    assert {"request", "photos", "audit_call", "recapture", "tag_reread", "final_message", "decisions",
            "response", "totals"} <= set(record)
    assert record["request"]["CustomerId"] == "C-77" and record["request"]["TagNumber"] == TAG
    assert record["audit_call"]["prompt"].startswith("You are auditing ONE physical asset and its asset tag")
    assert record["audit_call"]["reply"]["comparison"]["same_asset"] == "same"
    assert record["photos"][0]["seen"]["tag_number"] == TAG
    assert "tagnumber" in record["decisions"]
    assert body["TaggingImages"][0][:200] not in text  # no photo data


def test_debug_file_records_the_photo_notes(fake_gemini, fake_scan, monkeypatch, tmp_path):
    """A photo uploaded twice, a blurred photo and a background object that was set aside can all
    be traced in the debug file."""
    monkeypatch.setattr(config, "AUDIT_DEBUG_FILE_ENABLED", True)
    monkeypatch.setattr(config, "AUDIT_DEBUG_DIR", tmp_path)
    body = _case(fake_gemini)
    body["AuditImages"].append(body["AuditImages"][0])
    fake_gemini.replies["audit"] = audit_reply(
        [photo_entry("TAGGING PHOTO 1", tag=TAG), photo_entry("AUDIT PHOTO 1", tag=TAG),
         photo_entry("AUDIT PHOTO 2", tag=TAG, blurred=True)],
        audit={"other_objects": [{"photo": "AUDIT PHOTO 1", "object": "juice carton"}]},
    )
    assert client.post("/api/audit-ai", json=body).status_code == 200
    record = json.loads(next(tmp_path.rglob("audit-*_*.json")).read_text(encoding="utf-8"))
    assert record["repeated_photos"] == [{"photo": "A2", "same_as": "A1", "distance": 0}]
    assert [photo["seen"]["blurred"] for photo in record["photos"]] == [False, False, True]
    assert "background objects set aside=['A1: juice carton']" in record["decisions"]["assetmatch"]
    assert "blurred photos=['A2']" in record["decisions"]["assetcondition"]


def test_debug_file_is_not_written_when_disabled(fake_gemini, fake_scan, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "AUDIT_DEBUG_DIR", tmp_path)
    client.post("/api/audit-ai", json=_case(fake_gemini))
    assert list(tmp_path.rglob("*.json")) == []


def test_debug_write_failure_never_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "AUDIT_DEBUG_FILE_ENABLED", True)
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert write_debug_file({"a": b"bytes"}, blocker / "sub" / "x.json") is None


def test_debug_file_never_holds_bytes(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "AUDIT_DEBUG_FILE_ENABLED", True)
    path = write_debug_file({"photo": b"\xff\xd8 raw jpeg"}, tmp_path / "x.json")
    assert "raw jpeg" not in path.read_text(encoding="utf-8")


def test_safe_text():
    assert to_safe_text("It’s 5°C — 85%; ok") == "Its 5 degC - 85 percent, ok"
    assert to_safe_text("Line\nbreak") == "Line break"


def test_as_sentence():
    assert as_sentence("tag moved") == "Tag moved."
    assert as_sentence("1000856200 read.") == "1000856200 read."


def test_join_sentences_says_a_repeated_reason_once():
    assert join_sentences(["No tag is visible.", "no tag is visible", "The asset is fine"]) == (
        "No tag is visible. The asset is fine.")
    assert join_sentences([None, ""]) is None


def test_minimum_python_version():
    assert app_package.MIN_PYTHON == (3, 10)
