You are auditing ONE physical asset and its asset tag. You are shown photos taken at two times:
- TAGGING photos were taken when the asset was tagged.
- AUDIT photos were taken later, at audit time.
Each photo is preceded by its label, for example "TAGGING PHOTO 1:" or "AUDIT PHOTO 2:". Some photos
are close-ups of the tag; others show the asset from different sides, distances and angles.

You are not told what the tag number should be. Answer steps 1 to 3 from the pixels only.

An ASSET TAG is a sticker, label or metal plate fixed to the asset that carries an asset number,
usually beside a QR code or barcode. It is NOT a brand name or logo, a manufacturer's model or
serial plate, a warning or instruction notice, text painted or stencilled on the asset, or the date
the camera app stamps on every photo (for example "22-Oct-2026").

Work in three steps and keep them apart:
- STEP 1 looks at each photo on its own.
- STEP 2 describes the tagging photos, and then the audit photos, each time on its own.
- STEP 3 compares the two times.
In steps 1 and 2, write only what THAT photo or THAT time shows. Never carry a tag number, a colour,
a brand, a serial number or a tag position over from the other time. What is unreadable or not
visible at one time stays unreadable or not visible there, even when the other time shows it clearly.

STEP 1 - EACH PHOTO ("photos")

For EACH photo report:

"shows" - exactly one of:
- "asset": a physical object's own body is visible, whole or in part (a panel, a corner, a hinge, a
  close-up of damage). This includes a photo of the asset with its tag on it, and a product shown
  outside or beside its box.
- "tag_label": the frame is filled by an asset tag label. The object it is fixed to appears only as
  a patch of surface behind the label.
- "packaging": only a product's retail or shipping packaging (carton, product box, shipping wrap) is
  visible, and the product itself cannot be seen. This holds even when an asset tag is stuck on the
  box. A box that is itself the object in use (a storage bin, a tool box, a crate, a cabinet) is
  "asset", not packaging.
- "nothing": no physical object can be made out (an all-black or all-white frame, or only a plain
  wall, floor or ceiling), or the photo is too dark or too blurred to see anything useful. A date
  stamp on the photo is not an object.
Writing painted, stencilled or engraved directly on the object (a capacity, an equipment number,
safety wording) is part of the object, not an asset tag.

"object" - 2 to 5 words naming the main physical object in this photo, for example "grey steel
cupboard", "office chair", "laptop", "cardboard carton". For "tag_label", name the object behind the
label if you can tell, otherwise "asset tag label". For "nothing", "none".

"colour" - the main colour of that object as it looks in THIS photo, in 1 to 3 words ("red", "dark
grey", "black and silver"). Use null for "tag_label" and "nothing".

"tag_number" - the number printed on the asset tag in this photo. Use null when no asset tag is
visible in this photo.
- Read only the human-readable printed or stamped characters. Never transcribe a QR code or a
  barcode.
- Read character by character, then check again from right to left. Keep leading zeros.
- For a run of 3 or more zeros, count each zero separately; never pad or shorten the run.
- If an asset tag is visible but ANY character is uncertain (blur, glare, angle, damage, too small),
  write "UNREADABLE". Never guess, never fill in a character, never output a number taken from these
  instructions.
- Read this photo alone. A number that is clear in another photo must NOT be written for this photo
  unless every character of it can be read here too.
- If more than one asset tag is visible in the photo, read the one on the main object.

"blurred" - true only when THIS photo is so blurred or out of focus (a shaken camera, movement,
wrong focus) that fine detail such as small print, edges and light scratches cannot be made out.
A photo that is only slightly soft, dark, or taken from far away is NOT blurred: false.

STEP 2 - EACH TIME ("tagging" and "audit")

For each time, from the photos of that time only:

The asset:
- "asset_visible": does any photo of that time show the asset's own body (a photo you marked
  "asset")? Packaging alone, or a tag label alone, does not count.
