"""
parties.py — Who a firearm came from and went to, as recorded at the time

A firearm links to the dealer (FFL) or individual on either side of a
transfer, but their own record changes: they move, renew a license or change
their name. The bound book must keep saying what was true for the
transaction, so their details are copied onto the firearm when it is recorded
(the *_saved_* columns) and everything that prints them uses the copy.

    save_details()           copy the details for a new or changed transaction
    details()                what to print for one side of a firearm
    update_transactions()    after a dealer or individual was edited: fill gaps
                             and, if asked, correct a mistake
    save_missing_details()   at startup: copy details for older entries

A name, address, date of birth or ID typed for an "Other" source or recipient
is stored on the firearm already and has no copy.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

from datetime import date

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models import FFL, Firearm, Individual

# The details copied for each side. The rule asks for a date of birth and ID
# only for recipients.
PARTS = {
    "acquired_from": ("name", "address"),
    "disposed_to": ("name", "address", "birth_date", "identification"),
}


def current_details(party) -> dict:
    """A dealer's or individual's details as their own record has them now."""
    state_zip = " ".join(filter(None, [party.state, party.zip_code]))
    found = {
        "address": ", ".join(filter(None, [party.address_line1, party.address_line2,
                                           party.city, state_zip])) or None,
        "birth_date": None,
        "identification": None,
    }
    if isinstance(party, Individual):
        found["name"] = f"{party.first_name} {party.last_name}"
        found["birth_date"] = party.date_of_birth
        if party.dl_number:
            found["identification"] = " ".join(
                filter(None, ["Driver's license", party.dl_state, party.dl_number]))
    else:  # licensees are identified by their license number
        found["name"] = f"{party.business_name} ({party.ffl_number})"
    return found


def linked_party(firearm, side: str):
    """The dealer or individual linked on this side of a firearm, or None."""
    return getattr(firearm, f"{side}_ffl", None) or getattr(firearm, f"{side}_individual", None)


def details(firearm, side: str) -> dict:
    """The name, address, date of birth and ID to show for one side.

    An address, date of birth or ID entered on the firearm itself wins, then
    the saved copy. Their own record is used only if there is no copy yet.
    """
    party = linked_party(firearm, side)
    entered = {part: getattr(firearm, f"{side}_{part}", None) for part in PARTS[side]}
    if party is None:
        return entered
    if getattr(firearm, f"{side}_saved_on", None):
        found = {part: getattr(firearm, f"{side}_saved_{part}") for part in PARTS[side]}
    else:
        found = {part: current_details(party)[part] for part in PARTS[side]}
    for part in PARTS[side]:
        licensee_id = isinstance(party, FFL) and part in ("birth_date", "identification")
        if part != "name" and entered[part] and not licensee_id:
            found[part] = entered[part]
    return found


def _is_transaction(firearm: Firearm, side: str) -> bool:
    """A recipient chosen without a disposal date isn't a transaction yet."""
    return side == "acquired_from" or firearm.date_disposed is not None


def clear_details(firearm: Firearm, side: str) -> None:
    """Forget the saved copy, because it belongs to someone else."""
    for part in (*PARTS[side], "on", "how"):
        setattr(firearm, f"{side}_saved_{part}", None)


def set_details(firearm: Firearm, side: str, values: dict, how: str) -> None:
    """Store a copy. `how` is "entry", "startup" or "edited"."""
    for part in PARTS[side]:
        setattr(firearm, f"{side}_saved_{part}", values[part])
    setattr(firearm, f"{side}_saved_on", date.today())
    setattr(firearm, f"{side}_saved_how", how)


def save_details(db: Session, firearm: Firearm, how: str = "entry") -> None:
    """Copy the details of each linked party that has no copy yet."""
    for side in PARTS:
        # By id: after an edit the relationships still show the old party.
        ffl_id = getattr(firearm, f"{side}_ffl_id")
        individual_id = getattr(firearm, f"{side}_individual_id")
        party = (db.get(FFL, ffl_id) if ffl_id else
                 db.get(Individual, individual_id) if individual_id else None)
        if party is None or not _is_transaction(firearm, side):
            clear_details(firearm, side)
        elif getattr(firearm, f"{side}_saved_on") is None:
            set_details(firearm, side, current_details(party), how)


def transactions(db: Session, party) -> list:
    """Every transaction with a dealer or individual, as (firearm, side)."""
    link = "ffl_id" if isinstance(party, FFL) else "individual_id"
    found = []
    for side in PARTS:
        rows = db.query(Firearm).filter(getattr(Firearm, f"{side}_{link}") == party.id)
        found += [(f, side) for f in rows.order_by(Firearm.id) if _is_transaction(f, side)]
    return found


def update_transactions(db: Session, party, before: dict, correct: bool) -> list:
    """Carry an edit of a dealer or individual over to saved copies, if it should.

    A detail that was missing is filled in where the copy lacks it too. With
    `correct` (the old value was a mistake), copies holding exactly the old
    value get the new one; copies with other values, from before a move for
    example, stay as they are.

    `before` is current_details() from before the edit. Returns lines for the
    audit log.
    """
    now = current_details(party)
    corrected, filled = set(), set()
    for firearm, side in transactions(db, party):
        if getattr(firearm, f"{side}_saved_on") is None:
            continue
        for part in PARTS[side]:
            if now[part] == before[part]:
                continue
            saved = getattr(firearm, f"{side}_saved_{part}")
            if not saved and not before[part]:
                filled.add(firearm.item_number)
            elif correct and saved == before[part]:
                corrected.add(firearm.item_number)
            else:
                continue
            setattr(firearm, f"{side}_saved_{part}", now[part])
    lines = []
    if corrected:
        lines.append(f"also corrected in the transactions of: {', '.join(sorted(corrected))}")
    if filled:
        lines.append(f"missing details filled in for: {', '.join(sorted(filled))}")
    return lines


def save_missing_details(db: Session) -> int:
    """Copy current details for linked entries without a copy; return how many.

    These are entries from before 1.13.0, or added directly to the database.
    Later runs find nothing to do.
    """
    missing = [((getattr(Firearm, f"{side}_ffl_id").isnot(None)
                 | getattr(Firearm, f"{side}_individual_id").isnot(None))
                & getattr(Firearm, f"{side}_saved_on").is_(None)
                & (Firearm.date_disposed.isnot(None) if side == "disposed_to" else True))
               for side in PARTS]
    count = 0
    for firearm in db.query(Firearm).filter(or_(*missing)).all():
        updated = firearm.updated_at
        save_details(db, firearm, how="startup")
        if db.is_modified(firearm):
            count += 1
            db.flush()
            # This isn't an edit, so keep the date of the last one.
            db.query(Firearm).filter(Firearm.id == firearm.id).update(
                {"updated_at": updated}, synchronize_session=False)
    db.commit()
    return count
