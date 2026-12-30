"""
Form handling: bad input must come back as a message on the form, with the
user's entries kept, never as a server error or a silently altered record.

Also covers attachment names in download headers and formula injection in the
shareable CSV list. Detail pages use Postgres-only ordering, so redirects
to them are not followed here.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

import csv
import io
import uuid
from datetime import date

import pytest

import app.main as main
from app.database import SessionLocal
from app.models import FFL, Attachment, Firearm, Individual


@pytest.fixture
def client(login):
    """An admin client that returns 500 responses instead of raising."""
    from fastapi.testclient import TestClient
    signed_in = login()
    c = TestClient(main.app, base_url="http://testserver",
                   headers={"Origin": "http://testserver"},
                   raise_server_exceptions=False, follow_redirects=False)
    c.cookies = signed_in.cookies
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


def _firearm(**over):
    data = {"item_number": "0001", "manufacturer": "Testmaker", "model": "Model T",
            "serial_number": "FAKE-1", "firearm_type": "Rifle",
            "caliber_gauge": "8mm", "date_acquired": "2026-01-02"}
    data.update(over)
    return data


def _add(client, **over):
    r = client.post("/firearms/new", data=_firearm(**over))
    assert r.status_code == 302, (r.status_code, r.text[:300])
    return int(r.headers["location"].rsplit("/", 1)[1])


# ── Item numbers ─────────────────────────────────────────────────────────────

def test_duplicate_item_number_on_create_is_a_form_error(client, db):
    _add(client)
    r = client.post("/firearms/new", data=_firearm(model="Second <b>", notes="keep me"))
    assert r.status_code == 400
    assert "already in use" in r.text
    assert "Second &lt;b&gt;" in r.text and "keep me" in r.text
    assert 'action="/firearms/new"' in r.text
    assert db.query(Firearm).count() == 1


def test_duplicate_item_number_on_edit_is_a_form_error(client, db):
    _add(client)
    second = _add(client, item_number="0002")
    r = client.post(f"/firearms/{second}/edit", data=_firearm(model="Changed"))
    assert r.status_code == 400
    assert "already in use" in r.text
    assert "Changed" in r.text
    assert f'action="/firearms/{second}/edit"' in r.text
    saved = db.get(Firearm, second)
    assert (saved.item_number, saved.model) == ("0002", "Model T")


def test_edit_can_keep_its_own_item_number(client, db):
    fid = _add(client)
    r = client.post(f"/firearms/{fid}/edit", data=_firearm(model="Changed"))
    assert r.status_code == 302
    assert db.get(Firearm, fid).model == "Changed"


@pytest.mark.parametrize("edit", [False, True])
def test_item_number_taken_between_check_and_save(client, db, monkeypatch, edit):
    """Two people saving the same number at once: the constraint still decides."""
    _add(client)
    url = f"/firearms/{_add(client, item_number='0002')}/edit" if edit else "/firearms/new"
    real, calls = main._item_number_error, []

    def miss_first(*a, **k):
        calls.append(1)
        return None if len(calls) == 1 else real(*a, **k)
    monkeypatch.setattr(main, "_item_number_error", miss_first)
    r = client.post(url, data=_firearm(model="Racer"))
    assert r.status_code == 400
    assert "already in use" in r.text and "Racer" in r.text
    assert db.query(Firearm).filter(Firearm.model == "Racer").count() == 0


def test_too_long_item_number_is_a_form_error(client, db):
    r = client.post("/firearms/new", data=_firearm(item_number="9" * 21))
    assert r.status_code == 400
    assert db.query(Firearm).count() == 0


def test_suggested_item_number_follows_the_highest_in_use(client, db):
    _add(client, item_number="0150")
    _add(client, item_number="0007")
    _add(client, item_number="C-900")
    assert 'value="0151"' in client.get("/firearms/new").text


# ── Dates ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value", ["", "not-a-date", "2026-02-30"])
def test_bad_acquisition_date(client, db, value):
    fid = _add(client)
    r = client.post(f"/firearms/{fid}/edit", data=_firearm(date_acquired=value))
    assert r.status_code == 400
    assert "Date Acquired" in r.text
    assert db.get(Firearm, fid).date_acquired == date(2026, 1, 2)
    if value:
        r = client.post("/firearms/new", data=_firearm(item_number="0002", date_acquired=value))
        assert r.status_code == 400
        assert db.query(Firearm).count() == 1


def test_bad_disposal_date_does_not_undo_a_disposition(client, db):
    fid = _add(client)
    sold = _firearm(date_disposed="2026-03-04", disposition_type="Sale")
    assert client.post(f"/firearms/{fid}/edit", data=sold).status_code == 302
    r = client.post(f"/firearms/{fid}/edit", data={**sold, "date_disposed": "2026-13-01"})
    assert r.status_code == 400
    # The section stays open, or saving again would clear the disposition.
    assert '<div id="disp-panel" style="display:block;">' in r.text
    saved = db.get(Firearm, fid)
    assert saved.date_disposed == date(2026, 3, 4) and saved.is_active is False


FORMS = [
    ("ffls", FFL, {"business_name": "Fake Shop", "ffl_number": "1-23-456-07-1A-12345"},
     "expiration_date"),
    ("individuals", Individual, {"first_name": "Pat", "last_name": "Example"}, "date_of_birth"),
    ("individuals", Individual, {"first_name": "Pat", "last_name": "Example"}, "dl_expiration"),
]


@pytest.mark.parametrize("path,model,data,field", FORMS)
def test_bad_date_on_ffl_and_individual_forms(client, db, path, model, data, field):
    bad = {**data, field: "2026-02-30", "notes": "keep me"}
    r = client.post(f"/{path}/new", data=bad)
    assert r.status_code == 400
    assert "valid date" in r.text and "keep me" in r.text
    assert f'action="/{path}/new"' in r.text
    assert db.query(model).count() == 0

    r = client.post(f"/{path}/new", data={**data, field: "2027-05-06"})
    assert r.status_code == 302
    rid = int(r.headers["location"].rsplit("/", 1)[1])
    r = client.post(f"/{path}/{rid}/edit", data=bad)
    assert r.status_code == 400
    assert f'action="/{path}/{rid}/edit"' in r.text
    saved = db.get(model, rid)
    assert getattr(saved, field) == date(2027, 5, 6) and saved.notes is None


# ── Names in download headers ────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["Česká zbrojovka.pdf", 'a"b; x=.pdf', "plain.pdf"])
def test_attachment_names_are_safe_in_headers(client, db, name):
    fid = _add(client)
    stored = f"{uuid.uuid4().hex}.pdf"
    (main.UPLOAD_DIR / stored).write_bytes(b"%PDF-1.4 test")
    att = Attachment(filename=stored, original_filename=name,
                     mime_type="application/pdf", file_size=13, firearm_id=fid)
    db.add(att)
    db.commit()
    for suffix in ("", "/download"):
        r = client.get(f"/attachments/{att.id}{suffix}")
        assert r.status_code == 200, (suffix, r.text[:200])
    header = client.get(f"/attachments/{att.id}").headers["content-disposition"]
    assert header.startswith("inline; ")
    assert header.count('"') == 2


def test_summary_pdf_with_non_latin_maker(client, db, monkeypatch):
    monkeypatch.setattr(main, "generate_firearm_summary", lambda *a: b"%PDF-1.4 test")
    fid = _add(client, manufacturer="Česká")
    assert client.get(f"/firearms/{fid}/summary").status_code == 200


# ── Shareable list ───────────────────────────────────────────────────────────

def test_share_list_csv_neutralizes_formulas(client, db):
    _add(client, manufacturer='=HYPERLINK("http://x.example")', model="@SUM(1)",
         caliber_gauge="+1")
    r = client.get("/reports/share-list")
    row = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))[1]
    assert row[0].startswith("'=") and row[1].startswith("'@")
    assert "'+1" in row and "Rifle" in row


# ── FFL numbers ──────────────────────────────────────────────────────────────

def test_duplicate_ffl_number_is_a_form_error(client, db):
    first = {"business_name": "Fake Shop", "ffl_number": "1-23-456-07-1A-12345"}
    other = {"business_name": "Other Shop", "ffl_number": "1-23-456-07-1A-99999"}
    assert client.post("/ffls/new", data=first).status_code == 302
    r = client.post("/ffls/new", data={**other, "ffl_number": first["ffl_number"]})
    assert r.status_code == 400
    assert "already on file" in r.text and "Other Shop" in r.text
    r = client.post("/ffls/new", data=other)
    fid = int(r.headers["location"].rsplit("/", 1)[1])
    r = client.post(f"/ffls/{fid}/edit", data={**other, "ffl_number": first["ffl_number"]})
    assert r.status_code == 400 and "already on file" in r.text
    assert db.get(FFL, fid).ffl_number == other["ffl_number"]


# ── Add and Edit save the same fields ────────────────────────────────────────

EVERY_FIELD = {
    "importer": "Fake Imports", "acquisition_type": "Trade", "acquired_from_name": "Pat Example",
    "acquisition_price": "100.5", "is_nfa": "1", "tax_stamp_date": "2025-05-05",
    "tax_stamp_amount": "200", "trust_name": "Fake Trust", "is_curio_relic": "1",
    "cr_eligibility_note": "Over 50 years", "country_of_manufacture": "Sweden",
    "barrel_length": "29", "overall_length": "49", "finish": "Blued", "stock_grip": "Walnut",
    "action": "Bolt", "capacity": "5", "year_of_manufacture": "1920", "condition": "Good",
    "condition_notes": "Fine", "current_value": "300", "last_valued_date": "2026-02-02",
    "location": "Safe", "listing_url": "https://example.com/1", "notes": "Hello",
    "date_disposed": "2026-03-04", "disposition_type": "Sale", "disposition_price": "350",
    "disposed_to_name": "Sam Sample", "disposed_to_birth_date": "1970-01-02",
    "disposed_to_identification": "Passport 000",
}


def _values(firearm):
    skip = {"id", "item_number", "created_at", "updated_at"}
    return {c.name: getattr(firearm, c.name) for c in Firearm.__table__.columns
            if c.name not in skip}


def test_add_saves_the_disposition(client, db):
    saved = db.get(Firearm, _add(client, **EVERY_FIELD))
    assert saved.date_disposed == date(2026, 3, 4)
    assert saved.disposition_type.value == "Sale"
    assert saved.disposed_to_name == "Sam Sample" and saved.disposition_price == 350
    assert saved.is_active is False


def test_add_and_edit_store_identical_records(client, db):
    added = db.get(Firearm, _add(client, **EVERY_FIELD))
    edited_id = _add(client, item_number="0002")
    r = client.post(f"/firearms/{edited_id}/edit", data=_firearm(item_number="0002", **EVERY_FIELD))
    assert r.status_code == 302
    assert _values(added) == _values(db.get(Firearm, edited_id))
    assert added.last_valued_date == date(2026, 2, 2)


@pytest.mark.parametrize("entry", [{"disposition_type": "Sale"}, {"disposed_to_name": "Sam Sample"},
                                   {"disposition_type": "Sale", "date_disposed": "2026-02-30"}])
def test_add_disposition_without_a_valid_date_is_refused(client, db, entry):
    r = client.post("/firearms/new", data=_firearm(**entry))
    assert r.status_code == 400
    assert r.text.count('class="alert alert-error"') == 1 and "Date Disposed" in r.text
    assert '<div id="disp-panel" style="display:block;">' in r.text
    assert db.query(Firearm).count() == 0


@pytest.mark.parametrize("field", ["manufacturer", "model", "serial_number", "caliber_gauge"])
def test_required_fields(client, db, field):
    r = client.post("/firearms/new", data=_firearm(**{field: " "}))
    assert r.status_code == 400 and "is required" in r.text
    assert db.query(Firearm).count() == 0


def test_edit_keeps_addresses_the_form_does_not_show(client, db):
    """Addresses have no input; they go only when the person they describe changes."""
    fid = _add(client, **EVERY_FIELD)
    f = db.get(Firearm, fid)
    f.acquired_from_address, f.disposed_to_address = "1 Fake St", "2 Fake St"
    db.commit()
    data = _firearm(**{**EVERY_FIELD, "notes": "Changed"})
    assert client.post(f"/firearms/{fid}/edit", data=data).status_code == 302
    db.expire_all()
    assert (f.acquired_from_address, f.disposed_to_address, f.notes) == ("1 Fake St", "2 Fake St", "Changed")
    data["disposed_to_name"] = "Someone Else"
    assert client.post(f"/firearms/{fid}/edit", data=data).status_code == 302
    db.expire_all()
    assert (f.acquired_from_address, f.disposed_to_address) == ("1 Fake St", None)


def test_hidden_disposition_is_not_submitted_from_the_add_form(client, db):
    page = client.get("/firearms/new").text
    assert '<fieldset id="disp-fields" data-new="1" disabled' in page
    page = client.get(f"/firearms/{_add(client)}/edit").text
    assert '<fieldset id="disp-fields" style' in page


# ── Addresses in the A&D record ──────────────────────────────────────────────

ADDRESS = {"address_line1": "12 Fake Rd", "address_line2": "Unit 3", "city": "Sampletown",
           "state": "OH", "zip_code": "00000"}
PRINTED = "12 Fake Rd, Unit 3, Sampletown, OH 00000"


@pytest.fixture
def ad_record(db, monkeypatch):
    """Return a function that gives the A&D record's table cells for one firearm."""
    import re
    from types import SimpleNamespace
    import app.reports as reports
    monkeypatch.setattr(reports, "WEASYPRINT_AVAILABLE", False)

    def cells(fid):
        db.expire_all()
        user = SimpleNamespace(username="u", full_name="U", ffl_number="", phone="")
        html = reports.generate_ad_record([db.get(Firearm, fid)], user).decode("utf-8")
        row = re.findall(r"<td>(.*?)</td>", html, re.S)
        return {"from": row[7], "from_address": row[8], "to": row[10], "to_address": row[11],
                "birth_date": row[12], "identification": row[13]}
    return cells


