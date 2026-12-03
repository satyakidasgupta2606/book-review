"""
Export every Firestore collection (including subcollections) to readable JSON, and
work out the schema from the data.

Firestore has no fixed schema, so the schema here is inferred: for each collection
path (document ids replaced by {id}), every field that appears, its type(s), in how
many documents it appears, and one example value.

Output (default folder: backend/firestore_export/<timestamp>/):
    data/<collection path>.json   one file per collection: [{"_id": ..., "_path": ..., fields...}]
    schema.json                   the inferred schema, machine-readable
    schema.md                     the same, as readable tables

The export contains personal data (emails, payments). Keep it private; firestore_export/
must stay out of git and out of the container (.gitignore / .dockerignore / .gcloudignore).

Run from the backend folder:
    uv run python scripts/export_firestore.py                       # everything
    uv run python scripts/export_firestore.py --collections book_review_users model_pricing
    uv run python scripts/export_firestore.py --schema-only         # schema files, no data files
    uv run python scripts/export_firestore.py --max-docs 200        # cap per collection (sample)

Each document read counts against Firestore's daily free reads (50,000/day).
"""
import argparse
import base64
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")   # the app loads .env in main.py; this script doesn't import main

from google.cloud.firestore_v1 import DocumentReference, GeoPoint  # noqa: E402

from app.core.firebase_client import init_firebase  # noqa: E402

EXAMPLE_CHARS = 80


# ── value conversion ──────────────────────────────────────────────────────────

def type_name(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, datetime):
        return "timestamp"
    if isinstance(value, DocumentReference):
        return "reference"
    if isinstance(value, GeoPoint):
        return "geopoint"
    if isinstance(value, (bytes, bytearray)):
        return "bytes"
    if isinstance(value, dict):
        return "map"
    if isinstance(value, list):
        return "array"
    return type(value).__name__          # e.g. Vector


def to_json(value):
    """Firestore value → JSON-safe value (timestamps as ISO, references as paths)."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, DocumentReference):
        return {"__ref__": value.path}
    if isinstance(value, GeoPoint):
        return {"__geo__": [value.latitude, value.longitude]}
    if isinstance(value, (bytes, bytearray)):
        return {"__bytes__": base64.b64encode(value).decode()}
    if isinstance(value, dict):
        return {k: to_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_json(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


# ── schema inference ──────────────────────────────────────────────────────────

class Schema:
    def __init__(self):
        # pattern → {"docs": n, "fields": {field: {"types": set, "count": n, "example": str}}}
        self.collections: dict = defaultdict(lambda: {"docs": 0, "fields": {}})

    def add(self, pattern: str, data: dict):
        entry = self.collections[pattern]
        entry["docs"] += 1
        seen: set[str] = set()
        self._walk(entry["fields"], "", data, seen)

    def _walk(self, fields: dict, prefix: str, data: dict, seen: set):
        for key, value in data.items():
            name = f"{prefix}{key}"
            f = fields.setdefault(name, {"types": set(), "count": 0, "example": None})
            kind = type_name(value)
            if kind == "array" and value:
                kind = "array<" + "|".join(sorted({type_name(v) for v in value})) + ">"
            f["types"].add(kind)
            if name not in seen:
                f["count"] += 1
                seen.add(name)
            if f["example"] is None and value not in (None, "", [], {}) and not isinstance(value, dict):
                text = json.dumps(to_json(value), ensure_ascii=False)
                f["example"] = text if len(text) <= EXAMPLE_CHARS else text[:EXAMPLE_CHARS] + "…"
            if isinstance(value, dict):
                self._walk(fields, name + ".", value, seen)

    def as_dict(self) -> dict:
        out = {}
        for pattern in sorted(self.collections):
            entry = self.collections[pattern]
            out[pattern] = {
                "documents": entry["docs"],
                "fields": {
                    name: {"types": sorted(f["types"]), "present_in": f["count"], "example": f["example"]}
                    for name, f in sorted(entry["fields"].items())
                },
            }
        return out

    def as_markdown(self) -> str:
        lines = ["# Firestore schema (inferred from the data)", "",
                 f"Exported {datetime.now(timezone.utc).isoformat(timespec='seconds')}. "
                 "A field missing from some documents is optional in practice.", ""]
        for pattern, entry in self.as_dict().items():
            lines += [f"## `{pattern}` — {entry['documents']} document(s)", "",
                      "| Field | Type(s) | In docs | Example |", "|---|---|---|---|"]
            for name, f in entry["fields"].items():
                example = (f["example"] or "").replace("|", "\\|")
                types = ", ".join(f["types"]).replace("|", "\\|")
                lines.append(f"| `{name}` | {types} | {f['present_in']}/{entry['documents']} | {example} |")
            lines.append("")
        return "\n".join(lines)


# ── walking the database ──────────────────────────────────────────────────────

def pattern_of(collection_path: str) -> str:
    """users/a@b.com/payments → users/{id}/payments"""
    parts = collection_path.split("/")
    return "/".join(p if i % 2 == 0 else "{id}" for i, p in enumerate(parts))


def export_collection(col, schema: Schema, data_dir: Path | None, max_docs: int | None):
    path = "/".join(col._path)          # e.g. book_review_users/a@b.com/payments
    rows = []
    # list_documents() also finds "missing" parent documents that only hold subcollections
    for i, ref in enumerate(col.list_documents()):
        if max_docs is not None and i >= max_docs:
            break
        snap = ref.get()
        if snap.exists:
            data = snap.to_dict() or {}
            schema.add(pattern_of(path), data)
            if data_dir is not None:
                rows.append({"_id": ref.id, "_path": ref.path, **to_json(data)})
        for sub in ref.collections():
            export_collection(sub, schema, data_dir, max_docs)

    if data_dir is not None and rows:
        target = data_dir / (path.replace("/", "__") + ".json")
        target.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--collections", nargs="*", help="top-level collections to export (default: all)")
    parser.add_argument("--schema-only", action="store_true", help="write schema files only, no data")
    parser.add_argument("--max-docs", type=int, help="read at most this many documents per collection")
    parser.add_argument("--out", help="output folder (default: backend/firestore_export/<timestamp>)")
    args = parser.parse_args()

    db = init_firebase()
    if db is None:
        print("Could not connect to Firestore. Check FIREBASE_CREDENTIALS_PATH / firebase_credentials.json.")
        return 1

    out = Path(args.out) if args.out else BACKEND / "firestore_export" / datetime.now().strftime("%Y%m%d_%H%M%S")
    data_dir = None if args.schema_only else out / "data"
    (data_dir or out).mkdir(parents=True, exist_ok=True)

    names = args.collections or [c.id for c in db.collections()]
    schema = Schema()
    for name in names:
        print(f"Reading {name} …")
        export_collection(db.collection(name), schema, data_dir, args.max_docs)

    (out / "schema.json").write_text(json.dumps(schema.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "schema.md").write_text(schema.as_markdown(), encoding="utf-8")

    total = sum(e["docs"] for e in schema.collections.values())
    print(f"\n{total} document(s) in {len(schema.collections)} collection pattern(s) → {out}")
    for pattern, entry in sorted(schema.collections.items()):
        print(f"  {pattern}: {entry['docs']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
