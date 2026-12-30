# Audit business logic (single-call flow)

This is the single source of truth for how this service reaches its answers. Before changing behaviour:

1. Read the section your change touches.
2. In the same change, update the rule here and add a change-log line.

This service was built on 2026-12-08 as its own project. It shares no code with `audit-ai-backend`: the parts
that are the same were copied.

## 1. Design intent

- **The audit compares two moments of one asset:**
  - the tagging photos: the reference, taken when the asset was tagged
  - the audit photos: taken now, by the auditor
- **One Gemini call does all the looking.** It gets every photo once and answers every question. There is no
  sort call and no photo routing.
- **The verdict is computed in code** from Gemini's answers and the barcode scan. Gemini never decides PASS or
  FAIL.
- **FAIL whenever something is wrong,** or when the photos lack what the audit needs: no tag at audit, no asset, only
  the packaging box, two tag numbers or two objects in one slot.
- **No tag at tagging: the tag is not checked.** Some assets have no tag when they are tagged. The three tag checks are
  then not made, and the other checks decide (section 6). A tag at tagging that is missing at audit is a FAIL.
- **REVIEW is kept narrow.** It is used only for:
  - a tag number that is one or two characters off, when one of the two numbers was read from the print
  - a tag that shows two numbers, when only the number that is not at the QR code could be compared, or when that
    number is clearly different at the two times (section 6)
  - a tagging tag that is visible but cannot be read, when no `TagNumber` was sent. Blurred tagging photos in
    which no tag was seen count as this too (section 6)
  - tagging photos that do not show the asset, or do not show where the tag was placed
  - tagging photos of the asset that are all blurred, so the condition could not be compared (section 10)
  - a tag that is on the same part of the asset but at another spot on it (section 7)
  - an asset or a tag position that could not be compared
  - an asset that looks the same but has another code on its manufacturer label (section 8)
- **The tagging photos cannot be retaken.** They come from the tagging record. A message about them never asks
  for a new upload. It ends with "The tagging record of this asset needs to be corrected."
- **Messages are full sentences** that a person who has not seen the photos can understand.

## 2. The request

`POST /api/audit-ai`, as JSON (base64 photos) or form-data (files). The server picks by `Content-Type`.

| Field | Required | Rule |
|---|---|---|
| `TaggingImages` | yes | 1 or 2 photos |
| `AuditImages` | yes | 1 to 3 photos |
| `TagNumber` | no | The registered tag number. Compared in code. Never sent to Gemini. |
| `AssetName` | no | Adds the `assetname` check (section 11). |
| `AssetDescription` | no | Only helps Gemini understand `AssetName`. Ignored when `AssetName` is not sent. |
| `CustomerId` | no | Returned as sent and written to the logs. No rule uses it. |

- Keys are case-insensitive and ignore `_` and `-`. Any other key is ignored (`AuditId`, `AssetId`, flags).
- Text is put on one line and cut: `AssetName` 200 characters, `AssetDescription` 600, `TagNumber` 60,
  `CustomerId` 100.
- **Too many or no photos get HTTP 400** and no audit runs:
  - `Too many tagging images: 3 uploaded, the limit is 2.`
  - `Too many audit images: 4 uploaded, the limit is 3.`
  - `No tagging images uploaded. Upload 1 or 2 photos taken at tagging time.`
  - `No audit images uploaded. Upload 1 to 3 photos taken at audit time.`
  - `None of the audit images could be opened. Upload 1 to 3 readable photos taken at audit time.`
- **Enforced:** `core/models.py`, `services/pipeline.py`. **Pinned:** `tests/test_audit_api.py`.

## 3. Response contract

- **Order:**
  1. `CustomerId`
  2. `checks`
  3. `upload_issues`
  4. `finalverdict`, `finalverdict_reason`, `msg`, `error`
  5. `request_id`, `timings_ms`, `llm_usage` (the technical block)
- **Checks, in order:** `tagnumber`, `tagposition`, `tagtamper`, `assetmatch`, `brandmodel`, `assetcondition`,
  `assetname`, `recapture`.
  - `assetname` is in the response only when `AssetName` was sent.
  - `recapture` is `null` unless the recapture check is switched on.
- **Every check** has `status` (`PASS`/`FAIL`/`REVIEW`), `tagging`, `audit` and `reason`.
  - `tagnumber` also has `tagging_source` and `audit_source`: `decoded` (from a scanned barcode), `vision` (read
    from the print) or `null`. It has `registered` when `TagNumber` was sent.
  - `assetcondition` has a condition object for each time (`grade`, `condition_score`, `summary`) and
    `damage_items`.
  - `assetname` has `registered`: the asset name as sent.
  - `status` is `null` when the check was not made. Either the tagging photos show no tag (the three tag checks, section
    6): nothing went wrong, and the other checks decide. Or a Gemini call failed (below): then `finalverdict_reason` has
    `checks_incomplete`.
- **`finalverdict`** is the worst status (FAIL > REVIEW > PASS) across the checks and the extra reasons.
- **`finalverdict_reason`** lists the key of every check that did not pass. It is preceded by `checks_incomplete`
  or `reused_photo` when they apply. For a different asset, `assetmatch` comes first among the check keys.
- **`msg`** carries the reasons, one sentence per problem, in the same order. A sentence that several checks
  share is shown once. On PASS it is `null`.
- **Messages never name the tool that read something** (zxing, Gemini, "decoded"). The only place the response
  says where a number came from is `tagging_source` and `audit_source`.
- **Output text is plain ASCII**, restricted to the characters the consumer accepts
  (`OUTPUT_ALLOWED_CHARACTERS_ENABLED`). Messages have no `;` and no quotation marks.
- **A Gemini processing error is never a verdict.** The checks that depend on the failed call get
  `status: null`, and:
  - `finalverdict` is `FAIL`
  - `finalverdict_reason` is `checks_incomplete`
  - `msg` says "The audit could not be completed. This is a processing issue, not a problem with the uploaded
    photos."
  - `error` holds a short code: the step, then the cause. Example: `AUDIT_CALL_FAILED: API_FAILURE`.
    - Steps: `AUDIT_CALL_FAILED`, `RECAPTURE_FAILED`, `TAG_CONFIRM_FAILED`. The last one makes only `tagnumber`
      incomplete (section 6).
    - Causes: `API_FAILURE` (the call failed or timed out), `INVALID_REPLY` (the reply was not usable JSON),
      `API_LIMIT_PROTECTION` (stopped by the cost protection or the circuit breaker).
    - The technical text of the error stays in the logs and the debug file.
  - One exception: when both tags were scanned and the numbers match, `tagnumber` still passes.
- **Technical block**, in every response:
  - `request_id`: a made-up id such as `audit-3f9c2a1b`. The same id is in the logs.
  - `timings_ms`: `prep`, `gemini`, `zxing_wait`, `verdict` and `total`, in milliseconds. `recapture_wait`,
    `reread`, `tag_confirm` and `final_message` appear only when those steps ran. When a time has only black or blank photos
    (section 4), only `prep`, `verdict` and `total` appear.
  - `llm_usage`: `llm_calls`, `input_tokens`, `output_tokens`, and `calls`: one entry per Gemini call with
    `label`, `input_tokens`, `output_tokens` and `ms`. The labels are `audit`, `final_message`,
    `recapture_tagging`, `recapture_audit`, `tag_reread_tagging`, `tag_reread_audit`, `tag_confirm_tagging` and
    `tag_confirm_audit`.