def _party(client, kind):
    data = {"business_name": "Fake Shop", "ffl_number": "1-23-456-07-1A-12345",
            "first_name": "Pat", "last_name": "Example", **ADDRESS}
    r = client.post(f"/{kind}/new", data=data)
    return r.headers["location"].rsplit("/", 1)[1]


@pytest.mark.parametrize("kind,field", [("ffls", "ffl_id"), ("individuals", "individual_id")])
def test_ad_record_prints_the_address_of_a_linked_party(client, db, ad_record, kind, field):
    pid = _party(client, kind)
    fid = _add(client, date_disposed="2026-03-04", disposition_type="Sale",
               **{f"acquired_from_{field}": pid, f"disposed_to_{field}": pid})
    row = ad_record(fid)
    assert row["from_address"] == PRINTED and row["to_address"] == PRINTED
    assert client.get(f"/firearms/{fid}").text.count(f'<div class="value">{PRINTED}</div>') == 2


def test_other_source_and_recipient_addresses_can_be_entered(client, db, ad_record):
    entry = {"acquired_from_name": "Pat", "acquired_from_address": "1 Fake St",
             "date_disposed": "2026-03-04", "disposition_type": "Sale",
             "disposed_to_name": "Sam", "disposed_to_address": "2 Fake St"}
    fid = _add(client, **entry)
    row = ad_record(fid)
    assert (row["from_address"], row["to_address"]) == ("1 Fake St", "2 Fake St")
    page = client.get(f"/firearms/{fid}/edit").text
    assert 'value="1 Fake St"' in page and 'value="2 Fake St"' in page
    # An address typed along with a new name belongs to the new person.
    entry.update(disposed_to_name="Kim", disposed_to_address="3 Fake St")
    client.post(f"/firearms/{fid}/edit", data=_firearm(**entry))
    assert ad_record(fid)["to_address"] == "3 Fake St"


