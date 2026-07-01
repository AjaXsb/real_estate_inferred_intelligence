"""One-off cleanup: collapse historical duplicate offer rows.

    python -m scripts.dedupe_offers           # dry-run, prints what it would delete
    python -m scripts.dedupe_offers --apply   # actually delete + bust pool caches

A duplicate = same property, same documents (contract_doc_id + loan_doc_id) and
identical reconciled identity fields -- i.e. the same offer submitted more than
once before idempotent-resubmit handling existed. The earliest-submitted row in
each group is kept; the rest are deleted. No other table references offers, so
deletion is safe.
"""
import asyncio
import json
import sys
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select

from src.db.base import SessionLocal
from src.models.offer import Offer
from src.services import pool_cache
from src.services.offer import _OFFER_IDENTITY_FIELDS


def _identity_key(offer: Offer) -> tuple:
    """Hashable signature of an offer's documents + identity fields. Decimals and
    dicts are normalised so logically-equal offers produce an equal key."""
    parts = [str(offer.property_id), str(offer.contract_doc_id), str(offer.loan_doc_id)]
    for field in _OFFER_IDENTITY_FIELDS:
        val = getattr(offer, field)
        if isinstance(val, Decimal):
            parts.append(f"d:{val.normalize()}")
        elif isinstance(val, (dict, list)):
            parts.append("j:" + json.dumps(val, sort_keys=True, default=str))
        else:
            parts.append(f"v:{val!r}")
    return tuple(parts)


def find_duplicate_groups(db) -> list[list[Offer]]:
    """Return groups of >1 offers sharing an identity key, each group ordered
    oldest-first (the survivor is groups[0])."""
    offers = db.scalars(select(Offer).order_by(Offer.submitted_at.asc())).all()
    groups: dict[tuple, list[Offer]] = defaultdict(list)
    for offer in offers:
        groups[_identity_key(offer)].append(offer)
    return [g for g in groups.values() if len(g) > 1]


def dedupe_duplicate_offers(apply: bool) -> None:
    db = SessionLocal()
    try:
        groups = find_duplicate_groups(db)
        if not groups:
            print("No duplicate offers found.")
            return

        affected_properties = set()
        deleted = 0
        for group in groups:
            survivor, *dups = group
            print(
                f"property={survivor.property_id} buyer={survivor.buyer_name!r}: "
                f"keep {survivor.id} (submitted {survivor.submitted_at}), "
                f"drop {len(dups)}"
            )
            for dup in dups:
                print(f"    - {dup.id} (submitted {dup.submitted_at})")
                affected_properties.add(survivor.property_id)
                if apply:
                    db.delete(dup)
                deleted += 1

        if not apply:
            print(f"\nDry-run: would delete {deleted} offer(s). Re-run with --apply.")
            return

        db.commit()
        for property_id in affected_properties:
            asyncio.run(pool_cache.invalidate(property_id))
        print(f"\nDeleted {deleted} duplicate offer(s); invalidated "
              f"{len(affected_properties)} property pool cache(s).")
    finally:
        db.close()


if __name__ == "__main__":
    dedupe_duplicate_offers(apply="--apply" in sys.argv)