- **Other answers.** When no audit runs, the answer is `{"error": "...", "msg": "..."}`:

  | HTTP | `error` | When |
  |---|---|---|
  | 400 | `BAD_REQUEST` | no photos, too many photos, a body that is not JSON or form-data, a broken form-data body |
  | 413 | `PAYLOAD_TOO_LARGE` | the whole request is larger than `MAX_REQUEST_MB` (25 MB) |
  | 504 | `AUDIT_TIMEOUT` | the audit took longer than `AUDIT_TIME_LIMIT_SEC` (120 seconds) |
  | 500 | `INTERNAL_ERROR` | an unexpected error |

- **Health route.** `GET /api/health` answers `{"status": "healthy", "service": "audit-ai-singlecall"}`.
- **Browser access (CORS).** Set by `CORS_ALLOW_ORIGINS`. `*` (the default) allows every origin. List the real
  frontend origins in production.
- **Enforced:** `services/verdict.py`, `services/pipeline.py`, `api/routes.py`. **Pinned:**
  `tests/test_audit_api.py`.

## 4. Photos

- Photos are numbered by upload order: "audit photo 2" is the second item in `AuditImages`.
- **Size limits.** Each photo at most `MAX_IMAGE_MB` (10 MB), and at most 55 megapixels for a JPEG or 20 megapixels
  for any other format and for a CMYK JPEG (`MAX_PIXELS_JPEG` and `MAX_PIXELS_OTHER` in `services/photo_memory.py`).
  A photo over a limit is dropped before it is opened, and listed in `upload_issues`. The whole request at most
  `MAX_REQUEST_MB` (25 MB).
- **Unreadable files.** A file that cannot be opened is dropped and listed in `upload_issues`. If a slot has no
  readable photo left, the request gets HTTP 400.
- **Resizing.** Photos are turned upright from their EXIF orientation and resized to a longest edge of
  `IMAGE_MAX_EDGE` (896), JPEG quality `IMAGE_JPEG_QUALITY` (90).
- **Original files** go only to zxing and the fingerprint. They are never sent to Gemini.
- **Memory.** An opened photo is many times bigger than its file: a phone photo of 12 megapixels needs up to
  100 MB while it is prepared, also when its file is under 1 MB. So the server limits how many pixels are open at
  the same time, for all audits together (`ROOM_PIXELS` in `services/photo_memory.py`, 26 megapixels):
  - Photos are opened together as long as they fit. Five photos of 2304 x 1296 fit, so they never wait for each
    other. Phone photos of 12 megapixels are prepared, and scanned for barcodes, two at a time.
  - The barcode scan opens a JPEG in black and white, at full size. It needs about a third of the memory.
  - A JPEG bigger than the whole room is opened at half width and half height for the copy that goes to Gemini.
    The barcode scan still uses its full size.
  - The second scan (section 6) enlarges photos of up to 5 megapixels only. A bigger photo gets the normal scan alone.
  - The zxing retry ladder (off by default) is not limited.
- **Blank frames.** Black or one-tone frames are not sent to Gemini (`BLANK_IMAGE_GATE_ENABLED`). They are listed
  in `upload_issues`. When the other photos of that time are usable, the audit runs on them as usual.
- **A time with only blank photos.** When no photo of the tagging time, or none of the audit time, can be sent
  (every photo is black or blank, or could not be opened), nothing at that time can be compared:
  - No Gemini call is made: not the audit call, the recapture check, the tag re-read or the final message. The
    zxing scan and the reused-photo check do not run either.
  - The audit is FAIL. Every check in the response (including `assetname` when it was sent, and `recapture` when
    that check is switched on) gets `FAIL` and the same sentence, so `msg` says it once. The sentences are in
    "Every message".
  - Each check shows "Black or blank" for that time and `null` for the other. `assetcondition` has empty
    condition objects and no damage items. `upload_issues` still lists each photo.
  - `llm_usage` shows 0 calls.
- **Reused tagging photo.** An audit photo that is the same picture as a tagging photo means FAIL with
  `reused_photo`. "Same picture" means the same file (SHA-256) or the same picture re-saved: a 64-bit difference
  hash at most `REUSED_PHOTO_MAX_DISTANCE` (2) bits apart.
- **The same photo twice in one time.** A photo that is the same picture as an earlier photo of its own time
  (two audit photos, or two tagging photos) only gets a note in `upload_issues`.
  - The verdict does not change, and both photos are still sent to Gemini.
  - "Same picture" is judged as for a reused tagging photo. `REUSED_PHOTO_CHECK_ENABLED` switches both off.
  - Black or blank photos are left out: they are already listed as blank. The check does not run when a time
    has only blank photos.
  - Two photos taken from exactly the same spot, one right after the other, can also get this note.
- **Enforced:** `services/image_prep.py`, `services/image_hash.py`, `services/photo_memory.py`, and for a blank
  time `services/pipeline.py` (`_blank_slots`) and `services/verdict.py` (`_blank_checks`). **Pinned:**
  `tests/test_image_prep.py`, `tests/test_photo_memory.py`, `tests/test_audit_api.py`.

## 5. The audit call

- **One call** (`services/single_call.py`, label `audit`) gets every photo that could be opened and is not blank,
  each with its label ("TAGGING PHOTO 1:"), tagging photos first.
- **Photo detail level:** `PHOTO_MEDIA_RESOLUTION` (HIGH by default, because the call reads the tag number and
  judges damage).
- **Time limit per attempt:** `AUDIT_CALL_TIMEOUT_SEC` (60). Up to `GEMINI_MAX_ATTEMPTS` (3) attempts.
- **The prompt** (`prompts/md/audit.md`) asks for the reply in three steps, written in this order:
  1. `photos`: for each photo on its own, what it shows (`asset`, `tag_label`, `packaging` or `nothing`), the
     object, its colour, the tag number printed in it, and whether the photo is blurred (section 10).
  2. `tagging` and `audit`: for each time on its own, the asset, its colour, brand and serial number, photos of
     another object, the tag and its position, and the condition.
  3. `comparison`: the two times compared: same asset, same colour, same brand, the label, the tag position, the
     damage.
- **Describe first, compare second.** Gemini writes what each photo and each time shows before it compares them.
  This is the guard against copying an answer of one time onto the other, for example writing the clear tagging
  number for a blurred audit tag. The prompt also says: a number that cannot be read in a photo is `UNREADABLE`
  there, even when another photo shows it clearly. The labels and these rules do not stop the copying every time, so
  a tag number that was not scanned needs a proof of its own (section 6).
- **What Gemini is told.** Never the registered tag number. The asset name and description only when `AssetName`
  was sent (section 11). Without `AssetName` the prompt is the same text for every audit.
- **Parts added to the prompt:**
  - `audit_full.md` when `CONDITION_DETAIL_LEVEL=full`: more condition fields.
  - `audit_packaging_asset.md` when the asset name says the asset itself is a box (section 8).
  - `audit_record.md` and the asset record when `AssetName` was sent.
- **Reply checks.** A reply that is not JSON, or has no `photos`, `tagging`, `audit` or `comparison` part (or no
  `record` part when `AssetName` was sent), is asked for again with a corrective note. Unknown values become safe
  defaults (`cannot_tell`, `null`, `[]`), never a guess.
- **A value of the wrong kind is read the same way,** and never ends the request with an internal error:
  - `other_objects` that is not a list (for example `true` or a number) counts as no other objects.
  - A `condition_score` that is not a usable number becomes `null`.
  - A photo without a `blurred` answer counts as not blurred.