def test_address_does_not_follow_a_changed_source(client, db, ad_record):
    fid = _add(client, acquired_from_name="Pat", acquired_from_address="1 Fake St")
    pid = _party(client, "individuals")
    client.post(f"/firearms/{fid}/edit", data=_firearm(acquired_from_individual_id=pid))
    assert ad_record(fid)["from_address"] == PRINTED


def test_too_long_address_is_a_form_error(client, db):
    r = client.post("/firearms/new", data=_firearm(acquired_from_address="x" * 401))
    assert r.status_code == 400 and "at most 400" in r.text


# ── Date of birth and identification of a non-licensee ───────────────────────

SOLD = {"date_disposed": "2026-03-04", "disposition_type": "Sale"}


def test_ad_record_identifies_a_linked_individual(client, db, ad_record):
    r = client.post("/individuals/new", data={
        "first_name": "Pat", "last_name": "Example", "date_of_birth": "1970-01-02",
        "dl_number": "FAKE123", "dl_state": "OH"})
    pid = r.headers["location"].rsplit("/", 1)[1]
    fid = _add(client, disposed_to_individual_id=pid, **SOLD)
    row = ad_record(fid)
    assert (row["birth_date"], row["identification"]) == ("01/02/1970", "Driver's license OH FAKE123".replace("'", "&#x27;"))
    page = client.get(f"/firearms/{fid}").text
    assert "01/02/1970" in page and "OH FAKE123" in page
    # Another kind of ID noted on the firearm is printed instead.
    data = _firearm(disposed_to_individual_id=pid, disposed_to_identification="Passport 000", **SOLD)
    assert client.post(f"/firearms/{fid}/edit", data=data).status_code == 302
    assert ad_record(fid)["identification"] == "Passport 000"


