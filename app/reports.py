"""
reports.py — PDF Report Generation

Generates two types of reports using WeasyPrint:

    ATF A&D Record:
        Landscape letter format matching the ATF bound book layout.
        Includes all fields required by 27 CFR 478.125 for licensed
        collectors. Disposed items highlighted in yellow.

    Insurance Valuation Report:
        Landscape letter format listing all active firearms with
        acquisition prices, current estimated values, and primary
        photos embedded as base64 images.

If WeasyPrint is not available (e.g. missing system dependencies),
both functions fall back to returning the raw HTML as bytes.

Owner information (name, address, phone, FFL number) is pulled from
the User record and printed in each report header.

Security:
    Every value taken from the database is HTML-escaped with _e() before it
    is placed in report markup, so record text can never inject tags. PDFs
    are rendered with _DataOnlyFetcher, which only allows the data: URIs
    used for embedded photos; WeasyPrint's default fetcher would otherwise
    follow file:// and http(s):// references (local file disclosure / SSRF).
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

from datetime import date
from typing import List, Optional
from sqlalchemy.orm import Session
from app.models import Firearm, User
import io
import os
import base64
import html as _html
from pathlib import Path

try:
    from weasyprint import HTML, CSS
    from weasyprint.urls import URLFetcher
    WEASYPRINT_AVAILABLE = True
except Exception as _exc:  # missing system libraries, or an incompatible version
    WEASYPRINT_AVAILABLE = False
    # Say so loudly: otherwise every report silently downloads as HTML.
    print(f"[crvault] WARNING: WeasyPrint unavailable, reports will be HTML: {_exc!r}",
          flush=True)

# Report HTML only ever embeds photos as data: URIs; nothing else is fetched.
REPORT_ALLOWED_PROTOCOLS = ("data",)


def _e(value) -> str:
    """HTML-escape a value for interpolation into report markup.

    Returns an empty string for None. Use this for every value that comes
    from the database (or any user input) before placing it in an f-string
    of HTML.
    """
    if value is None:
        return ""
    return _html.escape(str(value), quote=True)


def _report_url_allowed(url: str) -> bool:
    """Return True only for URLs whose scheme is in REPORT_ALLOWED_PROTOCOLS."""
    scheme, sep, _ = (url or "").partition(":")
    return bool(sep) and scheme.strip().lower() in REPORT_ALLOWED_PROTOCOLS


if WEASYPRINT_AVAILABLE:
    class _DataOnlyFetcher(URLFetcher):
        """WeasyPrint URL fetcher that only allows embedded data: URIs.

        Report HTML never needs anything else: photos are embedded as base64
        data: URIs. Refusing every other scheme means that even if markup were
        ever injected, WeasyPrint could not read local files (file://) or make
        network requests (http/https) while rendering. WeasyPrint logs the
        refusal and skips the resource rather than failing the whole report.

        Two layers: WeasyPrint's own allowed_protocols setting, plus our own
        check in fetch() in case that option's behavior changes.
        """

        def __init__(self):
            super().__init__(allowed_protocols=REPORT_ALLOWED_PROTOCOLS,
                             allow_redirects=False, timeout=5)

        def fetch(self, url, headers=None):
            if not _report_url_allowed(url):
                raise ValueError(f"Blocked non-embedded resource in report: {url[:80]}")
            return super().fetch(url, headers)


def _render_pdf(html_content: str, css: str) -> bytes:
    """Render report HTML to PDF bytes with the data:-only URL fetcher."""
    fetcher = _DataOnlyFetcher()
    return HTML(string=html_content, url_fetcher=fetcher).write_pdf(
        stylesheets=[CSS(string=css, url_fetcher=fetcher)]
    )


# ── ATF A&D Record ────────────────────────────────────────────────────────────

AD_RECORD_CSS = """
@page {
    size: letter landscape;
    margin: 0.5in;
    @top-center { content: "ACQUISITION AND DISPOSITION RECORD"; font-size: 10pt; }
    @bottom-right { content: "Page " counter(page) " of " counter(pages); font-size: 8pt; }
}
body { font-family: Arial, sans-serif; font-size: 8pt; color: #000; }
h1 { font-size: 11pt; text-align: center; margin-bottom: 4px; }
.subtitle { text-align: center; font-size: 8pt; margin-bottom: 12px; color: #333; }
table { width: 100%; border-collapse: collapse; margin-top: 8px; }
th { background: #1a1a2e; color: #fff; padding: 4px 3px; text-align: left;
     font-size: 7pt; border: 1px solid #000; }
td { padding: 3px; border: 1px solid #666; font-size: 7pt; vertical-align: top; }
tr:nth-child(even) { background: #f5f5f5; }
.disposed td { background: #fff3cd; }
.header-block { display: flex; justify-content: space-between; margin-bottom: 8px; font-size: 8pt; }
.header-item { }
.header-label { font-weight: bold; }
"""

INSURANCE_CSS = """
@page {
    size: letter landscape;
    margin: 0.5in;
    @bottom-right { content: "Page " counter(page) " of " counter(pages); font-size: 8pt; }
}
body { font-family: Georgia, serif; font-size: 9pt; color: #111; }
h1 { font-size: 16pt; margin-bottom: 2px; }
h2 { font-size: 12pt; border-bottom: 2px solid #333; padding-bottom: 4px; margin-top: 16px; }
.meta { color: #555; font-size: 8pt; margin-bottom: 16px; }
table { width: 100%; border-collapse: collapse; margin-top: 10px; }
th { background: #2d2d2d; color: #fff; padding: 5px 6px; text-align: left; font-size: 8pt; }
td { padding: 4px 6px; border-bottom: 1px solid #ddd; font-size: 8pt; vertical-align: middle; }
tr:nth-child(even) td { background: #f9f9f9; }
.total-row td { font-weight: bold; border-top: 2px solid #333; background: #eee; }
.disclaimer { margin-top: 24px; font-size: 7pt; color: #777; font-style: italic; }
.summary-box { border: 1px solid #ccc; padding: 10px; margin-top: 12px; background: #f5f5f5; }
"""


def _source_name(firearm: Firearm) -> str:
    """Return the display name of the acquisition source for a firearm.

    Checks linked FFL and Individual records before falling back to free-text.
    """
    if firearm.acquired_from_ffl:
        return f"{firearm.acquired_from_ffl.business_name} ({firearm.acquired_from_ffl.ffl_number})"
    if firearm.acquired_from_individual:
        ind = firearm.acquired_from_individual
        return f"{ind.first_name} {ind.last_name}"
    return firearm.acquired_from_name or ""


def _dest_name(firearm: Firearm) -> str:
    """Return the display name of the disposition destination for a firearm.

    Checks linked FFL and Individual records before falling back to free-text.
    """
    if firearm.disposed_to_ffl:
        return f"{firearm.disposed_to_ffl.business_name} ({firearm.disposed_to_ffl.ffl_number})"
    if firearm.disposed_to_individual:
        ind = firearm.disposed_to_individual
        return f"{ind.first_name} {ind.last_name}"
    return firearm.disposed_to_name or ""


def _party_address(stored, party) -> str:
    """Return the address to show for one side of a transfer.

    An address stored on the firearm itself wins. Otherwise it is the address
    on file for the linked dealer or individual.
    """
    if stored or party is None:
        return stored or ""
    state_zip = " ".join(filter(None, [party.state, party.zip_code]))
    return ", ".join(filter(None, [party.address_line1, party.address_line2,
                                   party.city, state_zip]))


def source_address(firearm: Firearm) -> str:
    """Return the address of whoever a firearm was acquired from."""
    return _party_address(firearm.acquired_from_address,
                          firearm.acquired_from_ffl or firearm.acquired_from_individual)


def dest_address(firearm: Firearm) -> str:
    """Return the address of whoever a firearm was disposed to."""
    return _party_address(firearm.disposed_to_address,
                          firearm.disposed_to_ffl or firearm.disposed_to_individual)


def dest_birth_date(firearm: Firearm):
    """Return the date of birth of a recipient without a license, if known.

    The rule asks for it only for non-licensees, so dealers give None.
    """
    if firearm.disposed_to_ffl:
        return None
    ind = firearm.disposed_to_individual
    return firearm.disposed_to_birth_date or (ind.date_of_birth if ind else None)


def dest_identification(firearm: Firearm) -> str:
    """Return how a recipient without a license was identified.

    An ID noted on the firearm wins. Otherwise it is the driver's license on
    the linked individual's record. Dealers give an empty string.
    """
    if firearm.disposed_to_ffl:
        return ""
    if firearm.disposed_to_identification:
        return firearm.disposed_to_identification
    ind = firearm.disposed_to_individual
    if ind and ind.dl_number:
        return " ".join(filter(None, ["Driver's license", ind.dl_state, ind.dl_number]))
    return ""


def generate_ad_record(
    firearms: List[Firearm],
    user: User,
    title: str = "Collector's Acquisition and Disposition Record"
) -> bytes:
    """Generate an ATF-compliant Acquisition & Disposition bound book PDF.

    Produces a landscape letter PDF with all fields required by 27 CFR 478.125.
    Disposed items are highlighted yellow. Owner address and FFL number appear
    in the header. Falls back to HTML bytes if WeasyPrint is unavailable.

    Args:
        firearms: Firearm list with relationships eager-loaded.
        user:     Authenticated User whose profile info goes in the header.
        title:    Optional report title override.

    Returns:
        PDF bytes (or HTML bytes as fallback).
    """

    rows_html = ""
    for i, f in enumerate(firearms, 1):
        disposed_class = ' class="disposed"' if f.date_disposed else ""
        born = dest_birth_date(f)
        rows_html += f"""
        <tr{disposed_class}>
            <td>{_e(f.item_number)}</td>
            <td>{_e(f.manufacturer)}<br><small>{_e(f.importer)}</small></td>
            <td>{_e(f.model)}</td>
            <td>{_e(f.serial_number)}</td>
            <td>{_e(f.firearm_type.value if hasattr(f.firearm_type, 'value') else f.firearm_type)}</td>
            <td>{_e(f.caliber_gauge)}</td>
            <td>{f.date_acquired.strftime('%m/%d/%Y') if f.date_acquired else ''}</td>
            <td>{_e(_source_name(f))}</td>
            <td>{_e(source_address(f))}</td>
            <td>{f.date_disposed.strftime('%m/%d/%Y') if f.date_disposed else ''}</td>
            <td>{_e(_dest_name(f))}</td>
            <td>{_e(dest_address(f))}</td>
            <td>{born.strftime('%m/%d/%Y') if born else ''}</td>
            <td>{_e(dest_identification(f))}</td>
            <td>{_e(f.notes)}</td>
        </tr>"""

    now = date.today().strftime("%B %d, %Y")

    # Build owner address for A&D header
    ad_addr_parts = []
    if getattr(user, 'address_line1', None): ad_addr_parts.append(user.address_line1)
    if getattr(user, 'address_line2', None): ad_addr_parts.append(user.address_line2)
    ad_city = " ".join(filter(None, [getattr(user, 'city', None), getattr(user, 'state', None), getattr(user, 'zip_code', None)]))
    if ad_city: ad_addr_parts.append(ad_city)
    ad_addr_str = ", ".join(ad_addr_parts) if ad_addr_parts else "Address not set"

    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head><meta charset="UTF-8"></head>
    <body>
        <h1>{_e(title)}</h1>
        <div class="subtitle">Generated {now} &bull; For Official Record-Keeping Purposes Only</div>
        <div class="header-block">
            <div class="header-item">
                <span class="header-label">Collector Name:</span> {_e(user.full_name or user.username)}
            </div>
            <div class="header-item">
                <span class="header-label">Address:</span> {_e(ad_addr_str)}
            </div>
            <div class="header-item">
                <span class="header-label">C&amp;R License #:</span> {_e(user.ffl_number or "N/A")}
            </div>
            <div class="header-item">
                <span class="header-label">Total Records:</span> {len(firearms)}
            </div>
        </div>
        <table>
            <thead>
                <tr>
                    <th>#</th>
                    <th>Manufacturer / Importer</th>
                    <th>Model</th>
                    <th>Serial Number</th>
                    <th>Type</th>
                    <th>Caliber / Gauge</th>
                    <th>Date Acquired</th>
                    <th>Acquired From</th>
                    <th>Acquired From Address</th>
                    <th>Date Disposed</th>
                    <th>Disposed To</th>
                    <th>Disposed To Address</th>
                    <th>Date of Birth (if no FFL)</th>
                    <th>ID (if no FFL)</th>
                    <th>Notes</th>
                </tr>
            </thead>
            <tbody>
                {rows_html}
            </tbody>
        </table>
        <p style="margin-top:20px; font-size:7pt; color:#555;">
            This record is maintained pursuant to 18 U.S.C. § 923 and 27 CFR Part 478.
            Yellow-highlighted rows indicate disposed items.
        </p>
    </body>
    </html>
    """

    if WEASYPRINT_AVAILABLE:
        return _render_pdf(html_content, AD_RECORD_CSS)
    else:
        # Fallback: return HTML as bytes if WeasyPrint not installed
        return html_content.encode("utf-8")


def generate_insurance_report(
    firearms: List[Firearm],
    user: User,
) -> bytes:
    """Generate a firearms insurance valuation report PDF.

    Produces a landscape letter PDF with acquisition prices, current values,
    and embedded primary photos. Falls back to HTML if WeasyPrint unavailable.

    Args:
        firearms: Active Firearm list with attachments eager-loaded.
        user:     Authenticated User whose address appears in the header.

    Returns:
        PDF bytes (or HTML bytes as fallback).
    """

    total_acquisition = sum(f.acquisition_price or 0 for f in firearms)
    total_current = sum(f.current_value or f.acquisition_price or 0 for f in firearms)

    rows_html = ""
    for f in firearms:
        acq_price = f"${f.acquisition_price:,.2f}" if f.acquisition_price else "N/A"
        cur_value = f"${f.current_value:,.2f}" if f.current_value else (acq_price if f.acquisition_price else "N/A")

        # Use primary image if set, otherwise first image attachment
        img_html = "<span style='color:#999;font-size:8pt;'>No image</span>"
        image_atts = [a for a in (f.attachments or []) if a.mime_type and a.mime_type.startswith("image/")]
        primary = next((a for a in image_atts if getattr(a, "is_primary", False)), None) or (image_atts[0] if image_atts else None)
        if primary:
            try:
                img_path = Path(os.getenv("UPLOAD_DIR", "./app/static/uploads")) / primary.filename
                img_data = base64.b64encode(img_path.read_bytes()).decode()
                img_html = f'<img src="data:{_e(primary.mime_type)};base64,{img_data}" style="max-width:90px;max-height:65px;object-fit:contain;">'
            except Exception:
                pass

        rows_html += f"""
        <tr>
            <td>{img_html}</td>
            <td>{_e(f.item_number)}</td>
            <td>{_e(f.manufacturer)} {_e(f.model)}</td>
            <td>{_e(f.serial_number)}</td>
            <td>{_e(f.caliber_gauge)}</td>
            <td>{_e(f.firearm_type.value if hasattr(f.firearm_type, 'value') else f.firearm_type)}</td>
            <td>{_e(f.condition or 'N/A')}</td>
            <td>{f.date_acquired.strftime('%m/%d/%Y') if f.date_acquired else ''}</td>
            <td>{acq_price}</td>
            <td>{cur_value}</td>
        </tr>"""

    now = date.today().strftime("%B %d, %Y")

    # Build owner address block
    addr_parts = []
    if getattr(user, 'address_line1', None): addr_parts.append(user.address_line1)
    if getattr(user, 'address_line2', None): addr_parts.append(user.address_line2)
    city_line = " ".join(filter(None, [getattr(user, 'city', None), getattr(user, 'state', None), getattr(user, 'zip_code', None)]))
    if city_line: addr_parts.append(city_line)
    if getattr(user, 'phone', None): addr_parts.append(user.phone)
    addr_html = "<br>".join(_e(p) for p in addr_parts) if addr_parts else ""

    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head><meta charset="UTF-8"></head>
    <body>
        <h1>Firearms Insurance Valuation Report</h1>
        <p class="meta">Prepared: {now} &bull; Owner: {_e(user.full_name or user.username)}{"<br>" + addr_html if addr_html else ""}<br>C&amp;R / FFL: {_e(user.ffl_number or "N/A")}</p>

        <div class="summary-box">
            <strong>Summary</strong><br>
            Total Items: <strong>{len(firearms)}</strong><br>
            Total Acquisition Cost: <strong>${total_acquisition:,.2f}</strong><br>
            Total Current Value: <strong>${total_current:,.2f}</strong>
        </div>

        <h2>Inventory Detail</h2>
        <table>
            <thead>
                <tr>
                    <th>Photo</th>
                    <th>Item #</th>
                    <th>Description</th>
                    <th>Serial Number</th>
                    <th>Caliber / Gauge</th>
                    <th>Type</th>
                    <th>Condition</th>
                    <th>Date Acquired</th>
                    <th>Acquisition Price</th>
                    <th>Current Value</th>
                </tr>
            </thead>
            <tbody>
                {rows_html}
                <tr class="total-row">
                    <td colspan="8">TOTALS</td>
                    <td>${total_acquisition:,.2f}</td>
                    <td>${total_current:,.2f}</td>
                </tr>
            </tbody>
        </table>

        <p class="disclaimer">
            This report is for insurance documentation purposes only. Current values are
            owner-estimated unless noted. This document does not constitute a professional appraisal.
            Consult a licensed appraiser for formal valuation.
        </p>
    </body>
    </html>
    """

    if WEASYPRINT_AVAILABLE:
        return _render_pdf(html_content, INSURANCE_CSS)
    else:
        return html_content.encode("utf-8")


# ── Firearm Summary PDF ───────────────────────────────────────────────────────

FIREARM_SUMMARY_CSS = """
@page {
    size: letter portrait;
    margin: 0.6in 0.65in 0.7in 0.65in;
    @bottom-right { content: "C&R Vault — Firearm Summary"; font-size: 7pt; color: #888; }
    @bottom-left  { content: string(firearm-id); font-size: 7pt; color: #888; }
}
body {
    font-family: Arial, sans-serif;
    font-size: 9pt;
    color: #1a1a1a;
    margin: 0;
}
h1 {
    font-size: 17pt;
    font-weight: 700;
    margin: 0 0 2px 0;
    color: #1a1a2e;
}
.subtitle {
    font-size: 10pt;
    color: #555;
    margin: 0 0 14px 0;
}
.firearm-id {
    string-set: firearm-id content();
}
.header-row {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 18px;
    gap: 20px;
}
.header-text { flex: 1; }
.header-badges { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 6px; }
.badge {
    display: inline-block;
    padding: 2px 8px;
    border-radius: 10px;
    font-size: 8pt;
    font-weight: 600;
    border: 1px solid;
}
.badge-active   { background: #d4edda; color: #155724; border-color: #c3e6cb; }
.badge-disposed { background: #f8d7da; color: #721c24; border-color: #f5c6cb; }
.badge-nfa      { background: #fff3cd; color: #856404; border-color: #ffc107; }
.badge-cr       { background: #cce5ff; color: #004085; border-color: #b8daff; }
.primary-photo {
    flex-shrink: 0;
    width: 180px;
    text-align: right;
}
.primary-photo img {
    max-width: 180px;
    max-height: 200px;
    object-fit: contain;
    background: #f5f5f5;
    border: 1px solid #ccc;
    border-radius: 4px;
}
.section {
    margin-bottom: 14px;
    break-inside: avoid;
}
.section-title {
    font-size: 8pt;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: #666;
    border-bottom: 1px solid #ccc;
    padding-bottom: 3px;
    margin-bottom: 8px;
}
.fields {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 6px 16px;
}
.fields.two-col { grid-template-columns: repeat(2, 1fr); }
.fields.one-col { grid-template-columns: 1fr; }
.field label {
    display: block;
    font-size: 7pt;
    color: #888;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    margin-bottom: 1px;
}
.field .val {
    font-size: 9pt;
    color: #1a1a1a;
}
.field .val.mono { font-family: 'Courier New', monospace; }
.notes-block {
    font-size: 9pt;
    white-space: pre-wrap;
    color: #333;
    background: #f9f9f9;
    border: 1px solid #e0e0e0;
    border-radius: 3px;
    padding: 8px 10px;
}
.photo-grid {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 10px;
    margin-top: 8px;
}
.photo-thumb img {
    width: 100%;
    height: auto;
    max-height: 160px;
    object-fit: contain;
    background: #f5f5f5;
    border: 1px solid #ccc;
    border-radius: 3px;
    display: block;
}
.photo-caption {
    font-size: 7pt;
    color: #888;
    margin-top: 2px;
    text-align: center;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
}
.divider { border: none; border-top: 1px solid #e0e0e0; margin: 12px 0; }
.generated { font-size: 7pt; color: #aaa; margin-top: 20px; text-align: right; }
"""


def generate_firearm_summary(firearm: "Firearm", user: "User") -> bytes:
    """Generate a single-firearm summary PDF with all fields and photos.

    Produces a portrait letter PDF containing:
    - Header with manufacturer/model, primary photo, and status badges
    - ATF required fields section
    - Physical details section
    - Valuation section (and NFA/C&R details if applicable)
    - Notes and condition notes
    - Photo gallery (all image attachments)

    Args:
        firearm: The Firearm model instance (with attachments loaded).
        user: The current User (for footer/ownership info).

    Returns:
        PDF bytes (or HTML bytes as fallback).
    """
    today = date.today().strftime("%B %d, %Y")
    upload_dir = Path(os.getenv("UPLOAD_DIR", "./app/static/uploads"))

    def field(label, val, mono=False):
        """Render one labelled value; the value is HTML-escaped here."""
        if not val or str(val) == "None":
            return ""
        mono_cls = ' mono' if mono else ''
        return f"""<div class="field"><label>{label}</label><div class="val{mono_cls}">{_e(val)}</div></div>"""

    def fmt_date(d):
        return d.strftime("%B %d, %Y") if d else None

    def fmt_money(v):
        return f"${v:,.2f}" if v else None

    # ── Primary photo ──────────────────────────────────────────────────────────
    image_atts = [a for a in (firearm.attachments or [])
                  if a.mime_type and a.mime_type.startswith("image/")]
    primary = next((a for a in image_atts if getattr(a, "is_primary", False)), None)               or (image_atts[0] if image_atts else None)

    primary_html = "<div style=\"width:180px\"></div>"
    if primary:
        img_path = upload_dir / primary.filename
        if img_path.exists():
            img_data = base64.b64encode(img_path.read_bytes()).decode()
            primary_html = (
                f'<div class="primary-photo">'
                f'<img src="data:{_e(primary.mime_type)};base64,{img_data}" '
                f'alt="Primary photo"></div>'
            )

    # ── Photo gallery (all images) ─────────────────────────────────────────────
    photo_grid = ""
    if image_atts:
        thumbs = []
        for att in image_atts:
            img_path = upload_dir / att.filename
            if not img_path.exists():
                continue
            img_data = base64.b64encode(img_path.read_bytes()).decode()
            caption = att.description or att.original_filename
            thumbs.append(
                f'<div class="photo-thumb">'
                f'<img src="data:{_e(att.mime_type)};base64,{img_data}" alt="">'
                f'<div class="photo-caption">{_e(caption)}</div>'
                f'</div>'
            )
        if thumbs:
            photo_grid = f"""
            <div class="section">
                <div class="section-title">Photos ({len(thumbs)})</div>
                <div class="photo-grid">{''.join(thumbs)}</div>
            </div>"""

    # ── Badges ─────────────────────────────────────────────────────────────────
    badges = []
    if firearm.is_active:
        badges.append('<span class="badge badge-active">Active</span>')
    else:
        badges.append('<span class="badge badge-disposed">Disposed</span>')
    if firearm.is_nfa:
        badges.append('<span class="badge badge-nfa">NFA</span>')
    if firearm.is_curio_relic:
        badges.append('<span class="badge badge-cr">C&amp;R</span>')
    badge_html = "".join(badges)

    # ── Acquisition source ─────────────────────────────────────────────────────
    acq_from = firearm.acquired_from_name or "—"
    if getattr(firearm, "acquired_from_ffl", None):
        ffl = firearm.acquired_from_ffl
        acq_from = f"{ffl.business_name or ffl.license_name} (FFL {ffl.ffl_number})"
    elif getattr(firearm, "acquired_from_individual", None):
        ind = firearm.acquired_from_individual
        acq_from = f"{ind.first_name} {ind.last_name}"

    disp_to = firearm.disposed_to_name or None
    if getattr(firearm, "disposed_to_ffl", None):
        disp_to = firearm.disposed_to_ffl.business_name or firearm.disposed_to_ffl.license_name
    elif getattr(firearm, "disposed_to_individual", None):
        ind = firearm.disposed_to_individual
        disp_to = f"{ind.first_name} {ind.last_name}"

    # ── Disposition section ────────────────────────────────────────────────────
    disp_section = ""
    if firearm.date_disposed:
        disp_section = f"""
        <div class="section">
            <div class="section-title" style="color:#c0392b;">Disposition</div>
            <div class="fields two-col">
                {field("Date Disposed", fmt_date(firearm.date_disposed))}
                {field("Disposition Type", firearm.disposition_type.value if firearm.disposition_type else None)}
                {field("Disposed To", disp_to)}
                {field("Disposition Price", fmt_money(firearm.disposition_price))}
            </div>
        </div>"""

    # ── NFA / C&R section ──────────────────────────────────────────────────────
    special_section = ""
    if firearm.is_nfa:
        special_section = f"""
        <div class="section">
            <div class="section-title">NFA Details</div>
            <div class="fields two-col">
                {field("Transfer Type", firearm.nfa_transfer_type)}
                {field("Tax Stamp Date", fmt_date(firearm.tax_stamp_date))}
                {field("Tax Stamp Amount", fmt_money(firearm.tax_stamp_amount))}
                {field("Trust / Entity", firearm.trust_name)}
            </div>
        </div>"""
    elif firearm.is_curio_relic and firearm.cr_eligibility_note:
        special_section = f"""
        <div class="section">
            <div class="section-title">C&amp;R Details</div>
            <div class="field"><div class="val">{_e(firearm.cr_eligibility_note)}</div></div>
        </div>"""

    # ── Condition / notes sections ─────────────────────────────────────────────
    cond_notes_html = ""
    if firearm.condition_notes:
        cond_notes_html = f"""
        <div class="section">
            <div class="section-title">Condition Notes</div>
            <div class="notes-block">{_e(firearm.condition_notes)}</div>
        </div>"""

    notes_html = ""
    if firearm.notes:
        notes_html = f"""
        <div class="section">
            <div class="section-title">Notes</div>
            <div class="notes-block">{_e(firearm.notes)}</div>
        </div>"""

    # ── Owner line ─────────────────────────────────────────────────────────────
    owner_parts = [user.full_name or user.username]
    if getattr(user, "ffl_number", None):
        owner_parts.append(f"FFL {user.ffl_number}")
    owner_line = " &nbsp;&bull;&nbsp; ".join(_e(p) for p in owner_parts)

    html_content = f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8">
<title>{_e(firearm.manufacturer)} {_e(firearm.model)} — Firearm Summary</title>
</head><body>

<div class="header-row">
    <div class="header-text">
        <div class="firearm-id">#{_e(firearm.item_number)}</div>
        <h1>{_e(firearm.manufacturer)} {_e(firearm.model)}</h1>
        <div class="subtitle">S/N: {_e(firearm.serial_number)} &nbsp;&bull;&nbsp; {_e(firearm.caliber_gauge)}</div>
        <div class="header-badges">{badge_html}</div>
    </div>
    {primary_html}
</div>

<div class="section">
    <div class="section-title">ATF Required Information</div>
    <div class="fields">
        {field("Manufacturer", firearm.manufacturer)}
        {field("Importer", firearm.importer)}
        {field("Model", firearm.model)}
        {field("Serial Number", firearm.serial_number, mono=True)}
        {field("Type", firearm.firearm_type.value if firearm.firearm_type else None)}
        {field("Caliber / Gauge", firearm.caliber_gauge)}
        {field("Date Acquired", fmt_date(firearm.date_acquired))}
        {field("Acquisition Type", firearm.acquisition_type.value if firearm.acquisition_type else None)}
        {field("Acquired From", acq_from)}
        {field("Acquisition Price", fmt_money(firearm.acquisition_price))}
    </div>
</div>

<div class="section">
    <div class="section-title">Physical Details</div>
    <div class="fields">
        {field("Country of Manufacture", firearm.country_of_manufacture)}
        {field("Year of Manufacture", firearm.year_of_manufacture)}
        {field("Barrel Length", f'{firearm.barrel_length}"' if firearm.barrel_length else None)}
        {field("Overall Length", f'{firearm.overall_length}"' if firearm.overall_length else None)}
        {field("Action", firearm.action)}
        {field("Finish", firearm.finish)}
        {field("Stock / Grip", firearm.stock_grip)}
        {field("Capacity", firearm.capacity)}
        {field("Condition", firearm.condition)}
        {field("Storage Location", firearm.location)}
    </div>
</div>

<div class="section">
    <div class="section-title">Valuation</div>
    <div class="fields two-col">
        {field("Acquisition Price", fmt_money(firearm.acquisition_price))}
        {field("Current Estimated Value", fmt_money(firearm.current_value))}
        {field("Last Valued", fmt_date(firearm.last_valued_date))}
    </div>
</div>

{disp_section}
{special_section}
{cond_notes_html}
{notes_html}
{photo_grid}

<div class="generated">
    Generated {today} &nbsp;&bull;&nbsp; {owner_line} &nbsp;&bull;&nbsp; C&amp;R Vault
</div>

</body></html>"""

    if not WEASYPRINT_AVAILABLE:
        return html_content.encode("utf-8")

    try:
        return _render_pdf(html_content, FIREARM_SUMMARY_CSS)
    except Exception:
        return html_content.encode("utf-8")

