"""Prints the held-out results as a GitHub Actions notice, so they are readable on the public run page."""

import json
from pathlib import Path

r = json.loads((Path(__file__).parent / "out" / "heldout.json").read_text(encoding="utf-8"))
parts = [f"packets {r['packets']} (OCR {'on' if r['ocr'] else 'off'})",
         f"agree {r['agree']}/{r['requirements']}", f"unsafe {r['unsafe_false_pass']}",
         f"poisoned passed {r['poisoned_passed']}", f"conservative {r['conservative']}",
         f"fields {r['fields']['hits']}/{r['fields']['total']}"]
for layout, v in sorted(r["by_layout"].items()):
    parts.append(f"{layout}: agree {v.get('agree', 0)}/{v.get('total', 0)}, unsafe {v.get('unsafe', 0)}, "
                 f"fields {v.get('field_hits', 0)}/{v.get('fields', 0)}")
print("::notice title=Held-out benchmark::" + " | ".join(parts))
