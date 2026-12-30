"""
Regression tests for the v1.7.4 security fixes.

    - Full-backup restore cannot write outside the upload directory (zip slip)
    - Report HTML escapes record text, and the PDF renderer refuses
      file:// and http(s):// resources
    - Templates cannot be made to run script through record text
      (delete-confirmation prompts, listing URL links)
    - X-Forwarded-For is ignored unless the peer is a trusted proxy
    - Deleting records requires the admin role
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

import io
import zipfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import app.main as main
import app.reports as reports

XSS = "');alert(document.domain);('<script>x</script>"


# ── Zip slip ──────────────────────────────────────────────────────────────────

def _zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    buf.seek(0)
    return zipfile.ZipFile(buf)


def test_backup_extraction_skips_traversal_and_absolute_paths(tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    zf = _zip({
        "uploads/photo_1.jpg": b"ok",
        "uploads/sub/photo_2.jpg": b"ok",
        "uploads/../escape.txt": b"bad",
        "uploads/../../app/main.py": b"bad",
        "uploads//etc/evil": b"bad",
        "uploads/sub/../../escape2.txt": b"bad",
        "crvault_db.sql": b"-- sql",
    })
    extracted, skipped = main._extract_backup_uploads(zf, uploads)
    assert (extracted, skipped) == (2, 4)
    assert (uploads / "photo_1.jpg").read_bytes() == b"ok"
    assert (uploads / "sub" / "photo_2.jpg").exists()
    assert not (tmp_path / "escape.txt").exists()
    assert not (tmp_path / "escape2.txt").exists()
    written = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())
    assert written == ["uploads/photo_1.jpg", "uploads/sub/photo_2.jpg"]


@pytest.mark.parametrize("name", ["../x", "a/../../x", "/etc/passwd", "", "."])
def test_contained_path_rejects_escapes(tmp_path, name):
    assert main._contained_path(tmp_path, name) is None


def test_contained_path_rejects_sibling_prefix(tmp_path):
    base = tmp_path / "uploads"
    base.mkdir()
    (tmp_path / "uploads2").mkdir()
    assert main._contained_path(base, "../uploads2/x") is None


def test_contained_path_allows_normal_files(tmp_path):
    assert main._contained_path(tmp_path, "firearm_1_abc.jpg") == (tmp_path / "firearm_1_abc.jpg").resolve()


# ── Reports ───────────────────────────────────────────────────────────────────

def _firearm(**over):
    f = SimpleNamespace(
        item_number="7", manufacturer=XSS, importer=None, model="<b>M</b>",
        serial_number='"&<>', firearm_type=SimpleNamespace(value="Rifle"),
        caliber_gauge="8mm", date_acquired=date(2026, 1, 2), date_disposed=None,
        acquired_from_ffl=None, acquired_from_individual=None,
        acquired_from_name='<link rel="attachment" href="file:///proc/self/environ">',
        acquired_from_address=None, disposed_to_ffl=None, disposed_to_individual=None,
        disposed_to_name=None, disposed_to_address=None,
        disposed_to_birth_date=None, disposed_to_identification="<x>",
        notes="<img src=http://169.254.169.254/>", attachments=[],
        acquisition_price=100.0, current_value=200.0, condition="<i>Good</i>",
        is_active=True, is_nfa=False, is_curio_relic=True, cr_eligibility_note="<u>50y</u>",
        condition_notes="<script>c</script>", disposition_type=None, disposition_price=None,
        nfa_transfer_type=None, tax_stamp_date=None, tax_stamp_amount=None, trust_name=None,
        acquisition_type=SimpleNamespace(value="Purchase"), country_of_manufacture="<x>",
        year_of_manufacture=None, barrel_length=None, overall_length=None, action=None,
        finish=None, stock_grip=None, capacity=None, location=None, last_valued_date=None,
    )
    f.__dict__.update(over)
    return f


USER = SimpleNamespace(full_name="<b>Owner</b>", username="admin", ffl_number="<x>",
                       address_line1="1 <Main>", address_line2=None, city="Town",
                       state="ST", zip_code="00000", phone=None)

INJECTED = ("<script", "<link", "<img src=http", "<b>", "<i>", "<u>", "<x>", "');alert")


@pytest.mark.parametrize("render", [
    lambda: reports.generate_ad_record([_firearm()], USER),
    lambda: reports.generate_insurance_report([_firearm()], USER),
    lambda: reports.generate_firearm_summary(_firearm(), USER),
])
def test_report_html_escapes_record_text(monkeypatch, render):
    monkeypatch.setattr(reports, "WEASYPRINT_AVAILABLE", False)  # return the HTML
    html = render().decode("utf-8")
    for bad in INJECTED:
        assert bad not in html, bad
    assert "&lt;script&gt;" in html or "&lt;link" in html


@pytest.mark.parametrize("url", [
    "file:///proc/self/environ", "http://169.254.169.254/", "https://example.com/x.png",
    "ftp://host/x", "/etc/passwd", "FILE:///etc/passwd", " data-not-a-scheme", "",
])
def test_pdf_fetcher_blocks_non_data_urls(url):
    assert not reports._report_url_allowed(url)


def test_pdf_fetcher_allows_embedded_images():
    assert reports._report_url_allowed("data:image/png;base64,iVBORw0KGgo=")
    assert reports.REPORT_ALLOWED_PROTOCOLS == ("data",)


# ── Templates ─────────────────────────────────────────────────────────────────

class Anything(SimpleNamespace):
    """Template stand-in: unknown attributes read as None."""
    def __getattr__(self, name):
        return None


def _render_detail(role, listing_url):
    firearm = Anything(
        id=5, manufacturer=XSS, model="M", serial_number="S", listing_url=listing_url,
        attachments=[], is_active=True, firearm_type=Anything(value="Rifle"),
    )
    request = Anything(url=Anything(path="/firearms/5"))
    tmpl = main.templates.env.get_template("firearm_detail.html")
    return tmpl.render(request=request, user=Anything(role=role, username="u"), firearm=firearm,
                       source={}, dest={})


def test_delete_confirm_text_cannot_break_out_of_script():
    html = _render_detail("admin", None)
    assert 'onsubmit="return confirm(this.dataset.confirm)"' in html
    assert "');alert(" not in html          # quote is escaped inside data-confirm
    assert "&#39;);alert(" in html


@pytest.mark.parametrize("role", ["write", "read"])
def test_delete_button_hidden_from_non_admins(role):
    assert "/firearms/5/delete" not in _render_detail(role, None)


def test_javascript_listing_url_is_not_a_link():
    html = _render_detail("admin", "javascript:alert(1)")
    assert 'href="javascript:' not in html
    assert 'href="https://example.com/a"' in _render_detail("admin", "https://example.com/a")


@pytest.mark.parametrize("raw,expected", [
    ("https://www.gunbroker.com/item/1", "https://www.gunbroker.com/item/1"),
    ("HTTP://example.com", "HTTP://example.com"),
    ("www.example.com/x", "https://www.example.com/x"),
    ("javascript:alert(1)", None),
    ("JaVaScRiPt:alert(1)", None),
    ("data:text/html,<script>", None),
    ("  ", None),
])
def test_clean_url(raw, expected):
    assert main._clean_url(raw) == expected


# ── Client IP / rate limiting ─────────────────────────────────────────────────

def _req(peer, xff=None):
    headers = {"x-forwarded-for": xff} if xff else {}
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers=headers)


def test_forwarded_header_ignored_without_trusted_proxy(monkeypatch):
    monkeypatch.setattr(main, "TRUSTED_PROXIES", set())
    assert main._client_ip(_req("10.0.0.5", "1.2.3.4")) == "10.0.0.5"


def test_forwarded_header_used_from_trusted_proxy(monkeypatch):
    monkeypatch.setattr(main, "TRUSTED_PROXIES", {"10.0.0.1"})
    # Client-supplied junk on the left is ignored; the proxy appended the real IP.
    assert main._client_ip(_req("10.0.0.1", "6.6.6.6, 192.168.1.20")) == "192.168.1.20"
    assert main._client_ip(_req("10.0.0.9", "6.6.6.6")) == "10.0.0.9"


def test_rotating_forwarded_header_cannot_dodge_lockout(monkeypatch):
    monkeypatch.setattr(main, "TRUSTED_PROXIES", set())
    main._login_attempts.clear()
    for i in range(main.MAX_LOGIN_ATTEMPTS):
        main._record_failed_login(main._client_ip(_req("10.0.0.7", f"9.9.9.{i}")))
    locked, _ = main._is_rate_limited(main._client_ip(_req("10.0.0.7", "9.9.9.200")))
    assert locked
    main._login_attempts.clear()


# ── Roles ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("role", ["read", "write"])
def test_delete_requires_admin(role):
    with pytest.raises(HTTPException) as exc:
        main.require_admin(SimpleNamespace(role=role))
    assert exc.value.status_code == 403


def test_admin_may_delete():
    main.require_admin(SimpleNamespace(role="admin"))
