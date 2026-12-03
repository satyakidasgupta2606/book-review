"""
Remove the model name from old (per-model) payments in Payment History.

Before the single balance, each top-up bought credit for one model, so those payment
records carry a `model_id`. Their unspent credit has already been moved into the
balance. This script renames `model_id` to `legacy_model_id` on those payments, so
Payment History shows them as "Balance top-up" instead of a model name. The original
model stays in the record for audit; nothing is deleted and no amount changes.

Safety:
  * Dry run by default: prints what would change and writes nothing.
  * A user's payments are only changed after their old credit has been moved into the
    balance (wallet flag `legacy_migrated`). With --apply, a user who hasn't been
    migrated yet is migrated first, with the app's own function, so no credit is lost.
  * Payments still "active" or "wait" (unspent old credit) are never touched.

Run from the backend folder:
    uv run python scripts/remove_payment_models.py                 # dry run, all users
    uv run python scripts/remove_payment_models.py --email a@b.com # dry run, one user
    uv run python scripts/remove_payment_models.py --apply         # make the changes
"""
import argparse
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")   # the app loads .env in main.py; this script doesn't import main

from google.cloud import firestore  # noqa: E402

from app.config import COLLECTION_USERS  # noqa: E402
from app.core.firebase_client import get_wallet_balance, init_firebase  # noqa: E402


def wallet_migrated(db, email: str) -> bool:
    snap = db.collection(COLLECTION_USERS).document(email).collection("wallet").document("balance").get()
    return snap.exists and bool((snap.to_dict() or {}).get("legacy_migrated"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    parser.add_argument("--email", help="only this user")
    args = parser.parse_args()

    db = init_firebase()
    if db is None:
        print("Could not connect to Firestore. Check FIREBASE_CREDENTIALS_PATH / firebase_credentials.json.")
        return 1

    users = [args.email] if args.email else [d.id for d in db.collection(COLLECTION_USERS).stream()]
    changed = skipped = 0
    print(("APPLYING" if args.apply else "DRY RUN (nothing is written; add --apply)") + f" — {len(users)} user(s)\n")

    for email in users:
        payments_col = db.collection(COLLECTION_USERS).document(email).collection("payments")
        legacy = [(d.id, d.to_dict() or {}) for d in payments_col.stream() if (d.to_dict() or {}).get("model_id")]
        if not legacy:
            continue

        if not wallet_migrated(db, email):
            if not args.apply:
                print(f"{email}: old credit not yet moved to the balance — will be migrated first with --apply")
            else:
                get_wallet_balance(db, email)          # the app's one-off migration
                if not wallet_migrated(db, email):
                    print(f"{email}: migration failed — skipped")
                    skipped += len(legacy)
                    continue
                print(f"{email}: old credit moved to the balance")
                legacy = [(d.id, d.to_dict() or {}) for d in payments_col.stream()
                          if (d.to_dict() or {}).get("model_id")]

        for pid, p in legacy:
            if p.get("status") in ("active", "wait"):
                print(f"  {email} {pid}: still {p['status']} (unspent old credit) — skipped")
                skipped += 1
                continue
            print(f"  {email} {pid}: {p['model_id']}  ${p.get('total_charged_usd', 0):.2f}  "
                  f"{(p.get('created_at') or '')[:19]}  → legacy_model_id")
            if args.apply:
                payments_col.document(pid).update({
                    "legacy_model_id": p["model_id"],
                    "model_id": firestore.DELETE_FIELD,
                })
            changed += 1

    verb = "Changed" if args.apply else "Would change"
    print(f"\n{verb} {changed} payment(s); skipped {skipped}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