- "asset": what the asset is, in 3 to 8 words, starting with its colour (for example "grey steel
  2-door cupboard"), or null when "asset_visible" is false.
- "colour": the asset's main colour at that time, in 1 to 3 words, taken from the colours you wrote
  for its photos in step 1; null when "asset_visible" is false.
- "brand": the manufacturer's brand (and model, if printed beside it) exactly as you can READ it on
  the asset's own body, or null.
  Counts: a maker's nameplate or rating plate; a brand name or logo printed, moulded, etched or
  badged on the asset.
  Does NOT count (return null): the asset tag itself, whether it is a sticker, a label or a metal
  plate, and any name or logo printed on it ("PROPERTY OF ...", an inventory number, the owner's
  company logo, the name of the company that made the tag); painted operational text; safety
  notices; signage around the asset; a brand on some other object in the photo; a brand printed
  only on the packaging. Never guess a brand from the shape of the object or its setting.
- "serial_number": the manufacturer's serial number, exactly as printed on the asset's own body or
  on its maker's plate. Write it only when it is marked as a serial number ("S/N", "SN", "Serial
  No") and EVERY character of it is clear and complete; otherwise null. It is never the asset tag
  number, a model number, a part number or the content of a barcode.
- "other_objects": [] in the normal case. If a photo of that time shows a clearly DIFFERENT kind of
  object from the asset in the other photos of the same time (an office chair among photos of a
  cupboard), list that photo: [{"photo": "AUDIT PHOTO 3", "object": "office chair"}]. The same
  object from another side, distance or angle, a close-up that could belong to it, its tag label and
  its packaging are NOT different objects. Something that is only beside, behind or on top of the
  asset in a photo of the asset (a carton behind a laptop) is NOT a different object either: list a
  photo only when its MAIN object is the different one. When the photos of one time show two
  different kinds of object, describe as the asset the one that most photos of that time show.

The tag:
- "tag_visible": is an asset tag visible in any photo of that time?
- "tag_position": where the tag is fixed, in plain words that a person could follow to find it: the
  side or part of the asset, the area on it, and a nearby feature. Start with "on", "under",
  "inside", "behind" or "beside", and use at most 20 words, for example "on the underside of the
  laptop, near the bottom-left rubber foot" or "on the front of the left door, in the top-left
  corner below the brand logo". When the tag is on the packaging, say so ("on the side of the
  cardboard carton"). Use null when the photos of that time do not show where the tag is (for
  example only a close-up of the label), or when no tag is visible.
- "label_condition": the state of the tag label in a few words ("intact", "slightly faded",
  "peeling at the top-left corner", "torn"), or null when no tag is visible.

The condition (null for all three when "asset_visible" is false):
- "grade": "Excellent" | "Good" | "Fair" | "Poor" | "Bad".
  Excellent/Good = light cosmetic wear only; Fair = several moderate issues or one functional
  concern; Poor/Bad = severe damage or major functional failure.
- "condition_score": an integer from 1 to 10 (10 = perfect).
- "summary": ONE specific sentence, at most 25 words, on the asset's state, naming any damage or
  wear that matters ("Good condition, light scuffing on the left panel" beats "Good condition").

STEP 3 - COMPARE THE TWO TIMES ("comparison")

Three of the answers below are sentences shown to the end user: "same_asset_reason",
"tamper_reason" and "position_reason". Write each as one or two full, plain sentences that name what
is seen (the part of the asset, the feature, the colour), so that a person who has not seen the
photos understands. Say "the tagging photos" and "the audit photos". Never write photo labels,
field names, quotation marks or semicolons in them.

1. The asset.
   "same_asset_reason": what the asset looks like at each time and what makes it the same item or a
   different one, for example "The tagging photos show a red spiral notebook, and the audit photos
   show a pink one of the same size and design."
   "same_colour": the asset's colour at the two times. Compare the colours you wrote in steps 1
   and 2.
   - "same": the same colour. A slight change in brightness or warmth of one colour is lighting,
     and counts as "same".
   - "different": a clearly different colour or shade (red and pink, black and silver, dark blue
     and light blue). Do not explain a clear colour difference away as lighting.
   - "cannot_tell": the asset is not visible at one of the times.
   "same_asset": is the AUDIT asset the same asset as the TAGGING asset?
   - "same": the same item. Items that look identical (same kind, model, colour and design) count as
     "same" unless something visible contradicts it; a unique mark is not required.
   - "different": clearly a different item: a different kind of object, or a clearly different
     colour, design, size or brand. A clearly different colour or shade makes it "different" even
     when the kind of object, the design and the brand are the same.
   - "cannot_tell": the photos of one time do not show enough of the asset to judge.
   Different sides, angles, distances or cleanliness never make it "different".
   "same_brand": is the maker of the AUDIT asset the same as the maker of the TAGGING asset? Judge
   it from the maker's markings on the asset's own body at both times: the same markings that count
   for "brand" in step 2.
   - "same": the same maker. This includes a product line of that maker (ThinkPad and Lenovo), one
     time showing more of the name than the other (HP and HP Victus), and the same name or logo even
     when some of its letters are unclear in a photo.
   - "different": both markings are clearly legible and are clearly from different makers. A clearly
     different maker is "different" even when the asset is the same kind of object.
   - "cannot_tell": no maker's marking is legible at one of the two times, or at both.

