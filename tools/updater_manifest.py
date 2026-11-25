"""Write latest.json for the app's "Check for updates" (run by the release workflow).

    python tools/updater_manifest.py --version 0.5.1 --msi path/to/Accounting-Intelligence_0.5.1_x64_en-US.msi \
        --repo owner/repo --notes-file notes.md --out latest.json

The app fetches https://github.com/<repo>/releases/latest/download/latest.json, so the manifest only takes effect once
the release is published (a draft is never "latest"). The signature is the `.msi.sig` the Tauri build writes when
TAURI_SIGNING_PRIVATE_KEY is set; the app checks it against the public key in tauri.conf.json before installing.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path


def manifest(version: str, msi: Path, repo: str, notes: str, pub_date: str) -> dict:
    if " " in msi.name:
        raise SystemExit(f"{msi.name}: GitHub replaces a space in an asset name with a dot; rename the file first")
    if f"_{version}_" not in msi.name:
        raise SystemExit(f"{msi.name} is not the installer for version {version}")
    signature_file = msi.with_name(msi.name + ".sig")
    if not signature_file.is_file():
        raise SystemExit(f"{signature_file.name} is missing: the installer has no update signature (is TAURI_SIGNING_PRIVATE_KEY set?)")
    return {
        "version": version,
        "notes": notes.strip(),
        "pub_date": pub_date,
        "platforms": {"windows-x86_64": {
            "signature": signature_file.read_text(encoding="utf-8").strip(),
            "url": f"https://github.com/{repo}/releases/download/v{version}/{msi.name}",
        }},
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--version", required=True)
    parser.add_argument("--msi", required=True, type=Path)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--notes-file", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    notes = args.notes_file.read_text(encoding="utf-8") if args.notes_file else ""
    now = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    args.out.write_text(json.dumps(manifest(args.version, args.msi, args.repo, notes, now), indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
