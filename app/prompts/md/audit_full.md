EXTRA DETAIL - also include these fields in the same JSON reply:
- Inside the "tagging" object and inside the "audit" object:
  - "cosmetic_condition": a short phrase.
  - "structural_condition": a short phrase.
  - "functional_status": "Fully functional" | "Appears functional" | "Partially functional" |
    "Non-functional" | "Cannot determine".
  - "cleanliness": "Clean" | "Lightly soiled" | "Moderately dirty" | "Heavily soiled".
  - "wear_level": "None" | "Minimal" | "Moderate" | "Heavy" | "Severe".
  - "usability": a short phrase.
  - "repair_recommendation": a short phrase, or "None needed".
  - "estimated_remaining_life": a short phrase.
  - "missing_parts": a list of short strings, [] when none.
- In each item of "damage_items":
  - "detail": a short phrase.
  - "affects_function": true or false.
  - "repair_needed": "none" | "cosmetic_only" | "recommended" | "required".
  - "repair_urgency": "none" | "monitor" | "scheduled" | "immediate".