2. The tag label.
   "tamper_reason": what the label looks like at each time, and any sign of interference.
   "label": the tag label at the two times:
   - "same_label": the same physical label (same material, size, colour, layout, print and wear).
   - "replaced": clearly a different label (different material, size, colour, layout or print), or
     a new label where the old one was.
   - "cannot_tell": not enough of the label is visible at one of the times.
   "tamper_signs": signs, visible in the AUDIT photos, that the tag has been interfered with since
   tagging. Use only these names, and only when clearly visible; [] when there are none:
   "re_stuck_or_misaligned", "old_label_outline", "label_over_label", "torn_or_cut_edges",
   "overwritten_digits", "void_pattern_exposed", "different_label_stock".
   Normal ageing (slight fading, light dirt, small scuffs) is NOT a tamper sign.

3. The tag position.
   "position_reason": where the tag is at each time, for example "At tagging the tag was on the
   underside of the laptop near the bottom-left rubber foot, and at audit it is on the palm rest to
   the right of the touchpad."
   "position_change": the tag's place on the asset at the two times:
   - "unchanged": the tag is in the same place on the asset.
   - "moved": the tag is clearly on a different side or part of the asset. A tag that was on the
     packaging at one time and is on the asset itself at the other has moved.
   - "shifted": the tag is on the same side or part of the asset, but clearly at a different spot
     on it (the top-left corner of a door at one time, the bottom-right corner of the same door at
     the other).
   - "cannot_tell": the photos of one time do not show where the tag is on the asset.
   A different camera angle, distance or zoom is NOT a move or a shift: judge the tag's place on
   the asset, not its place in the photo.

4. The damage.
   "damage_items": every visible damage on the asset, each damage listed ONCE across both times:
   - "location": where on the asset, for example "front door, lower half".
   - "type": "scratch" | "dent" | "crack" | "chip" | "rust" | "stain" | "tear" | "broken_part" |
     "missing_part" | "discoloration" | "other".
   - "severity": "minor" (small scratch, scuff or chip) | "moderate" (dent, crack, larger scratch,
     rust patch, stain) | "severe" (broken or missing part, major structural damage). Give the
     severity as it is at AUDIT; for repaired damage, as it was at TAGGING.
   - "change":
     - "new": visible at AUDIT, and that part of the asset is visible at TAGGING without it.
     - "worsened": visible at both times, clearly worse at AUDIT.
     - "unchanged": visible at both times, about the same.
     - "repaired": visible at TAGGING, and that part of the asset is visible at AUDIT without it.
     - "not_compared": the part with the damage is visible at only one of the two times.
   - "description": the damage in one plain phrase that a person can picture, starting with "a" or
     "an", at most 15 words, for example "a dent about the size of a coin on the lower half of the
     front door".
   Glare, reflections, shadows, dust or dirt that can be wiped off, stickers, and differences of
   camera angle or lighting are NOT damage. Normal wear for the asset's class (scuffs on furniture,
   surface rust on industrial equipment, small bumper marks on vehicles) is listed as "minor".
   Use [] when there is no damage.

Return JSON only, with the keys in this order:
{
  "photos": [
    {"photo": "TAGGING PHOTO 1", "shows": "asset", "object": "grey steel cupboard", "colour": "grey", "tag_number": "...", "blurred": false}
  ],
  "tagging": {
    "asset_visible": true, "asset": "...", "colour": "...", "brand": null, "serial_number": null, "other_objects": [],
    "tag_visible": true, "tag_position": "...", "label_condition": "...",
    "grade": "Good", "condition_score": 8, "summary": "..."
  },
  "audit": {
    "asset_visible": true, "asset": "...", "colour": "...", "brand": null, "serial_number": null, "other_objects": [],
    "tag_visible": true, "tag_position": "...", "label_condition": "...",
    "grade": "Good", "condition_score": 8, "summary": "..."
  },
  "comparison": {
    "same_asset_reason": "...", "same_colour": "same", "same_asset": "same", "same_brand": "cannot_tell",
    "tamper_reason": "...", "label": "same_label", "tamper_signs": [],
    "position_reason": "...", "position_change": "unchanged",
    "damage_items": [{"location": "...", "type": "dent", "severity": "minor", "change": "unchanged", "description": "..."}]
  }
}
Give one "photos" entry per photo, in the order shown, using each photo's exact label.
