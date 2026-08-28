import argparse
import asyncio
import json
import os
import re
import secrets
import sys

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

GRID_FILE = os.path.join(REPO_ROOT, "grid_converted.json")

def load_events():
    with open(GRID_FILE, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    events = {}
    for item in raw:
        eid = int(item["EventID"])
        events[eid] = {
            "id": eid,
            "name": str(item.get("Event", "") or "").strip(),
            "building": str(item.get("Building", "") or "").strip(),
            "venue": str(item.get("Venue", "") or "").strip(),
        }
    return events


def gen_password() -> str:
    return f"tams{secrets.randbelow(1000):03d}"


def build_manifest(events, cycles: int = 2):
    records = []
    for eid in sorted(events):
        ev = events[eid]
        for n in range(1, cycles + 1):
            records.append({
                "username": f"{re.sub(r'\s+', '_', ev['name'])}_mod{n}",
                "password": gen_password(),
                "event_id": eid,
                "event_name": ev["name"],
                "building": ev["building"],
                "venue": ev["venue"],
            })
    return records


async def upsert(db, records, dry_run):
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError
    from backend.app.crud import hash_password
    from backend.app.models import User

    inserted, skipped = [], []
    existing = set((await db.scalars(select(User.username))).all())
    for rec in records:
        if rec["username"] in existing:
            skipped.append(rec["username"])
            continue
        if dry_run:
            inserted.append(rec["username"])
            continue
        db.add(User(
            username=rec["username"],
            password_hash=hash_password(rec["password"]),
            role="moderator",
            event_id=rec["event_id"],
            active=True,
        ))
        existing.add(rec["username"])  
    if not dry_run:
        try:
            await db.commit()
            inserted = [r["username"] for r in records if r["username"] in existing and r["username"] not in skipped]
        except IntegrityError:
            await db.rollback()
    return inserted, skipped


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=os.path.join(REPO_ROOT, "seeded_mods.json"))
    parser.add_argument("--cycles", type=int, default=2, help="mods per event")
    parser.add_argument("--dry-run", action="store_true", help="build manifest without writing to DB")
    args = parser.parse_args()

    events = load_events()
    records = build_manifest(events, args.cycles)
    print(f"[seed] Loaded {len(events)} events; generated {len(records)} mod accounts.")

    if args.dry_run:
        inserted, skipped = [r["username"] for r in records], []
    else:
        from backend.app.db import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            inserted, skipped = await upsert(db, records, dry_run=False)

    manifest = {
        "generated": len(records),
        "inserted": len(inserted),
        "skipped_existing": len(skipped),
        "mods_per_event": args.cycles,
        "note": "Passwords are random and stored as PBKDF2 hashes in the users table. Distribute securely.",
        "moderators": records,
    }
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
    print(f"[seed] Manifest written to {args.out}")
    print(f"[seed] Inserted {len(inserted)}, skipped {len(skipped)} (already exist).")
    if args.dry_run:
        print("[seed] --dry-run: DB not modified.")
    return manifest


if __name__ == "__main__":
    asyncio.run(main())