def test_ad_record_identifies_an_other_recipient(client, db, ad_record):
    entry = {"disposed_to_name": "Sam", "disposed_to_birth_date": "1980-05-06",
             "disposed_to_identification": "Passport 000", **SOLD}
    fid = _add(client, **entry)
    row = ad_record(fid)
    assert (row["birth_date"], row["identification"]) == ("05/06/1980", "Passport 000")
    page = client.get(f"/firearms/{fid}/edit").text
    assert 'value="1980-05-06"' in page and 'value="Passport 000"' in page


def test_identity_details_do_not_follow_a_changed_recipient(client, db, ad_record):
    fid = _add(client, disposed_to_name="Sam", disposed_to_birth_date="1980-05-06",
               disposed_to_identification="Passport 000", **SOLD)
    pid = _party(client, "ffls")
    data = _firearm(disposed_to_ffl_id=pid, **SOLD)
    assert client.post(f"/firearms/{fid}/edit", data=data).status_code == 302
    row = ad_record(fid)
    assert (row["birth_date"], row["identification"]) == ("", "")
    saved = db.get(Firearm, fid)
    assert saved.disposed_to_birth_date is None and saved.disposed_to_identification is None


def test_missing_identity_details_are_flagged_on_the_firearm_page(client, db):
    fid = _add(client, disposed_to_name="Sam", **SOLD)
    assert client.get(f"/firearms/{fid}").text.count("Not recorded") == 2
    dealer = _add(client, item_number="0002", disposed_to_ffl_id=_party(client, "ffls"), **SOLD)
    assert "Not recorded" not in client.get(f"/firearms/{dealer}").text


