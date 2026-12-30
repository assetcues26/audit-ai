# audit-ai-singlecall

FastAPI service that audits a physical asset with **one Gemini call** (plus one small call when a tag
number was read but not scanned). It compares the photos taken when the asset was **tagged** with photos taken
later at **audit**, and reports:

- whether the tag number is the same
- whether the tag has moved
- whether the label has been tampered with
- whether it is the same asset, with the same brand
- what changed in the asset's condition
- whether the asset fits its registered name (only when `AssetName` is sent)
- upload problems: an unreadable, blank or blurred photo, a photo of another object, a reused tagging photo, the
  same photo uploaded twice

It has no database and no cache: every request is analysed from scratch.

The rules behind every verdict, and every message, are in [docs/AUDIT_LOGIC.md](docs/AUDIT_LOGIC.md).

## Setup

Run everything from this folder (`audit-ai-singlecall/`). Works with Python 3.11 or newer.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # on Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env                # then put your GEMINI_API_KEY in .env
```

## Run

```powershell
uvicorn app.main:app --reload --port 8001     # POST http://localhost:8001/api/audit-ai
python -m pytest tests/                       # Gemini and zxing are faked: no API key needed
```

With `PROMPT_HOT_RELOAD=true`, edits to `app/prompts/md/*.md` take effect without a restart.

`GET http://localhost:8001/api/health` answers `{"status": "healthy", "service": "audit-ai-singlecall"}`.

## The request: one URL, JSON or form-data

`POST /api/audit-ai`. The server picks the format by `Content-Type`.

| Field | Required | Notes |
|---|---|---|
| `TaggingImages` | yes | 1 or 2 photos taken at tagging time |
| `AuditImages` | yes | 1 to 3 photos taken at audit time |
| `TagNumber` | no | the registered tag number; compared in code, never sent to Gemini |
| `AssetName` | no | the registered asset name; adds the `assetname` check |
| `AssetDescription` | no | helps Gemini understand `AssetName`; ignored without it |
| `CustomerId` | no | returned as sent and written to the logs |

Keys are case-insensitive: `TaggingImages`, `taggingimages` and `tagging_images` all work. The photos can be in
any order, and the app does not need to say which photo is the tag. The request carries no flags, and any other
key is ignored.

**Size limits:** each photo at most 10 MB and 55 megapixels (20 for other formats than JPEG), and the whole request
at most 25 MB.

**Postman, form-data:** add a key `TaggingImages` of type **File** for each tagging photo (repeat the key), do the
same with `AuditImages`, and add the other fields as text keys.

**Postman, raw JSON:**
```json
{
  "CustomerId": "C-1001",
  "AssetName": "Steel cupboard",
  "AssetDescription": "Grey 2 door almirah",
  "TagNumber": "1000856200",
  "TaggingImages": ["<base64>", "<base64>"],
  "AuditImages": ["<base64>", "<base64>"]
}
```

## The response

```json
{
  "CustomerId": "C-1001",
  "checks": {
    "tagnumber":   {"status": "PASS", "registered": "1000856200", "tagging": "1000856200", "audit": "1000856200", "tagging_source": "decoded", "audit_source": "decoded", "reason": "The tag number is the same in the tagging photos and the audit photos, and it matches the registered tag number."},
    "tagposition": {"status": "FAIL", "tagging": "On the front of the left door, in the top-left corner", "audit": "On the left side panel, near the bottom edge", "reason": "The tag has moved since tagging. At tagging it was on the front of the left door, in the top-left corner, and at audit it is on the left side panel, near the bottom edge."},
    "tagtamper":   {"status": "PASS", "tagging": "Intact", "audit": "Slightly faded", "reason": "The tag label is the same as at tagging and shows no signs of tampering."},
    "assetmatch":  {"status": "PASS", "tagging": "Grey steel 2-door cupboard", "audit": "Grey steel 2-door cupboard", "reason": "..."},
    "brandmodel":  {"status": "PASS", "tagging": "GODREJ", "audit": "GODREJ", "reason": "The brand is the same at tagging and at audit."},
    "assetcondition": {
      "status": "FAIL",
      "tagging": {"grade": "Good", "condition_score": 8, "summary": "..."},
      "audit":   {"grade": "Fair", "condition_score": 6, "summary": "..."},
      "damage_items": [{"location": "front door, lower half", "type": "dent", "severity": "moderate", "change": "new", "description": "a dent about the size of a coin on the lower half of the front door"}],
      "reason": "The asset has new damage since tagging: a dent about the size of a coin on the lower half of the front door."
    },
    "assetname":   {"status": "PASS", "registered": "Steel cupboard", "tagging": "Grey steel 2-door cupboard", "audit": "Grey steel 2-door cupboard", "reason": "The asset in the photos matches the registered asset name (Steel cupboard)."},
    "recapture": null
  },
  "upload_issues": [],
  "finalverdict": "FAIL",
  "finalverdict_reason": ["tagposition", "assetcondition"],
  "msg": "The tag has moved since tagging. At tagging it was on the front of the left door, in the top-left corner, and at audit it is on the left side panel, near the bottom edge. The asset has new damage since tagging: a dent about the size of a coin on the lower half of the front door.",
  "error": null,
  "request_id": "audit-3f9c2a1b",
  "timings_ms": {"prep": 210, "gemini": 6400, "zxing_wait": 0, "verdict": 1, "total": 6620},
  "llm_usage": {
    "llm_calls": 1,
    "input_tokens": 5400,
    "output_tokens": 820,
    "calls": [{"label": "audit", "input_tokens": 5400, "output_tokens": 820, "ms": 6390}]
  }
}
```

The times and token counts above are only examples.

| Field | Meaning |
|---|---|
| `assetname` | in the response only when `AssetName` was sent |
| `tagging_source`, `audit_source` | on the `tagnumber` check: `decoded` (from a scanned barcode) or `vision` (read from the printed digits); `null` when there is no number |
| `finalverdict` | `PASS`, `REVIEW` or `FAIL`: the worst status across all checks |
| `finalverdict_reason` | the keys of every check that did not pass, plus `reused_photo` or `checks_incomplete` |
| `msg` | the reasons, as plain sentences; `null` on PASS |
| `error` | set only when a Gemini call failed, which is a processing problem, not a verdict. A short code, for example `AUDIT_CALL_FAILED: API_FAILURE` |
| `request_id` | a made-up id; the same id is in the logs |
| `timings_ms` | the time of each step, in milliseconds |
| `llm_usage` | the number of Gemini calls and their tokens, in total and per call |

When no audit runs, the answer is `{"error": "...", "msg": "..."}` with one of these:

| HTTP | `error` | When |
|---|---|---|
| 400 | `BAD_REQUEST` | no photos, more than 2 tagging or 3 audit photos, a body that is not JSON or form-data, or a broken form-data body |
| 413 | `PAYLOAD_TOO_LARGE` | the whole request is larger than 25 MB |
| 504 | `AUDIT_TIMEOUT` | the audit took longer than 120 seconds |

## How it works

1. **Photos are prepared on the server:** resized to 896 px, black or blank frames set aside, and each photo
   fingerprinted for the reused-photo check. zxing scans every original photo for barcodes in the background.
   When every photo of the tagging time or of the audit time is black or blank, no Gemini call is made and the
   audit fails with one clear message.
2. **One Gemini call** gets every photo, each with its label. It first describes each photo on its own, then each
   time on its own, and only then compares the two. It is never told the registered tag number.
3. **The verdict is computed in code.** The tag number comes from the scanned barcode when there is one, otherwise
   from Gemini's read of the printed digits. `TagNumber` is compared here.
4. **Optional:** with `GEMINI_FINAL_MESSAGE_ENABLED=true`, a small text-only Gemini call writes `msg` for a FAIL
   or REVIEW. If it fails, the message built in code is used.

There is 1 Gemini call per audit (none when one time has only blank photos). The final message adds 1 for a FAIL or REVIEW when it is switched on. The
recapture check adds 2 (`RECAPTURE_DETECTION_ENABLED`), and the tag re-read adds 1 or 2 (`TAG_REREAD_ENABLED`).
All three are off by default.

## Logs and the debug file

- **Terminal, for each audit:** one line saying what each photo shows, one line per step with its time, one line
  per Gemini call with its tokens, one line per decision, and one summary line.
- **Debug file:** with `AUDIT_DEBUG_FILE_ENABLED=true`, each audit also writes
  `debug/<date>/<request_id>_<time>.json`.
  - It holds the prompt, Gemini's raw reply, each decision and the response.
  - It never holds photo data.
  - The `debug/` folder is in `.gitignore`. Use it locally only.

## Settings

All settings are environment variables (or `.env`); see [.env.example](.env.example). The caller sends no flags.
Every setting is listed in [docs/AUDIT_LOGIC.md](docs/AUDIT_LOGIC.md#server-settings).

## Dependencies

- `requirements.in` lists the direct dependencies.
- `requirements.txt` pins the exact version of every library, direct and indirect. Always install from
  `requirements.txt`.

After changing `requirements.in`, regenerate `requirements.txt` in a fresh virtual environment:

```powershell
pip install -r requirements.in
pip freeze > requirements.txt
```

Keep the existing pins for libraries that are already listed unless you mean to upgrade them.