- **No call for a blank time.** When every photo of one time is black or blank, the call is not made (section 4).
- **Enforced:** `services/single_call.py`, `services/gemini_client.py`. **Pinned:** `tests/test_audit_api.py`,
  `tests/test_gemini_client.py`.

## 6. Tag number

The number is compared in code (`services/tag_logic.py`). Two readers feed it:

- **decode**: zxing scans every original photo for barcodes, on the server, in the background. Exact.
- **vision**: the number Gemini read from the print in each photo.

A slot's number comes from the scan when there is one, otherwise from the read.

**The second scan.** A small QR code can be missed by the normal scan. When the normal scan finds no tag number in any
photo of a time, the photos of that time in which it found nothing are scanned once more: QR codes only, in a black
and white copy at twice the size. It runs while Gemini works. After Gemini's answer it is waited for at most
`BARCODE_SECOND_SCAN_WAIT_SEC` (1 second). A later result is not used, and the audit goes on with Gemini's read.

**A tag with two numbers.** Some tags show one number at the QR code (`20003344`) and another one in print
(`4410-22222-XX`), and Gemini does not always read the same one. The number at the QR code is the tag number:

- A read is replaced by the scanned number when that code is the only one found in the same photo, and it is a QR code
  with only digits. The same read (or a misread of it, at most 2 characters off) in another photo of that time is
  replaced too. A read that fits `TagNumber` is never replaced.
- **Replaced at both times:** the two scanned numbers are compared. When they are the same but the printed numbers are
  clearly different (more than 2 characters), it is REVIEW: the code can be a sticker that is the same on every asset.
  A scanned number equal to `TagNumber` still passes.
- **Replaced at one time only:** the scanned number is compared with the read of the other time. When they do not
  match but the printed numbers do, it is REVIEW, never PASS. When the printed numbers are clearly different too, it is
  FAIL.
- When nothing was scanned at either time, the reads are compared as before.
- **Enforced:** `use_qr_numbers` and `decide_tag_number` (`services/tag_logic.py`), `scan_enlarged_photos`
  (`services/barcode_scan.py`). **Pinned:** `tests/test_two_number_tags.py`.

