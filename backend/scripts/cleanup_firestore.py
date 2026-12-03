"""
Remove leftovers of the old billing systems from Firestore, and list user records that
need a decision.

What it removes (with --apply):
  1. book_review_users/{email}.token_balances      the first billing system's per-model token
                                                    balances; nothing reads or writes it now
  2. book_review_users/{email}/payments/{id}/token_log/*
                                                    per-call token logs of the per-model credit
                                                    system; nothing writes or reads them now
  3. model_pricing entries whose model_id starts with "bge:"   BGE was removed from the app

What it only lists (nothing is changed):
  4. users that have a wallet / payments but no book_review_users document (no profile)
  5. user documents with no profile fields (no email or name), e.g. empty after step 1

Payment documents themselves are kept: they are the payment history.

Safety: dry run by default (prints what it would do, writes nothing). Each user's
token_balances is only removed when their wallet shows the old credit was already moved
into the balance (legacy_migrated), so no credit can be lost.

Run from the backend folder (take an export first: scripts/export_firestore.py):
    uv run python scripts/cleanup_firestore.py            # dry run
    uv run python scripts/cleanup_firestore.py --apply    # make the changes
"""
import argparse
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")   # the app loads .env in main.py; this script doesn't import main

from google.cloud import firestore  # noqa: E402

from app.config import COLLECTION_MODEL_PRICING, COLLECTION_USERS  # noqa: E402
from app.core.firebase_client import init_firebase  # noqa: E402

PROFILE_FIELDS = ("email", "first_name", "last_name")
BATCH_SIZE = 400          # Firestore allows 500 writes per batch


def delete_docs(db, refs: list, apply: bool) -> int:
    if apply:
        for i in range(0, len(refs), BATCH_SIZE):
            batch = db.batch()
            for ref in refs[i:i + BATCH_SIZE]:
                batch.delete(ref)
            batch.commit()
    return len(refs)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    args = parser.parse_args()

    db = init_firebase()
    if db is None:
        print("Could not connect to Firestore. Check FIREBASE_CREDENTIALS_PATH / firebase_credentials.json.")
        return 1

    print("APPLYING" if args.apply else "DRY RUN (nothing is written; add --apply)")
    balances_removed = logs_removed = 0
    no_profile, empty_docs = [], []

    # list_documents() also returns user ids that only exist as a parent of subcollections
    for user_ref in db.collection(COLLECTION_USERS).list_documents():
        email = user_ref.id
        snap = user_ref.get()
        data = (snap.to_dict() or {}) if snap.exists else None
        subcollections = [c.id for c in user_ref.collections()]

        wallet = user_ref.collection("wallet").document("balance").get()
        migrated = wallet.exists and bool((wallet.to_dict() or {}).get("legacy_migrated"))

        # 1. token_balances
        if data is not None and "token_balances" in data:
            if migrated or not subcollections:
                print(f"\n{email}: remove token_balances ({len(data['token_balances'])} model(s))")
                if args.apply:
                    user_ref.update({"token_balances": firestore.DELETE_FIELD})
                data = {k: v for k, v in data.items() if k != "token_balances"}
                balances_removed += 1
            else:
                print(f"\n{email}: token_balances kept — wallet not migrated yet (open the app once as this user)")

        # 2. token_log subcollections
        for pay in user_ref.collection("payments").list_documents():
            logs = list(pay.collection("token_log").list_documents())
            if logs:
                print(f"  {email} payment {pay.id}: delete {len(logs)} token_log entr{'y' if len(logs) == 1 else 'ies'}")
                logs_removed += delete_docs(db, logs, args.apply)

        # 4 / 5. records that need a decision
        if data is None and subcollections:
            no_profile.append((email, subcollections))
        elif data is not None and not any(data.get(f) for f in PROFILE_FIELDS):
            empty_docs.append((email, sorted(data), subcollections))

    # 3. BGE pricing entries
    bge = [d for d in db.collection(COLLECTION_MODEL_PRICING).stream()
           if str((d.to_dict() or {}).get("model_id", "")).startswith("bge:")]
    for d in bge:
        print(f"\nmodel_pricing/{d.id}: delete ({(d.to_dict() or {}).get('display_name', d.id)})")
        if args.apply:
            d.reference.delete()

    print("\n── Needs your decision (nothing changed) ──")
    if not no_profile and not empty_docs:
        print("  none")
    for email, subs in no_profile:
        print(f"  {email}: has {', '.join(subs)} but NO user document (no profile; can't be listed in the console)")
    for email, fields, subs in empty_docs:
        print(f"  {email}: user document has no profile fields "
              f"(fields: {', '.join(fields) or 'none'}; subcollections: {', '.join(subs) or 'none'})")

    verb = "Done" if args.apply else "Would do"
    print(f"\n{verb}: token_balances removed from {balances_removed} user(s), "
          f"{logs_removed} token_log entr{'y' if logs_removed == 1 else 'ies'} deleted, "
          f"{len(bge)} BGE pricing entr{'y' if len(bge) == 1 else 'ies'} deleted.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
