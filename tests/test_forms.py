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
