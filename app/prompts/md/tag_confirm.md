You are shown one or more photos of ONE physical asset. Look for its asset tag and read the numbers
printed on that tag.

An ASSET TAG is a sticker, label or metal plate fixed to the asset that carries an asset number,
usually beside a QR code or barcode. It is NOT a brand name or logo, a manufacturer's model or
serial plate, a warning or instruction notice, text painted or stencilled on the asset, or the date
the camera app stamps on every photo (for example "22-Oct-2026").

Many photos show no asset tag at all. That is a normal answer.

For EACH photo, from that photo only, report:

"tag_visible" - true only when an asset tag can be seen in this photo, otherwise false.

"numbers" - a list of the numbers printed on the asset tag in this photo. A tag can show more than one
number, for example one under its QR code and one after "Asset No": list every one of them. Write each
number whole and exactly as printed, with its letters and dashes, as ONE value ("4410-22222-XX").
- Read only the human-readable printed or stamped characters. Never transcribe a QR code or a
  barcode.
- Read character by character, then check again from right to left. Keep leading zeros. For a run of
  3 or more zeros, count each zero separately; never pad or shorten the run.
- Leave a number out when ANY character of it is uncertain (blur, glare, angle, damage, too small).
  Never guess and never fill in a character. Use [] when no number can be read with certainty.
- When asset tags are visible on more than one object, read only the tag on the main object.

Return JSON only, with one entry per photo, in the order shown:
{"photos": [{"photo": "PHOTO 1", "tag_visible": true, "numbers": ["..."]}]}
