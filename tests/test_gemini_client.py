"""Gemini client: retries, the corrective note, permanent errors, reply parsing, token records."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import gemini_client as gc
from app.utils.token_usage import start_audit_usage


def run(coro):
    return asyncio.run(coro)


def test_broken_reply_is_retried_with_the_corrective_note(fake_gemini):
    fake_gemini.replies["x"] = ["not json at all", {"ok": True}]
    result = run(gc.call_json("x", "Do it.", [], max_output_tokens=100))
    assert result.ok and result.data == {"ok": True}
    first, second = fake_gemini.calls_for("x")
    assert "RETRY" not in first["text"]
    assert "YOUR PREVIOUS REPLY COULD NOT BE USED" in second["text"]


def test_gives_up_after_all_attempts(fake_gemini):
    fake_gemini.replies["x"] = "still not json"
    result = run(gc.call_json("x", "Do it.", [], max_output_tokens=100))
    assert not result.ok
    assert result.error.startswith("INVALID_REPLY")
    assert len(fake_gemini.calls_for("x")) == 3


def test_wrong_shape_is_retried(fake_gemini):
    fake_gemini.replies["x"] = [{"other": 1}, {"photos": []}]

    def validate(data):
        if "photos" not in data:
            raise ValueError("no photos")

    result = run(gc.call_json("x", "Do it.", [], max_output_tokens=100, validate=validate))
    assert result.ok and len(fake_gemini.calls_for("x")) == 2


def test_transport_error_is_retried_unchanged(fake_gemini):
    fake_gemini.replies["x"] = [RuntimeError("connection reset"), {"ok": True}]
    result = run(gc.call_json("x", "Do it.", [], max_output_tokens=100))
    assert result.ok
    first, second = fake_gemini.calls_for("x")
    assert first["text"] == second["text"]


def test_permanent_error_is_not_retried(fake_gemini):
    class BadRequest(Exception):
        code = 400

    fake_gemini.replies["x"] = BadRequest("invalid argument")
    result = run(gc.call_json("x", "Do it.", [], max_output_tokens=100))
    assert not result.ok and len(fake_gemini.calls_for("x")) == 1


def test_images_are_sent_with_their_labels(fake_gemini):
    fake_gemini.replies["x"] = {"ok": True}
    run(gc.call_json("x", "Do it.", [gc.ImagePart("AUDIT PHOTO 2", b"jpeg")], max_output_tokens=100))
    assert fake_gemini.calls_for("x")[0]["image_labels"] == ["AUDIT PHOTO 2"]


def test_tokens_are_recorded_per_audit(fake_gemini):
    fake_gemini.replies["x"] = {"ok": True}

    async def audit():
        usage = start_audit_usage()
        await gc.call_json("x", "Do it.", [], max_output_tokens=100)
        return usage

    usage = run(audit())
    assert usage.totals()["llm_calls"] == 1
    assert usage.totals()["input_tokens"] == 1000


# --- Gemini is prepared at server start --------------------------------------------------------
def test_server_start_prepares_gemini(monkeypatch):
    prepared = []
    monkeypatch.setattr(gc, "warm_up", lambda: prepared.append(True))
    with TestClient(app) as client:  # "with" runs the server start
        assert prepared == [True]
        assert client.get("/api/health").status_code == 200
    assert prepared == [True]


def test_warm_up_makes_the_client_the_audits_use(monkeypatch):
    monkeypatch.setattr(gc, "_client", None)
    monkeypatch.setattr(gc.config, "GEMINI_API_KEY", "not-a-real-key")
    gc.warm_up()  # loads Google's library; no network call
    prepared = gc._client
    assert prepared is not None and gc._get_client() is prepared


def test_warm_up_without_a_key_does_not_stop_the_server(monkeypatch):
    monkeypatch.setattr(gc, "_client", None)
    monkeypatch.setattr(gc.config, "GEMINI_API_KEY", "")
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
    assert gc._client is None


@pytest.mark.parametrize("text, expected", [
    ('{"a": 1}', {"a": 1}),
    ('```json\n{"a": 1}\n```', {"a": 1}),
    ('Here you go: {"a": {"b": 2}} thanks', {"a": {"b": 2}}),
    ('{"a": 1, "error": "x", "AssetId": 5}', {"a": 1}),
])
def test_parse_json_reply(text, expected):
    assert gc.parse_json_reply(text) == expected


@pytest.mark.parametrize("text", ["", "no json", '{"a": [1, 2', "[1, 2]"])
def test_parse_json_reply_rejects(text):
    with pytest.raises(ValueError):
        gc.parse_json_reply(text)
