"""Verify every byte-identical historical source and the preserved freeze hashes."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def sha(content):
    return hashlib.sha256(content).hexdigest()


def main():
    snapshot = ROOT / "historical/code_snapshot"
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    for name, expected in manifest.items():
        if sha((snapshot / name).read_bytes()) != expected:
            raise ValueError("Snapshot mismatch: " + name)
    freeze = json.loads((ROOT / "historical/acquisition/freeze.json").read_text(encoding="utf-8"))
    if sha((snapshot / "manifest.json").read_bytes()) != freeze["file_hashes"]["code_snapshot/manifest.json"]:
        raise ValueError("Snapshot manifest differs from the preserved freeze record")
    if manifest != freeze["source_hashes"]:
        raise ValueError("Snapshot file hashes differ from the preserved freeze record")
    hashes = json.loads((ROOT / "historical/source_hashes.json").read_text(encoding="utf-8"))
    checked = 0
    for name in ["assignment", "payload"]:
        content = b"".join(p.read_bytes() for p in sorted((ROOT / "historical/acquisition" / (name + "_parts")).glob("part*.txt")))
        original_name = "assignment.json" if name == "assignment" else "payloads.jsonl"
        if sha(content) != hashes[original_name]:
            raise ValueError("Joined source mismatch: " + original_name)
        checked += 1
    for path in (ROOT / "historical/acquisition").glob("*"):
        if path.is_file() and sha(path.read_bytes()) != hashes[path.name]:
            raise ValueError("Historical evidence mismatch: " + path.name)
        if path.is_file():
            checked += 1
    freeze_text = (ROOT / "historical/acquisition/freeze.sha256").read_text().split()[0]
    if freeze_text != sha((ROOT / "historical/acquisition/freeze.json").read_bytes()):
        raise ValueError("Original freeze.sha256 no longer matches freeze.json")
    print(json.dumps({"status": "verified", "snapshot_source_files": len(manifest),
                      "acquisition_files": checked, "api_calls": 0}, indent=2))


if __name__ == "__main__":
    main()