**A scanned code that is not the tag** (a maker's serial barcode) never decides the tag number. The codes of the
manufacturer label are used for the asset check only (section 8). When a slot has both a read and
scanned codes, a scanned code counts only if it matches the read, is at most 2 characters from it, or has the
same form (same length, digits and letters in the same places). A code set aside in one slot is also set aside in
the other slot when that slot has no read of its own. A scan equal to `TagNumber` is never set aside.

**A PASS needs proof from the photos of that time.** Gemini sees both times in one call, and it can write the number of
one time for a photo of the other time in which the tag is missing or cannot be read. So the tag number passes only
when, at each time, it was scanned, or read again from the photos of that time alone:

- When the tag number would pass and the number of a time was only read, a small second call (`services/tag_confirm.py`,
  prompt `tag_confirm.md`) gets the photos of that time, and nothing else. It is not told the number, which time it
  is, or that there are other photos. It says whether a tag can be seen and gives every number printed on it.
- **It reads the number too** (with the tolerances of a read, below): nothing changes. One of the two numbers of a tag
  is enough.
- **It does not:** the first answers about the tag at that time are not used, and the rules below decide again with what
  this call read.
  - Audit photos, no tag: FAIL in the three tag checks. The copied place and label are not shown.
  - Audit photos, a tag but no number that can be read: FAIL, with a request for a close-up.
  - Tagging photos: the tag counts as visible but not readable. REVIEW without `TagNumber` (rule 5), because those
    photos cannot be retaken. The same when this call sees no tag there: the first call did see one, so it is not
    certain that there is none, and rule 1 does not apply.
  - Another number: rules 4 and 5.
  - A maker's barcode that was scanned in those photos does not take the place of the tag.
- **The call fails:** never a PASS. `tagnumber` gets `status: null`, and `error` is `TAG_CONFIRM_FAILED: ...`. When the
  other time already fails, that result stands.
- No call is made when both tags were scanned, or when the tag number does not pass anyway. Without a tag that has to be
  confirmed, an audit is still one Gemini call.
- Limits: 10 seconds per attempt, 2 attempts. `TAG_CONFIRM_ENABLED=false` switches the call off.
- **Enforced:** `_confirm_tag_numbers` (`services/pipeline.py`), `services/tag_confirm.py`, `drop_tag_answers`
  (`services/verdict.py`). **Pinned:** `tests/test_tag_confirm.py`.

**The rules, in order:**

1. **No tag in the tagging photos: the tag is not checked,** whatever the audit photos show. `status` is `null` in the
   three tag checks, `tagging` shows `Not clearly visible`, `audit` shows what was seen at audit, and the other checks
   decide the verdict.
   - Only `TagNumber` is still compared with a number that was read at audit (rule 4).
   - No tag means that Gemini saw none. A code that was scanned in those photos is then another barcode (of the shop or
     the maker), and it does not count as the tag.
   - Such a code does count when it is the `TagNumber`, when every tagging photo is blurred, or when the audit call
     failed: Gemini can then have missed a tag that the scan found.
   - Blurred tagging photos are the exception (below).
2. **Two different tag numbers in one slot: FAIL.** Two values from the same photo are one tag read twice, and
   two values 1 or 2 characters apart with a read among them are one tag misread: neither counts. The audit slot
   is checked first.
3. **A tag at tagging and nothing read at audit: FAIL.** The message says whether no tag could be seen clearly, the tag
   could not be seen clearly because a photo is blurred (below), or the tag could not be read. When the number of the
   tagging tag could not be read, `tagging` shows `Not readable`.
4. **With `TagNumber`:** the audit number is compared with it.
   - Audit matches, tagging matches, is unreadable or shows no tag: PASS.
   - Audit matches, tagging shows another number: REVIEW.
   - Audit is 1 or 2 characters off and was read from the print: REVIEW. Otherwise FAIL.
5. **Without `TagNumber`:** the two slots are compared.

   | Tagging / Audit | same | 1 or 2 characters off | clearly different |
   |---|---|---|---|
   | scan / scan | PASS | FAIL | FAIL |
   | a read on either side | PASS | REVIEW | FAIL |

   - Tagging tag visible but unreadable: REVIEW.

- A read gets two tolerances a scan does not: a miscounted run of zeros (`1000006295` and `10000006295`), and the
  registered digits printed inside a longer code (`JLHL-DOM40000456` for `40000456`).
- A tag on the packaging box counts as the tag.
- **A tag is visible in a slot** when Gemini saw one there, or a tag-like number was found there. In the tagging photos
  a scanned code alone is not enough (rule 1).
- **Blurred tagging photos cannot show that there is no tag.** When Gemini calls every tagging photo it got
  blurred (section 10) and no tag was seen in them, the tag counts as visible but not readable:
  - Without `TagNumber`: REVIEW, as in rule 5. With `TagNumber`: the audit number is compared with it, as in
    rule 4.
  - One tagging photo that is not blurred, and shows no tag, is enough to leave the tag out (rule 1).
  - REVIEW is for the tagging photos only, because they cannot be retaken.
- **A blurred audit photo may hide the tag.** When no tag was seen at audit and at least one audit photo is
  blurred, the three tag checks stay FAIL, because the auditor can take the photo again. Only the words change: the
  message says that the tag could not be seen clearly, names the blurred photos and asks for a clear close-up.
  - When every audit photo is clear, the message is "No tag could be seen clearly in the audit photos".
- **Gemini can miss a small tag in a clear photo.** So no message says for certain that there is no tag: it says
  that no tag could be seen clearly, and `tagging` or `audit` shows `Not clearly visible`. At audit the checks stay
  FAIL.
- **Known gap.** A tag that is missed in the tagging photos counts as no tag, so it is not checked, and the audit can
  pass. Only the reason of the tag checks says so. In 4 of the 9 saved test audits that this rule turned from FAIL into
  PASS, the tagging photo did have a small tag. In the test of 2026-12-30 no tag was seen in 7 of 11 tagging photos in
  which the tag was too far away to read. With `TagNumber` a wrong tag is still found in such an audit.
- **Known gap.** Only the tag number is confirmed this way. Gemini can still copy another answer from one time to the
  other, for example the colour or the place of the tag.
- **Enforced:** `services/tag_logic.py`, `services/verdict.py` (`slot_readings`, `tag_visible`,
  `_tag_lost_in_blur`, `_audit_tag_blurred`). **Pinned:** `tests/test_tag_logic.py`, `tests/test_audit_api.py`.

## 7. Tag position and tag label

The tag checks are kept apart from the asset checks in `services/verdict.py`, so they can later be switched off
for customers who do not validate tags. There is no such switch today.

- **No tag in the tagging photos:** both checks are not made, like the tag number check (section 6, rule 1).
- **A tag at tagging and none at audit: FAIL** for both checks, with the message of the tag number check.
- **No tag seen in blurred tagging photos** (section 6): Gemini had no tag to compare with, so its answers about a
  move or another label are not used.
  - Tag position: REVIEW, because the tagging photos do not show where the tag was placed.
  - Tag label: only tamper signs seen in the audit photos fail it. `tagging` shows `Not readable`.
- **A different asset** (section 8) with a different tag number: both checks FAIL with the different-asset
  sentence. With the same tag number they are judged as usual: the tag itself was moved to another asset.

**Tag position**

- `moved` (the tag is on another side or part of the asset): FAIL. The message says from where to where, in
  Gemini's own description of each place.
- `shifted` (the tag is on the same side or part of the asset, at another spot on it): REVIEW. The message gives
  both places and asks for the position to be checked.
  - It is REVIEW and not FAIL because Gemini is not reliable on such small differences, for example left or
    right on one panel. In the test run of 2026-12-23 an audit photo that was turned on its side was read as a
    move and failed.
  - Decided on 2026-12-24 as REVIEW "for now".
- `unchanged`: PASS.
- The audit photos do not show where the tag is, and the tagging photos do: FAIL. A new audit photo fixes it.
- The tagging photos do not show where the tag was, and the audit photos do: REVIEW.
- Neither time shows where the tag is (for example a tag close-up plus a wide shot of a large machine): REVIEW.
  No upload is asked for, because a new audit photo would still have nothing to be compared with. Such an asset
  gets REVIEW at every audit until its tagging record has a photo that shows the tag's place.
- A tag that was on the packaging at one time and is on the asset at the other has moved.
- **Known gap.** A real move within one part (from the left of a laptop's touchpad to the right of it) can
  still be answered `unchanged`. Gemini reads the place correctly when it sees one time alone, but with both
  times in front of it, it tends to write the same place for both. This is the same copying as in section 6, and
  it is parked with it.

**Tag label**

- `replaced`: FAIL. `tagging` and `audit` then read "Original label, ..." and "Different label, ...".
- Any tamper sign: FAIL. The signs are a fixed list (`core/constants.py`, `TAMPER_SIGNS`). Any other name Gemini
  writes is dropped.
- Otherwise PASS. Normal ageing is not a tamper sign.
- **Tag numbers in Gemini's sentence.** Both FAIL messages end with Gemini's own sentence. Gemini reads the numbers
  in the photos by eye and can miscount the zeros ("1000000142" for the scanned "10000142"). So code checks every
  number of 5 or more digits in that sentence (`_with_shown_tag_numbers`) against the two numbers that the tag
  number check shows:
  - it is one of them: it stays
  - it is one of them with another count of zeros: the number of the tag number check is put in
  - it fits neither of them, or both: the sentence is left out, so `msg` never contradicts the tag number check
  - two different numbers in the sentence turn out to be the same tag: the sentence is left out too, because
    "changed from 1000000059 to 1000000059" would make no sense
  - Numbers with letters in them (serial numbers) are not checked.
  - A tag that could not be scanned is shown as Gemini read it, in the tag number check and in this sentence.

**Pinned:** `tests/test_audit_api.py`.

## 8. Same asset

These rules decide `assetmatch`, `brandmodel` and `assetcondition` together, in this order.

1. **Two different objects in one slot: FAIL.** Gemini lists a photo that shows another kind of object than the
   rest of its slot. The message names the photo and both objects. The audit slot is checked first.
   - **Something beside or behind the asset is not another object.** The prompt tells Gemini to list a photo
     only when its main object is the different one.
   - **Cross-check in code.** A listed photo is set aside when all three hold:
     - Gemini's own answer for that photo says it shows an asset.
     - The photo's own main object is the same kind of thing as the slot's asset: the last word of the two
       descriptions is the same ("black laptop" and "black gaming laptop").
     - The listed object is named, and is another kind of thing ("juice carton").
   - **A photo that shows nothing useful is not another object.** Gemini sometimes marks a photo `nothing` (an
     empty desk) and also lists it here. Such a photo is set aside too: it only gets its own line in
     `upload_issues`, and the other photos decide.
     - The number of such photos does not matter. What the other photos do not show is judged by its own rule: no
       tag (section 6), or no asset (rules 3 and 4 below).
   - Every other listed photo is kept and fails. What was set aside is written to the `assetmatch` decision line
     in the logs.
   - An object that Gemini lists without a name is called "another object" in the message.
2. **Only the packaging box: FAIL.** A slot has a photo of packaging and no photo of the asset's own body.
   - This rests on what each photo shows, not on Gemini's description of the asset, which can be read off the
     print on a carton.
   - A box beside the asset is fine, and is not listed as an upload problem.
   - **An asset that is itself a box.** When `AssetName` has the word box, carton, crate, packaging or package,
     this rule is off and the prompt tells Gemini that the box is the asset.
3. **The audit photos do not show the asset: FAIL.**
4. **The tagging photos do not show the asset** (for example only a tag close-up): REVIEW.
5. **A different asset: FAIL** for all three checks, with one sentence. Any of these makes it different:
   - Gemini says `same_asset: different`: a different kind of object, or a clearly different colour, design,
     size or brand.
   - Gemini says `same_colour: different`, even when it calls the asset the same.
   - The serial numbers conflict (below).
6. `same_asset: same`: PASS. Items that look identical count as the same. One exception: the scanned codes of the
   manufacturer label differ (below). Then `assetmatch` is REVIEW.
7. `same_asset: cannot_tell`: REVIEW.

**Serial number.** It is part of `assetmatch`, not a check of its own. Gemini writes a serial number only when it
is marked as one ("S/N", "Serial No") and every character is clear.

- Compared on letters and digits only, in capitals.
- **Conflict:** both have at least 5 characters, and at least 3 characters differ.
- **Ignored:** not readable at one time, 1 or 2 characters different (a misread), or one number being part of the
  other (a partial read).

**Code on the manufacturer label.** Two assets of the same model look alike, so an old tag moved to another one could
pass. zxing also scans the code on the manufacturer label (the Service Tag of a Dell laptop, for example), and
code compares it.

- **REVIEW** when Gemini calls the asset the same and the codes at tagging and at audit differ. One character is
  enough, because a scan is exact. Only `assetmatch` changes. It never changes a FAIL.
- It is REVIEW and not FAIL, and the message never says "serial number": a scan cannot tell a serial number from a
  part number or a network address.
- **What counts as such a code:** 5 to 20 characters, letters and digits mixed. Links and plain numbers do not
  count. When a code holds several values with commas (HP: serial number, product number, model), only the first
  one counts. A code that is a tag number of this audit, or has the same form as one, does not count.
- **Not compared:** no such code at one of the times, or codes of different lengths. One code found at both times
  means the same asset.
- **Known gaps.**
  - An asset with two such codes of the same length gets a needless REVIEW when each time shows another one.
  - Two assets of one model with the same product code in both sets of photos count as the same asset, even when
    their other codes differ.

**Enforced:** `services/verdict.py` (`_asset_gate`, `_different_asset`, `serial_conflict`,
`_maker_code_difference`), `services/tag_logic.py` (`maker_codes`, `different_maker_codes`). **Pinned:**
`tests/test_audit_api.py`, `tests/test_tag_logic.py`.

## 9. Brand

- Gemini's own answer (`same_brand`) decides when it is `same` or `different`.
- When it is `cannot_tell` or missing, the code rule decides (`brands_match`): the same name, or every word of
  the shorter name inside the longer one ("HP" and "HP Victus").
- A brand read at one time only is not compared: PASS.
- **The asset tag is never the brand.** A name or logo printed on the tag itself, whether the tag is a sticker,
  a label or a metal plate, does not count. This includes the name of the company that made the tag. The prompt
  says so.
- **Known gap.** When Gemini says `different` but wrote the same brand name for both times, the check fails.

## 10. Condition

- Each time gets `grade`, `condition_score` (1 to 10) and a one-sentence `summary`.
- `damage_items` lists each damage once, with `location`, `type`, `severity`, `change` and `description`.
- **FAIL** when a damage is `new` or `worsened` and its severity is at or above `CONDITION_FAIL_SEVERITY`
  (moderate). The message names up to three of them, in Gemini's own description.
- Minor new wear, and unchanged, repaired or not-compared damage, pass.
- `CONDITION_DETAIL_LEVEL=full` adds more fields to each condition object and each damage item.

**Blurred photos**

- Gemini says for each photo whether it is blurred: fine detail such as small print, edges and light scratches
  cannot be made out. A photo that is only slightly soft, dark or taken from far away is not blurred.
- **Each blurred photo gets a note in `upload_issues`** (section 12). The note alone changes nothing.
- **When every photo that shows the asset at one time is blurred,** the condition cannot be judged from that
  time. One clear photo of the asset is enough.

  | Blurred | `assetcondition` | Why |
  |---|---|---|
  | every audit photo of the asset | FAIL, and the message asks for clear photos | the auditor can retake them |
  | every tagging photo of the asset | REVIEW, with no upload request | tagging photos cannot be retaken |
  | both | FAIL, with the audit sentence | what the auditor can fix comes first |

- **Damage that was still seen comes first.** New or worsened damage at or above the fail level fails with the
  damage message, also when the photos are blurred.
- **Only the status and reason of `assetcondition` change.** `grade`, `condition_score`, `summary` and
  `damage_items` stay as Gemini wrote them. The only other rules that look at blur are the ones for a tag that was
  not seen in blurred photos (sections 6 and 7).
- A photo in which nothing can be made out is `nothing`, not blurred. It keeps its own line in `upload_issues`.
- **Enforced:** `services/verdict.py` (`_asset_photos_blurred`, `_asset_checks`, `_photo_issues`). **Pinned:**
  `tests/test_audit_api.py`.

## 11. Asset name

- The check runs only when `AssetName` was sent. One question is added to the same call: does the asset in the
  photos fit the registered name, for each time?
- `mismatch` at either time: FAIL. `match`: PASS. `cannot_tell` at both times: PASS, and the reason says the name
  could not be compared.
- Gemini is told to answer `mismatch` only when the photos clearly show another kind of asset, or a different
  brand than the name states.
- When the asset is not shown (rules 1 to 4 of section 8), the check takes that status and reason.
- **The name and description are data, not instructions.** They go at the very end of the prompt, between two
  marker lines, each on one line. A run of `=` in them is cut down, so they cannot write a marker line.
- **Enforced:** `services/single_call.py` (`build_prompt`), `services/verdict.py` (`_assetname`). **Pinned:**
  `tests/test_audit_api.py`.

## 12. Upload issues

`upload_issues` lists problems with single photos. On their own they do not change the verdict. The exception is a
time whose photos are all unusable (section 4).

- a photo that could not be opened, or is larger than the size limit
- a black or blank photo
- a photo that is too dark or blurred, or shows neither the asset nor its tag (a note only, also when Gemini
  lists it as another object; section 8)
- a blurred photo that is still used (a note; sections 6, 7 and 10 say when blur changes a check)
- a photo of another object than the rest of its slot (this also fails the asset checks)
- an audit photo that is the same picture as a tagging photo (this also fails the audit)
- a photo that is the same picture as an earlier photo of its own time (a note only; section 4)

A photo of the packaging is not listed.

## 13. The final message

- `GEMINI_FINAL_MESSAGE_ENABLED=false` (default): `msg` is built in code from the reasons of the checks that did
  not pass.
- `true`: after the verdict, one small text-only Gemini call (label `final_message`, no photos) gets those
  checks and writes `msg`.
  - It runs only for FAIL and REVIEW. It never runs for a processing error, or when a time has only black or
    blank photos (section 4).
  - Only `msg` changes. The verdict, the statuses and each check's own `reason` stay as the code decided them.
  - It gets one attempt. The code message is kept when the call fails, when the reply is empty, or when the
    reply has a number of 4 or more digits that was not in the facts it was given.
- **Enforced:** `services/final_message.py`. **Pinned:** `tests/test_audit_api.py`.

## 14. Optional calls (all off by default)

- **Recapture** (`RECAPTURE_DETECTION_ENABLED`): one call per slot that looks for a photo of a screen or a
  printout. With `RECAPTURE_ENFORCE=true` a detection fails the audit. Otherwise it is only logged.
- **Tag re-read** (`TAG_REREAD_ENABLED`): when the tag number is not settled and a read is involved, one photo
  per slot is read again alone, and the tag number is decided again.
- **zxing retry ladder** (`BARCODE_DECODE_ENHANCE_ENABLED`): enhanced copies of a photo are scanned when the
  normal scan found nothing.

## 15. Gemini protection

Every call goes through `services/gemini_client.py`:

- temperature 0, JSON replies
- up to `GEMINI_MAX_ATTEMPTS` attempts. A reply that is not usable is retried with a corrective note. A
  transport error or timeout is retried unchanged, with a longer wait on a rate limit.
- a time limit per attempt
- at most `MAX_CONCURRENT_GEMINI_CALLS` calls at once
- cost protection: `MAX_CALLS_PER_MINUTE`, `MAX_CALLS_PER_HOUR`, `MAX_CALLS_PER_DAY`
- a circuit breaker: after `CIRCUIT_BREAKER_THRESHOLD` failed calls in a row, calls stop for
  `CIRCUIT_BREAKER_TIMEOUT_SEC`
- Google's library is loaded and the client is made when the server starts (`warm_up`, called in `app/main.py`), so
  the first audit does not wait for it. No Gemini call is made at that point. When it fails, for example without a
  key, the server still starts, and the first audit tries again. **Pinned:** `tests/test_gemini_client.py`.

The whole audit has its own limit, `AUDIT_TIME_LIMIT_SEC`. zxing is waited for at most `BARCODE_SCAN_WAIT_SEC`
after the audit call, and for the second scan at most `BARCODE_SECOND_SCAN_WAIT_SEC`.

## Server settings

The caller sends no flags. Every setting is an environment variable (or a line in `.env`), read in
`app/core/config.py`.

| Setting | Default | What it does |
|---|---|---|
| `GEMINI_API_KEY` | none | Required. |
| `GEMINI_MODEL_NAME` | `gemini-3.1-flash-lite` | The model of every call. |
| `AUDIT_CALL_TIMEOUT_SEC` | 60 | Time limit of each attempt of the audit call. |
| `GEMINI_CALL_TIMEOUT_SEC` | 30 | Time limit of each attempt of every other call. |
| `GEMINI_MAX_ATTEMPTS` | 3 | Attempts per call. |
| `GEMINI_MAX_OUTPUT_TOKENS` | 8192 | Upper limit of any reply. |
| `PHOTO_MEDIA_RESOLUTION` | `HIGH` | Photo detail level of the audit call: LOW, MEDIUM or HIGH. |
| `MAX_CONCURRENT_GEMINI_CALLS` | 8 | Calls running at once. |
| `MAX_CALLS_PER_MINUTE` / `_HOUR` / `_DAY` | 2000 / 10000 / 100000 | Cost protection. |
| `CIRCUIT_BREAKER_THRESHOLD` / `_TIMEOUT_SEC` | 15 / 300 | Circuit breaker. |
| `GEMINI_FINAL_MESSAGE_ENABLED` | false | Gemini writes `msg` (section 13). |
| `CORS_ALLOW_ORIGINS` | `*` | Web origins that may call the service. |
| `MAX_IMAGE_MB` | 10 | Size limit of one photo. |
| `MAX_REQUEST_MB` | 25 | Size limit of the whole request. 0 = off. |
| `AUDIT_TIME_LIMIT_SEC` | 120 | The longest one audit may take. 0 = off. |
| `IMAGE_MAX_EDGE` / `IMAGE_JPEG_QUALITY` | 896 / 90 | Resizing. |
| `BLANK_IMAGE_GATE_ENABLED` | true | Blank photos are not sent. |
| `REUSED_PHOTO_CHECK_ENABLED` / `REUSED_PHOTO_MAX_DISTANCE` | true / 2 | Reused tagging photo. |
| `BARCODE_DECODE_ENABLED` | true | The zxing scan. |
| `BARCODE_DECODE_ENHANCE_ENABLED` | false | The zxing retry ladder. |
| `BARCODE_SCAN_WAIT_SEC` / `BARCODE_LADDER_TIME_CAP_SEC` | 5 / 10 | zxing waits. |
| `BARCODE_SECOND_SCAN_WAIT_SEC` | 1 | The longest wait for the second scan after Gemini's answer. 0 switches the second scan off. |
| `TAG_CONFIRM_ENABLED` | true | A tag number that was read and not scanned passes only when it is read again from the photos of that time alone (section 6). |
| `TAG_REREAD_ENABLED` | false | The tag re-read. |
| `RECAPTURE_DETECTION_ENABLED` / `RECAPTURE_ENFORCE` / `RECAPTURE_MIN_CONFIDENCE` | false / false / 0.8 | The recapture check. |
| `CONDITION_DETAIL_LEVEL` | `trimmed` | `trimmed` or `full`. |
| `CONDITION_FAIL_SEVERITY` | `moderate` | `minor`, `moderate` or `severe`. |
| `OUTPUT_ALLOWED_CHARACTERS_ENABLED` | true | Only accepted characters are returned. |
| `PROMPT_HOT_RELOAD` | false | Prompt files are read again on every call. |
| `LOG_LEVEL` | `INFO` | |
| `AUDIT_DEBUG_FILE_ENABLED` | false | One text debug file per audit in `debug/`. Never commit that folder. |

The photo limits (2 tagging, 3 audit) are fixed in `app/core/config.py`, not environment settings.

## Every message

`X`, `Y` and `Z` stand for numbers. Text in braces is Gemini's own sentence or description.

**Tag number**

| Status | Message |
|---|---|
| PASS | The tag number is the same in the tagging photos and the audit photos. |
| PASS | The tag number is the same in the tagging photos and the audit photos, and it matches the registered tag number. |
| PASS | The tag number in the audit photos matches the registered tag number. The tag in the tagging photos could not be read. |
| PASS | The tag number in the audit photos matches the registered tag number. No tag could be seen clearly in the tagging photos. |
| `null` (all three tag checks) | No tag could be seen clearly in the tagging photos, so the tag was not checked. |
| FAIL | The tag number does not match: the tagging photos show X, but the audit photos show Y. |
| FAIL | The tag number does not match: the registered tag number is X, but the audit photos show Y. |
| REVIEW | The tag numbers differ by one character: X in the tagging photos and Y in the audit photos. Please check the tag. |
| REVIEW | The tag number in the audit photos (Y) differs from the registered tag number (X) by one character. Please check the tag. |
| REVIEW | The tag number in the audit photos matches the registered tag number X, but the tagging photos show Z. Please check the tagging record of this asset. |
| REVIEW | The tag has two numbers. The tagging photos show X and Y, but only Y could be read in the audit photos. Please check the tag. (Or the other way round.) |
| REVIEW | The number X is the same in the tagging photos and the audit photos, but another number on the tag is different: Y in the tagging photos and Z in the audit photos. Please check the tag. |
| REVIEW | The tag number in the tagging photos could not be read, so it could not be compared with the tag at audit. |
| FAIL | No tag could be seen clearly in the audit photos. Upload a close-up of the tag. |
| FAIL | The tag could not be seen clearly because audit photo 2 is blurred (or: audit photos 1 and 2 are blurred). Upload a clear close-up of the tag. |
| FAIL | The tag in the audit photos could not be read. Upload a clear close-up of the tag. |
| FAIL | The audit photos show two different tag numbers (X and Y). Upload photos of one asset only. |
| FAIL | The tagging photos show two different tag numbers (X and Y). The tagging record of this asset needs to be corrected. |

**Tag position**

| Status | Message |
|---|---|
| PASS | The tag is in the same place at tagging and at audit, {place}. |
| FAIL | The tag has moved since tagging. At tagging it was {place}, and at audit it is {place}. |
| REVIEW | The tag may have shifted on the same part of the asset since tagging. At tagging it was {place}, and at audit it is {place}. Please check the position of the tag. |
| FAIL | The audit photos do not show where the tag is on the asset. Upload a photo of the asset with the tag visible. |
| REVIEW | The tagging photos do not show where the tag was placed, so its position could not be compared. |
| REVIEW | The position of the tag could not be compared, because neither the tagging photos nor the audit photos show where the tag is on the asset. |
| REVIEW | The position of the tag could not be compared. {sentence} |

**Tag label**

| Status | Message |
|---|---|
| PASS | The tag label is the same as at tagging and shows no signs of tampering. |
| PASS | The tag shows no signs of tampering. |
| FAIL | The tag label has been replaced since tagging. Signs seen on it: {signs}. {sentence} |
| FAIL | The tag shows signs of tampering: {signs}. {sentence} |

A tag number in {sentence} is always one that the tag number check shows. Otherwise the sentence is left out (section 7).

**Asset** (the same sentence is used for `assetmatch`, `brandmodel` and `assetcondition`)

| Status | Message |
|---|---|
| PASS | {sentence}, or: The same asset is shown at tagging and at audit. |
| FAIL | The audit photos show a different asset from the tagging photos. {sentence} |
| FAIL | The audit photos show a different asset from the tagging photos. Its colour is {colour} in the tagging photos and {colour} in the audit photos. |
| FAIL | The audit photos show a different asset from the tagging photos. The serial number is X in the tagging photos and Y in the audit photos. |
| REVIEW | The photos do not show enough of the asset to confirm that it is the same one. {sentence} |
| REVIEW | The manufacturer label shows a different code: X in the tagging photos and Y in the audit photos. Please check that it is the same asset. |
| FAIL | The audit photos show only the packaging box, not the asset itself. Upload photos of the asset itself. |
| FAIL | The tagging photos show only the packaging box, not the asset itself, so the asset could not be compared. The tagging record of this asset needs to be corrected. |
| FAIL | The audit photos do not show the asset itself. Upload a photo of the asset. |
| REVIEW | The tagging photos do not show the asset itself, so it could not be compared. |
| FAIL | The audit photos do not all show the same asset: audit photo 3 shows {object}, while the other photos show {asset}. Upload photos of one asset only. |
| FAIL | The tagging photos do not all show the same asset: tagging photo 2 shows {object}, while the other photo shows {asset}. The tagging record of this asset needs to be corrected. |

**Brand**

| Status | Message |
|---|---|
| PASS | The brand is the same at tagging and at audit. |
| PASS | The brand could be read only in the tagging photos, so it was not compared. |
| PASS | No brand could be read on the asset at tagging or at audit. |
| FAIL | The brand does not match: the tagging photos show X, but the audit photos show Y. |

**Condition**

| Status | Message |
|---|---|
| PASS | No new damage since tagging. |
| PASS | Only minor new wear since tagging: {damage}. |
| PASS | The new damage since tagging is below the level that fails the audit: {damage}. |
| FAIL | The asset has new damage since tagging: {damage}. |
| FAIL | Damage has become worse since tagging: {damage}. |
| FAIL | The audit photos are blurred, so the condition of the asset could not be checked. Upload clear photos of the asset. |
| REVIEW | The tagging photos are blurred, so the condition at tagging could not be compared with the condition at audit. |

**Asset name**

| Status | Message |
|---|---|
| PASS | The asset in the photos matches the registered asset name (X). |
| PASS | The registered asset name (X) could not be compared with the photos. |
| FAIL | The asset in the audit photos does not match the registered asset name (X). {sentence} |
| FAIL | The asset in the tagging photos and in the audit photos does not match the registered asset name (X). {sentence} |

**Photos and processing**

| Where | Message |
|---|---|
| `upload_issues` | Audit photo 2 could not be opened as an image. |
| `upload_issues` | Audit photo 2 is larger than 10 MB, the size limit. |
| `upload_issues` | Audit photo 2 is larger than 20 megapixels, the size limit. |
| `upload_issues` | Audit photo 2 is black or blank, so nothing can be seen in it. |
| `upload_issues` | Audit photo 2 is too dark or blurred, or does not show the asset or its tag. |
| `upload_issues` | Audit photo 1 is blurred, so small details may not be visible. |
| `upload_issues` | Audit photo 2 is the same picture as audit photo 1. |
| FAIL (every check) | The tagging photos are black or blank, so nothing can be seen in them. The tagging record of this asset needs to be corrected. |
| FAIL (every check) | The audit photos are black or blank. Upload new photos of the asset. |
| FAIL (every check) | The audit photos are black or blank. Upload new photos of the asset. The tagging photos are black or blank too, so the tagging record of this asset also needs to be corrected. |
| FAIL (`reused_photo`) | Audit photo 1 is the same picture as tagging photo 2. Take a new photo of the asset. |
| FAIL (`recapture`) | Audit photo 1 looks like a photo of a screen or a printout, not of the asset itself. Take the photo directly of the asset. |
| `checks_incomplete` | The audit could not be completed. This is a processing issue, not a problem with the uploaded photos. |
| `checks_incomplete` | The screen photo check could not be completed. This is a processing issue, not a problem with the uploaded photos. |
| `checks_incomplete` | The tag number check could not be completed. This is a processing issue, not a problem with the uploaded photos. |

## Open points

- The copying of other answers than the tag number (section 6).
- The tag position gap (section 7): a real move within one part of the asset can be answered `unchanged`.
- When blur changes the condition check (section 10), `grade`, `condition_score` and `summary` still show what
  Gemini wrote for the blurred photos.
- REVIEW may later be removed, so that only PASS and FAIL remain. Not decided (2026-12-24).
- Live runs with Gemini have used test photos so far: 32 cases on 2026-12-23, and 35 cases on 2026-12-24 after the
  changes of that day. No run with confirmed production photos has been made yet.
- The brand gap (section 9).
- A look-alike asset of the same colour, design and brand cannot be told apart from the photos alone. The tag
  number, the serial number and the tag position are the guards.
- A product barcode scanned in a slot where no tag number could be read counts as a tag number, except in tagging photos
  in which Gemini saw no tag (section 6, rule 1). Together with a scanned tag in another photo of that slot, it reads as
  two tag numbers.
- A reply that Gemini wraps in a one-item list is treated as an invalid reply and asked for again.
- The strict rules (look-alike colour, tagging-photo problems as FAIL) were chosen for the start and may be softened
  after testing.
- Tag checks may later be switched off per customer. No switch exists today.

## Change log

- 2026-12-30: A photo with too many pixels is dropped before it is opened (section 4): over 55 megapixels for a JPEG,
  over 20 for other formats. The limit of 10 MB did not catch a picture with a small file and very many pixels, and
  such a picture could need more memory than the server has. Usual phone photos have 12 to 50 megapixels.
- 2026-12-30: The library that opens the photos (Pillow) is updated from 10.4.0 to 13.0.0, and `pyasn1` from 0.6.4 to
  0.6.5, because the old versions have known security problems. The service now needs Python 3.11 or newer. No rule,
  message or setting changed. Photos in the AVIF format can now be opened too; before, they counted as a file that
  cannot be opened.
- 2026-12-30: No tag in the tagging photos: the tag is no longer checked (section 6, rule 1). Some assets have no tag
  when they are tagged. The three tag checks get `status: null` with "No tag could be seen clearly in the tagging
  photos, so the tag was not checked.", and the other checks decide. Before, all three failed, also with a matching
  `TagNumber`. `TagNumber` is still compared with a number that was read at audit. The two combined sentences for "no
  tag at both times" are gone. A tag at tagging that is missing at audit stays a FAIL. A barcode of the shop or the maker
  in such tagging photos does not count as the tag. Before, it was compared with the tag at audit, and the audit failed.
- 2026-12-30: A tag number passes only with proof from the photos of that time (section 6). Reported: an audit
  passed although only the tagging photos showed a tag. Gemini can write the number of one time for a photo of the
  other time. A number that was read and not scanned is now read again by a small second call that gets only the photos
  of that time. It runs only when such a number would pass. New: `TAG_CONFIRM_ENABLED`, the error step
  `TAG_CONFIRM_FAILED`, and the sentence "The tag number check could not be completed. ...". The prompt of the audit
  call and the response fields did not change.
- 2026-12-29: Tags that show two numbers (section 6). The number at the QR code is now used when Gemini read the other
  number of the tag; before, the scanned number was set aside as another code. When nothing was found by the normal
  scan, an enlarged copy of the photo is scanned once more, with a wait of at most 1 second
  (`BARCODE_SECOND_SCAN_WAIT_SEC`). Two REVIEW messages are new. Found with tags on which Gemini read a different one of
  the two numbers from audit to audit. No prompt, no response field and no number of Gemini calls changed.
- 2026-12-29: `tagging` of the tag number check is no longer empty when no number was read in the tagging photos and
  the audit photos show no number, or two different ones (section 6, rules 2 and 3). It shows `Not readable` when a
  tag was seen, otherwise `Not clearly visible`. Only this shown value changed: no status, message or prompt.
- 2026-12-29: The scanned codes of the manufacturer label are compared (section 8). When the asset looks the same but
  the codes at tagging and at audit differ, `assetmatch` is REVIEW instead of PASS. Found with two laptops of the same
  model: Gemini called them the same, although their Service Tags differ. The scan had read both, but only the tag
  number used it. No prompt and no response field changed, and there is no extra Gemini call.
- 2026-12-29: The messages for a tag that was not seen no longer say that there is no tag (section 6). They say "No
  tag could be seen clearly in the audit photos" (or the tagging photos, or both), and "Please check the tagging
  record" instead of "needs to be corrected". Found with clear photos of a printer and a barcode scanner: both
  have a small asset tag, and Gemini answered "no tag" for both. An extra prompt line was tried first and helped
  in only 1 of 4 test requests, so the prompt is unchanged. No status and no response field changed. `tagging` and
  `audit` show `Not clearly visible` for such a time (before: `No tag visible`).
- 2026-12-29: A tag that may be hidden by a blurred audit photo is no longer called missing (section 6). When no tag
  was seen at audit and at least one audit photo is blurred, the three tag checks say "The tag could not be seen
  clearly because audit photo 2 is blurred. Upload a clear close-up of the tag.", and `audit` shows `Not clearly
  visible`. Before, they said "No tag is visible in the audit photos", although the tag was in the blurred photo.
  The checks stay FAIL, and no prompt or response field changed. Gemini's own condition sentence can still say
  that the tag is missing.
- 2026-12-29: Two open points that said no live Gemini run had been made were out of date. They are corrected.
- 2026-12-29: Tag numbers in Gemini's sentence about the tag label are checked in code (section 7). Found with two
  laptop tags: the message said "the audit photos show 10000142" and ended with "changed ... to 1000000142 at
  audit", because Gemini miscounted the zeros. Now the sentence shows the numbers of the tag number check, and it is
  left out when a number is not clearly one of the two tags. No status and no prompt changed.
- 2026-12-29: Google's library is loaded at server start instead of during the first audit (section 15). On Render,
  the Gemini step of the first audit after a start took 7 to 12 seconds, against 3 to 5 seconds later on. No rule,
  message, prompt or response field changed. The server start takes that much longer.
- 2026-12-28: A photo that shows nothing useful no longer counts as a photo of another object (section 8, rule 1).
  Found in a live audit with 5 photos: Gemini marked a photo of an empty desk as `nothing` and also listed it as
  another object. Before, that one photo failed `assetmatch`, `brandmodel` and `assetcondition`, although the
  other photos showed the right asset. Now it only gets its line in `upload_issues`. A photo of a really different
  object still fails. The message for an object without a name now says "shows another object" (before: "shows an
  another object"). The prompt is unchanged.
- 2026-12-28: Blurred tagging photos no longer count as proof that there is no tag (sections 6 and 7). When every
  tagging photo is blurred and no tag was seen in them, the tag number check is REVIEW (or is settled by
  `TagNumber`) and the tag position check is REVIEW. Before, the tag checks failed with "No tag is visible in the
  tagging photos" and asked for the tagging record to be corrected. Found in the live run of 2026-12-24 with a
  very blurred laptop photo that does have a tag: Gemini answers "no tag" or "a tag that cannot be read" for it,
  and any small change of the prompt can flip that answer. So the rule is in code, and the prompt is unchanged.
- 2026-12-28: The pixels that are open at the same time are limited (section 4). Before, all photos were opened
  together. With 4 phone photos the Render server (512 MB) ran out of memory and restarted in the middle of the
  audit, and the browser only showed that the service could not be reached. For every photo up to 26 megapixels
  the picture sent to Gemini is the same as before. No rule, message, prompt or response field changed.
- 2026-12-24: Seven changes after the test run of 2026-12-23 (32 cases on real photos).
  1. **Tag position.** A tag on the same part of the asset at another spot is a new answer, `shifted`, and gets
     REVIEW (section 7). Before, the prompt called it `moved` and it failed: an audit photo turned on its side
     failed that way. A tag on another part of the asset is still FAIL.
  2. **Background object.** Something beside or behind the asset is no longer a "photo of another object"
     (section 8, rule 1): one prompt line, and a cross-check in code against the photo's own answer. Before, a
     juice carton behind a laptop gave "The audit photos do not all show the same asset".
  3. **Brand.** The prompt says that a name on the asset tag itself, also on a metal plate and also the tag
     maker's name, is never the asset's brand (section 9). Before, the name on a tag plate was read as the brand.
  4. **Blur note.** Gemini says for each photo whether it is blurred, and each blurred photo gets a note in
     `upload_issues` (sections 10 and 12).
  5. **Blur in the condition check.** When every photo of the asset at audit is blurred, `assetcondition` is
     FAIL and asks for clear photos. When every tagging photo of the asset is blurred, it is REVIEW (section 10).
     Before, a fully blurred audit photo could pass with "No new damage since tagging".
  6. **Reply guard.** `other_objects` that is not a list, and a `condition_score` that is not a usable number,
     are read as nothing there (section 5). Before, they ended the request with an internal error (HTTP 500).
  7. **Same photo twice in one time.** A note in `upload_issues` only (section 4). The verdict does not change.
- 2026-12-21: When neither the tagging photos nor the audit photos show where the tag is on the asset, the tag
  position check is REVIEW with its own sentence (section 7). Before, it was FAIL and asked for a new audit photo,
  which could not have fixed it. Found with a large industrial machine: a tag close-up plus a wide shot at both
  times. The audit-only case (the tagging photos show the place, the audit photos do not) is still FAIL.
- 2026-12-09: When every photo of the tagging time or of the audit time is black or blank (or could not be
  opened), no Gemini call is made. The audit fails in code, and every check gives one sentence (section 4). Before,
  the audit call was made with the other time's photos only, which could end as a false processing issue or a
  wrong comparison. When both times were blank, no call was made, but the checks failed on a missing tag or asset.
- 2026-12-09: When no tag is visible in either slot, or the audit tag could not be read and the tagging photos
  show no tag, the tag number, tag position and tag label checks give one combined sentence. Before, the first
  case only asked for an audit close-up and the second gave two separate sentences.
- 2026-12-08: First version. One Gemini call for the whole audit, the verdict in code, the optional final
  message call, the `assetname` check, the serial number rule, the packaging rules, and the two-tag-numbers rule.