@pytest.mark.parametrize("entry,message", [
    ({"disposed_to_birth_date": "1980-02-31", **SOLD}, "valid date"),
    ({"disposed_to_identification": "x" * 201, **SOLD}, "at most 200"),
    ({"disposed_to_identification": "Passport 000"}, "Date Disposed is required")])
def test_bad_identity_details_are_form_errors(client, db, entry, message):
    r = client.post("/firearms/new", data=_firearm(**entry))
    assert r.status_code == 400 and message in r.text
    assert db.query(Firearm).count() == 0


def test_identity_columns_are_added_to_an_existing_database(tmp_path):
    from sqlalchemy import create_engine, inspect, text
    from app.database import add_missing_columns
    engine = create_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE firearms (id INTEGER PRIMARY KEY)"))
    add_missing_columns(engine)
    names = {c["name"] for c in inspect(engine).get_columns("firearms")}
    engine.dispose()
    assert {"disposed_to_birth_date", "disposed_to_identification"} <= names


def test_share_list_never_shows_identity_details(client, db):
    _add(client, **EVERY_FIELD)
    cols = [("cols", k) for k in (*main.SHARE_OPTIONAL, "disposed_to_birth_date",
                                  "disposed_to_identification")]
    for fmt in ("csv", "text"):
        r = client.get("/reports/share-list", params=[("fmt", fmt), ("include_disposed", "true"), *cols])
        assert "Testmaker" in r.text
        assert "1970" not in r.text and "Passport" not in r.text and "Sam Sample" not in r.text
