"""
Audit log: every change to a record or its files is recorded, and edits say
what each changed value was before.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

import uuid

import pytest

import app.main as main
from app.database import SessionLocal
from app.models import FFL, Attachment, AuditLog, FFLDirectory, Firearm, Individual, User

JPEG = b"\xff\xd8\xff\xe0 fake"
FIREARM = {"item_number": "0001", "manufacturer": "Testmaker", "model": "Model T",
           "serial_number": "FAKE-1", "firearm_type": "Rifle", "caliber_gauge": "8mm",
           "date_acquired": "2026-01-02", "acquisition_type": "Purchase"}
DEALER = {"business_name": "Fake Dealer", "ffl_number": "9-99-999-99-9Z-00001"}
PERSON = {"first_name": "Pat", "last_name": "Example"}


@pytest.fixture
def client(login, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "UPLOAD_DIR", tmp_path)
    c = login()
    c.follow_redirects = False
    return c


@pytest.fixture
def db(app_client):
    s = SessionLocal()
    yield s
    s.rollback()
    for model in (Attachment, Firearm, FFL, Individual, FFLDirectory):
        s.query(model).delete()
    s.commit()
    s.close()


def add(client, path, data):
    r = client.post(f"/{path}/new", data=data)
    assert r.status_code == 302, r.text[:300]
    return int(r.headers["location"].rsplit("/", 1)[1])


@pytest.fixture
def new_entries(db):
    """Return a function giving the audit entries written since the last call."""
    seen = [0]

    def entries():
        db.expire_all()
        rows = db.query(AuditLog).filter(AuditLog.id > seen[0]).order_by(AuditLog.id).all()
        seen[0] = rows[-1].id if rows else seen[0]
        return rows
    entries()
    return entries


def upload(client, path, rid, *names, data=JPEG, mime="image/jpeg"):
    return client.post(f"/{path}/{rid}/upload", files=[("files", (n, data, mime)) for n in names])


# ── Old and new values on edits ───────────────────────────────────────────────

def test_firearm_edit_records_old_and_new_values(client, db, new_entries):
    dealer = add(client, "ffls", DEALER)
    person = add(client, "individuals", PERSON)
    base = dict(FIREARM, acquisition_price="100", acquired_from_ffl_id=str(dealer), notes="old note")
    fid = add(client, "firearms", base)
    new_entries()
    client.post(f"/firearms/{fid}/edit", data=dict(
        FIREARM, serial_number="FAKE-2", firearm_type="Pistol", date_acquired="2026-01-03",
        acquisition_price="1234567.5", acquired_from_individual_id=str(person), is_nfa="1",
        notes="line one\r\nline two"))
    [e] = new_entries()
    assert (e.action, e.entity_type, e.entity_id) == ("update", "firearm", str(fid))
    lines = e.detail.split("\n")
    assert lines[0] == "Edited Testmaker Model T S/N:FAKE-2"
    assert sorted(lines[1:]) == sorted([
        'serial number: "FAKE-1" -> "FAKE-2"',
        'firearm type: "Rifle" -> "Pistol"',
        "date acquired: 2026-01-02 -> 2026-01-03",
        "acquisition price: 100.00 -> 1234567.50",
        f'acquired from FFL: "Fake Dealer (record {dealer})" -> (empty)',
        f'acquired from individual: (empty) -> "Pat Example (record {person})"',
        'acquired from, recorded name: "Fake Dealer (9-99-999-99-9Z-00001)" -> "Pat Example"',
        "NFA: no -> yes",
        'notes: "old note" -> "line one / line two"',
    ])


def test_saving_without_changes_says_so(client, db, new_entries):
    for path, data in (("firearms", FIREARM), ("ffls", DEALER), ("individuals", PERSON)):
        rid = add(client, path, data)
        new_entries()
        client.post(f"/{path}/{rid}/edit", data=data)
        [e] = new_entries()
        assert e.detail.endswith("(no changes)") and "->" not in e.detail, e.detail


def test_dealers_with_the_same_name_are_told_apart(client, db, new_entries):
    one, two = add(client, "ffls", DEALER), add(client, "ffls", dict(DEALER, ffl_number="9-99-999-99-9Z-00003"))
    fid = add(client, "firearms", dict(FIREARM, acquired_from_ffl_id=str(one)))
    new_entries()
    client.post(f"/firearms/{fid}/edit", data=dict(FIREARM, acquired_from_ffl_id=str(two)))
    [e] = new_entries()
    assert f"(record {one})" in e.detail and f"(record {two})" in e.detail


def test_change_late_in_a_long_note_is_visible(client, db, new_entries):
    fid = add(client, "firearms", dict(FIREARM, notes="n" * 3000 + "before"))
    new_entries()
    client.post(f"/firearms/{fid}/edit", data=dict(FIREARM, notes="n" * 3000 + "after"))
    [e] = new_entries()
    assert 'nbefore" -> ' in e.detail and e.detail.endswith('nafter"')


def test_zero_is_not_the_same_as_empty(client, db, new_entries):
    fid = add(client, "firearms", dict(FIREARM, current_value="0"))
    new_entries()
    client.post(f"/firearms/{fid}/edit", data=FIREARM)
    [e] = new_entries()
    assert e.detail.endswith("current value: 0.00 -> (empty)")


def test_cleared_details_of_a_former_recipient_are_recorded(client, db, new_entries):
    sold = dict(FIREARM, date_disposed="2026-02-01", disposed_to_name="A", disposed_to_address="1 Old St")
    fid = add(client, "firearms", sold)
    new_entries()
    client.post(f"/firearms/{fid}/edit", data=dict(FIREARM, date_disposed="2026-02-01", disposed_to_name="B"))
    [e] = new_entries()
    assert 'disposed to address: "1 Old St" -> (empty)' in e.detail


def test_dealer_and_individual_edits(client, db, new_entries):
    did, pid = add(client, "ffls", DEALER), add(client, "individuals", dict(PERSON, city="Oldtown"))
    new_entries()
    client.post(f"/ffls/{did}/edit", data=dict(DEALER, ffl_number="9-99-999-99-9Z-00002", phone="555"))
    client.post(f"/individuals/{pid}/edit", data=dict(PERSON, city="Newtown", dl_expiration="2030-01-01"))
    dealer, person = new_entries()
    assert dealer.detail.split("\n") == [
        "Renewed/updated license for Fake Dealer",
        'FFL number: "9-99-999-99-9Z-00001" -> "9-99-999-99-9Z-00002"', 'phone: (empty) -> "555"']
    assert person.detail.split("\n") == [
        "Edited Pat Example", 'city: "Oldtown" -> "Newtown"', "DL expiration: (empty) -> 2030-01-01"]


def test_refused_edit_records_nothing(client, db, new_entries):
    fid = add(client, "firearms", FIREARM)
    new_entries()
    assert client.post(f"/firearms/{fid}/edit", data=dict(FIREARM, date_acquired="x")).status_code == 400
    assert new_entries() == []


def test_long_edits_are_not_cut_short(client, db, new_entries):
    long = {k: k[0] * 190 for k in ("importer", "trust_name", "location", "acquired_from_name")}
    fid = add(client, "firearms", dict(FIREARM, **long, notes="n" * 9000))
    new_entries()
    client.post(f"/firearms/{fid}/edit", data=FIREARM)
    [e] = new_entries()
    for value in long.values():
        assert f'"{value}" -> (empty)' in e.detail
    assert "(9000 characters)" in e.detail and len(e.detail) < 7000


# ── Files ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path,data,entity,owner", [
    ("firearms", FIREARM, "firearm", "Testmaker Model T S/N:FAKE-1"),
    ("ffls", DEALER, "ffl", "Fake Dealer"),
    ("individuals", PERSON, "individual", "Pat Example"),
])
def test_file_changes_are_recorded(client, db, new_entries, path, data, entity, owner):
    rid = add(client, path, data)
    new_entries()
    upload(client, path, rid, "a.jpg", "b.jpg")
    [e] = new_entries()
    assert (e.action, e.entity_type, e.entity_id) == ("upload", entity, str(rid))
    assert e.detail == f"Added 2 files to {owner}: a.jpg, b.jpg"

    first = db.query(Attachment).order_by(Attachment.id).first().id
    client.post(f"/attachments/{first}/description", data={"description": "left side"})
    client.post(f"/attachments/{first}/description", data={"description": "left side"})  # no change
    client.post(f"/attachments/{first}/description", data={"description": "right side"})
    one, two = new_entries()
    assert one.detail == f'Changed the description of a.jpg on {owner}\ndescription: (empty) -> "left side"'
    assert 'description: "left side" -> "right side"' in two.detail
    assert (two.action, two.entity_type, two.entity_id) == ("update", entity, str(rid))

    client.post(f"/attachments/{first}/delete")
    [e] = new_entries()
    assert (e.action, e.entity_type, e.entity_id) == ("delete_file", entity, str(rid))
    assert e.detail == f'Deleted a.jpg from {owner} (description: "right side")'


def test_main_photo_change_is_recorded(client, db, new_entries):
    fid = add(client, "firearms", FIREARM)
    upload(client, "firearms", fid, "a.jpg")            # the only photo: becomes the main one
    upload(client, "firearms", fid, "b.jpg")
    second = db.query(Attachment).filter_by(original_filename="b.jpg").one().id
    new_entries()
    client.post(f"/attachments/{second}/set-primary")
    client.post(f"/attachments/{second}/set-primary")   # no change
    [e] = new_entries()
    assert e.detail == "Made b.jpg the main photo of Testmaker Model T S/N:FAKE-1 (was a.jpg)"


@pytest.mark.parametrize("path,data", [("firearms", FIREARM), ("ffls", DEALER), ("individuals", PERSON)])
def test_refused_files_are_not_recorded_or_stored(client, db, new_entries, path, data):
    rid = add(client, path, data)
    new_entries()
    upload(client, path, rid, "x.jpg", data=b"MZ not a photo")
    upload(client, path, rid, "x.html", data=b"<html>", mime="text/html")
    assert new_entries() == [] and db.query(Attachment).count() == 0
    assert list(main.UPLOAD_DIR.iterdir()) == []


# ── Settings ──────────────────────────────────────────────────────────────────

def test_profile_edit_records_values_but_never_passwords(client, db, new_entries):
    form = {"full_name": "Sam Sample", "city": "Newtown", "ffl_number": "9-99-999-03-9Z-00009"}
    old_pw, new_pw = main.os.environ["ADMIN_PASSWORD"], "brand-new-password-1"
    client.post("/settings/profile", data=dict(form, current_password=old_pw, new_password=new_pw,
                                               confirm_password=new_pw))
    [e] = new_entries()
    client.post("/settings/profile", data={"current_password": new_pw, "new_password": old_pw,
                                           "confirm_password": old_pw})   # put it back
    assert '-> "Sam Sample"' in e.detail and 'city: (empty) -> "Newtown"' in e.detail
    assert 'license number: (empty) -> "9-99-999-03-9Z-00009"' in e.detail
    assert "password changed" in e.detail
    assert new_pw not in e.detail and "$2" not in e.detail and "token" not in e.detail


def test_role_change_records_the_old_role(client, db, new_entries):
    name = "r" + uuid.uuid4().hex[:6]
    client.post("/settings/users/new", data={"username": name, "password": "pw-" + uuid.uuid4().hex, "role": "read"})
    uid = db.query(User).filter_by(username=name).one().id
    new_entries()
    client.post(f"/settings/users/{uid}/role", data={"role": "write"})
    [e] = new_entries()
    assert e.detail == f"Changed role of '{name}' from read to write"


def test_directory_import_is_recorded(client, db, new_entries):
    head = ("LIC_REGN,LIC_DIST,LIC_CNTY,LIC_TYPE,LIC_XPRDTE,LIC_SEQN,LICENSE_NAME,BUSINESS_NAME,PREMISE_STREET,"
            "PREMISE_CITY,PREMISE_STATE,PREMISE_ZIP_CODE,MAIL_STREET,MAIL_CITY,MAIL_STATE,MAIL_ZIP_CODE,VOICE_PHONE\n")
    row = "9,99,999,01,9Z,00001,FAKE LLC,FAKE GUNS,1 St,Town,OH,00000,1 St,Town,OH,00000,5555555555\n"
    client.post("/settings/ffl-directory/import", files={"ffl_file": ("fake.csv", (head + row).encode(), "text/csv")})
    [e] = new_entries()
    assert (e.action, e.entity_type) == ("import", "ffl_directory") and "1 added" in e.detail


# ── Who sees it, and how ──────────────────────────────────────────────────────

def test_page_escapes_values_and_is_admin_only(client, db, login):
    fid = add(client, "firearms", FIREARM)
    client.post(f"/firearms/{fid}/edit", data=dict(FIREARM, notes="<script>alert(1)</script>"))
    page = client.get("/settings/audit").text
    assert "&lt;script&gt;alert(1)" in page and "<script>alert(1)" not in page
    name, pw = "w" + uuid.uuid4().hex[:6], "pw-" + uuid.uuid4().hex
    client.post("/settings/users/new", data={"username": name, "password": pw, "role": "write"})
    assert login(name, pw).get("/settings/audit").status_code == 403


def test_values_typed_at_login_stay_limited(client, new_entries):
    client.post("/login", data={"username": "x" * 5000, "password": "y"})
    assert all(len(e.detail or "") <= 1000 for e in new_entries())
