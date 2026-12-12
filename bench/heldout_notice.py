"""Prints the held-out results as a GitHub Actions notice, so they are readable on the public run page."""

import json
import sys
from pathlib import Path

path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "out" / "heldout.json"
title = sys.argv[2] if len(sys.argv) > 2 else "Held-out benchmark"
r = json.loads(path.read_text(encoding="utf-8"))
parts = [f"packets {r['packets']} (OCR {'on' if r['ocr'] else 'off'})",
         f"agree {r['agree']}/{r['requirements']}", f"unsafe {r['unsafe_false_pass']}",
         f"poisoned passed {r['poisoned_passed']}", f"conservative {r['conservative']}",
         f"fields {r['fields']['hits']}/{r['fields']['total']}"]
for layout, v in sorted(r["by_layout"].items()):
    parts.append(f"{layout}: agree {v.get('agree', 0)}/{v.get('total', 0)}, unsafe {v.get('unsafe', 0)}, "
                 f"fields {v.get('field_hits', 0)}/{v.get('fields', 0)}")
print(f"::notice title={title}::" + " | ".join(parts))
for row in r.get("packets_detail", []):
    if row.get("unsafe"):
        detail = (f"{row['id']} ({row['layout']} of {row['base']}): unsafe {row['unsafe']}; "
                  f"labelled {row['labelled']}; extracted {row['extracted']}")
        print(f"::error title={title}: unsafe packet::" + detail.replace("%", "%25"))
