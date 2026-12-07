"""Write the built-in samples to samples/*.json (and one CSV example)."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from hos_auditor.samples import SAMPLES  # noqa: E402


def main() -> None:
    out = ROOT / "samples"
    out.mkdir(exist_ok=True)
    for key, sample in SAMPLES.items():
        (out / f"{key}.json").write_text(json.dumps(sample.as_dict(), indent=2) + "\n", encoding="utf-8")
    clean = SAMPLES["eleven_hour_violation"].as_dict()
    with (out / "eleven_hour_violation.csv").open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=["status", "start", "end", "note", "adverse"], lineterminator="\n")
        writer.writeheader()
        for event in clean["events"]:
            writer.writerow({k: event.get(k, "") for k in writer.fieldnames})
    print(f"wrote {len(SAMPLES) + 1} files to {out.name}/")


if __name__ == "__main__":
    main()
