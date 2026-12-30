"""
Details saved with each transaction: the A&D record prints the dealer or
person as they were recorded, whatever happens to their own record later.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

import html
import re
import uuid
from types import SimpleNamespace

import pytest

import app.main as main
import app.reports as reports
from app import database
from app.database import SessionLocal
from app.models import FFL, Attachment, AuditLog, Firearm, Individual

GUN = {"item_number": "0001", "manufacturer": "Testmaker", "model": "Model T", "serial_number": "FAKE-1",
       "firearm_type": "Rifle", "caliber_gauge": "8mm", "date_acquired": "2026-01-02"}
SOLD = {"date_disposed": "2026-03-04", "disposition_type": "Sale"}
DEALER = {"business_name": "Fake Dealer", "ffl_number": "9-99-999-99-9Z-00001",
          "address_line1": "1 Old St", "city": "Oldtown", "state": "OH", "zip_code": "00001"}
PERSON = {"first_name": "Pat", "last_name": "Example", "address_line1": "2 Old St", "city": "Oldtown",
          "state": "OH", "zip_code": "00001", "date_of_birth": "1970-01-02", "dl_number": "FAKE1", "dl_state": "OH"}
OLD_DEALER = ("Fake Dealer (9-99-999-99-9Z-00001)", "1 Old St, Oldtown, OH 00001")
OLD_PERSON = ("Pat Example", "2 Old St, Oldtown, OH 00001", "01/02/1970", "Driver's license OH FAKE1")


@pytest.fixture
def client(login):
    c = login()
    c.follow_redirects = False
    return c


@pytest.fixture
def db(app_client):
    s = SessionLocal()
    yield s
    s.rollback()
    for model in (Attachment, Firearm, FFL, Individual):
        s.query(model).delete()
    s.commit()
    s.close()


@pytest.fixture
def printed(db, monkeypatch):
    """Return a function giving what the A&D record prints for a firearm."""
    monkeypatch.setattr(reports, "WEASYPRINT_AVAILABLE", False)

    def read(fid):
        db.expire_all()
        user = SimpleNamespace(username="u", full_name="U", ffl_number="", phone="")
        page = reports.generate_ad_record([db.get(Firearm, fid)], user).decode("utf-8")
        row = [html.unescape(c) for c in re.findall(r"<td>(.*?)</td>", page, re.S)]
        return SimpleNamespace(source=(row[7], row[8]), dest=tuple(row[10:14]))
    return read


def add(client, path, data):
    r = client.post(f"/{path}/new", data=data)
    assert r.status_code == 302, r.text[:300]
    return int(r.headers["location"].rsplit("/", 1)[1])


def edit(client, path, rid, data):
    r = client.post(f"/{path}/{rid}/edit", data=data)
    assert r.status_code == 302, r.text[:300]


@pytest.fixture
def sale(client, db):
    """A firearm bought from a dealer and sold to a person: (firearm, dealer, person, form)."""
    did, pid = add(client, "ffls", DEALER), add(client, "individuals", PERSON)
    form = dict(GUN, **SOLD, acquired_from_ffl_id=str(did), disposed_to_individual_id=str(pid))
    return add(client, "firearms", form), did, pid, form


MOVED_DEALER = dict(DEALER, business_name="New Name", ffl_number="9-99-999-99-9Z-00002", address_line1="9 New St")
MOVED_PERSON = dict(PERSON, last_name="Married", address_line1="8 New St", dl_number="FAKE2")


def last_audit(db):
    db.expire_all()
    return db.query(AuditLog).order_by(AuditLog.id.desc()).first()


# ── Later changes don't rewrite the record ────────────────────────────────────

def test_record_keeps_the_details_of_the_transaction(client, db, printed, sale):
    fid, did, pid, form = sale
    assert printed(fid).source == OLD_DEALER and printed(fid).dest == OLD_PERSON
    edit(client, "ffls", did, MOVED_DEALER)
    edit(client, "individuals", pid, MOVED_PERSON)
    assert printed(fid).source == OLD_DEALER and printed(fid).dest == OLD_PERSON
    # Editing the firearm itself doesn't pick up the new details either
    edit(client, "firearms", fid, dict(form, notes="changed"))
    assert printed(fid).source == OLD_DEALER and printed(fid).dest == OLD_PERSON
    page = html.unescape(client.get(f"/firearms/{fid}").text)
    assert OLD_DEALER[1] in page and OLD_PERSON[1] in page
    summary = html.unescape(client.get(f"/firearms/{fid}/summary").text)
    assert "Fake Dealer" in summary and "New Name" not in summary and "Pat Example" in summary
    # A new transaction with them does
    new = add(client, "firearms", dict(GUN, item_number="0002", acquired_from_ffl_id=str(did)))
    assert printed(new).source[1].startswith("9 New St")


def test_changing_who_it_was_takes_a_fresh_copy(client, db, printed, sale):
    fid, did, pid, form = sale
    other = add(client, "ffls", dict(MOVED_DEALER, business_name="Other Dealer"))
    edit(client, "firearms", fid, dict(form, acquired_from_ffl_id=str(other)))
    assert printed(fid).source[0].startswith("Other Dealer") and printed(fid).dest == OLD_PERSON
    edit(client, "firearms", fid, dict(GUN, **SOLD, acquired_from_name="Someone", disposed_to_ffl_id=str(did)))
    row = printed(fid)
    assert row.source == ("Someone", "") and row.dest == (*OLD_DEALER, "", "")
    edit(client, "firearms", fid, dict(GUN, disposed_to_ffl_id=""))        # disposition undone
    saved = db.get(Firearm, fid)
    db.refresh(saved)
    assert saved.disposed_to_saved_on is None and saved.disposed_to_saved_name is None


def test_details_are_copied_when_the_sale_is_dated(client, db, printed):
    pid = add(client, "individuals", PERSON)
    fid = add(client, "firearms", GUN)
    edit(client, "firearms", fid, dict(GUN, disposed_to_individual_id=str(pid)))   # no date yet
    edit(client, "individuals", pid, MOVED_PERSON)
    edit(client, "firearms", fid, dict(GUN, **SOLD, disposed_to_individual_id=str(pid)))
    assert printed(fid).dest[1].startswith("8 New St")


# ── Corrections and gaps ──────────────────────────────────────────────────────

def test_a_correction_reaches_only_entries_with_the_mistake(client, db, printed, sale):
    fid, did, _, form = sale
    edit(client, "ffls", did, dict(DEALER, address_line1="5 Nwe St"))            # moved, with a typo
    second = add(client, "firearms", dict(GUN, item_number="0002", acquired_from_ffl_id=str(did)))
    page = client.get(f"/ffls/{did}/edit").text
    assert "2 transactions" in page and 'name="correct_entries"' in page
    edit(client, "ffls", did, dict(DEALER, address_line1="5 New St", correct_entries="1"))
    assert printed(second).source[1].startswith("5 New St")
    assert printed(fid).source == OLD_DEALER
    assert "corrected in the transactions of: 0002" in last_audit(db).detail


def test_missing_details_added_later_fill_the_gap_once(client, db, printed):
    pid = add(client, "individuals", {"first_name": "Pat", "last_name": "Example"})
    fid = add(client, "firearms", dict(GUN, **SOLD, disposed_to_individual_id=str(pid)))
    assert printed(fid).dest == ("Pat Example", "", "", "")
    edit(client, "individuals", pid, PERSON)
    assert printed(fid).dest == OLD_PERSON
    assert "missing details filled in for: 0001" in last_audit(db).detail
    edit(client, "individuals", pid, MOVED_PERSON)
    assert printed(fid).dest == OLD_PERSON


def test_refused_edit_changes_no_entries(client, db, printed, sale):
    fid, did, _, _ = sale
    r = client.post(f"/ffls/{did}/edit", data=dict(MOVED_DEALER, correct_entries="1", expiration_date="x"))
    assert r.status_code == 400 and re.search(r'name="correct_entries"[^>]*checked', r.text)
    assert printed(fid).source == OLD_DEALER


# ── Correcting one entry by hand ──────────────────────────────────────────────

def test_saved_details_can_be_corrected(client, db, printed, sale):
    fid, did, pid, form = sale
    page = client.get(f"/firearms/{fid}").text
    assert page.count(f'action="/firearms/{fid}/saved-details"') == 2
    r = client.post(f"/firearms/{fid}/saved-details", data={
        "side": "disposed_to", "name": "Pat Earlier", "address": "0 First St", "birth_date": "1970-01-03",
        "identification": "Passport 000"})
    assert r.status_code == 302 and "error" not in r.headers["location"]
    assert printed(fid).dest == ("Pat Earlier", "0 First St", "01/03/1970", "Passport 000")
    assert printed(fid).source == OLD_DEALER
    detail = last_audit(db).detail
    assert 'disposed to, recorded address: "2 Old St, Oldtown, OH 00001" -> "0 First St"' in detail
    edit(client, "firearms", fid, dict(form, notes="x"))
    assert printed(fid).dest[1] == "0 First St"


def test_current_details_can_be_taken_over(client, db, printed, sale):
    fid, did, _, _ = sale
    edit(client, "ffls", did, MOVED_DEALER)
    assert "9 New St" in client.get(f"/firearms/{fid}").text                       # the difference is shown
    client.post(f"/firearms/{fid}/saved-details", data={"side": "acquired_from", "action": "current"})
    assert printed(fid).source == ("New Name (9-99-999-99-9Z-00002)", "9 New St, Oldtown, OH 00001")


def test_an_id_noted_on_the_firearm_still_wins(client, db, printed, sale):
    fid, _, _, form = sale
    edit(client, "firearms", fid, dict(form, disposed_to_identification="Passport 111"))
    assert printed(fid).dest[3] == "Passport 111"
    client.post(f"/firearms/{fid}/saved-details", data={
        "side": "disposed_to", "name": "Pat Example", "address": "A", "birth_date": "", "identification": "Passport 222"})
    assert printed(fid).dest == ("Pat Example", "A", "", "Passport 222")


@pytest.mark.parametrize("bad,message", [
    ({"name": " "}, "Name"), ({"address": "x" * 701}, "700"), ({"birth_date": "1970-02-31"}, "valid date"),
    ({"identification": "x" * 201}, "200"), ({"side": "notes"}, None), ({"side": ""}, None)])
def test_bad_corrections_change_nothing(client, db, printed, sale, bad, message):
    fid = sale[0]
    form = {"side": "disposed_to", "name": "N", "address": "A", "birth_date": "", "identification": "", **bad}
    r = client.post(f"/firearms/{fid}/saved-details", data=form)
    if message:
        assert message in html.unescape(client.get(r.headers["location"]).text)
    else:
        assert r.status_code == 404
    assert printed(fid).dest == OLD_PERSON and printed(fid).source == OLD_DEALER


def test_only_writers_can_correct(client, db, login, printed, sale):
    name, pw = "r" + uuid.uuid4().hex[:6], "pw-" + uuid.uuid4().hex
    client.post("/settings/users/new", data={"username": name, "password": pw, "role": "read"})
    reader = login(name, pw)
    assert "saved-details" not in reader.get(f"/firearms/{sale[0]}").text
    r = reader.post(f"/firearms/{sale[0]}/saved-details", data={"side": "acquired_from", "name": "X"})
    assert r.status_code == 403 and printed(sale[0]).source == OLD_DEALER


def test_other_source_has_nothing_to_correct(client, db):
    fid = add(client, "firearms", dict(GUN, acquired_from_name="Someone"))
    assert "saved-details" not in client.get(f"/firearms/{fid}").text
    assert client.post(f"/firearms/{fid}/saved-details",
                       data={"side": "acquired_from", "name": "X"}).status_code == 404


# ── Entries from before 1.13.0 ────────────────────────────────────────────────

def test_existing_entries_get_a_copy_at_startup(client, db, printed, sale):
    fid, did, pid, _ = sale
    blank = {c.name: None for c in Firearm.__table__.columns if "_saved_" in c.name}
    db.query(Firearm).update({**blank, "disposed_to_address": "7 Stored St",
                              "updated_at": main.datetime(2026, 1, 1)})
    db.commit()
    assert printed(fid).source == OLD_DEALER                                        # before it has run
    database.init_db()
    edit(client, "ffls", did, MOVED_DEALER)
    database.init_db()                                                              # only once
    assert printed(fid).source == OLD_DEALER
    assert printed(fid).dest[1] == "7 Stored St"
    f = db.get(Firearm, fid)
    assert f.updated_at == main.datetime(2026, 1, 1) and f.acquired_from_saved_how == "startup"
    assert "copied automatically" in client.get(f"/firearms/{fid}").text


def test_share_list_never_shows_saved_details(client, db, sale):
    cols = [("cols", c.name) for c in Firearm.__table__.columns]
    for fmt in ("csv", "text"):
        text = client.get("/reports/share-list", params=[("fmt", fmt), ("include_disposed", "true"), *cols]).text
        assert "Testmaker" in text
        for secret in ("Fake Dealer", "Pat", "Old St", "1970", "FAKE1"):
            assert secret not in text
