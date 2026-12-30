"""
gen_manual.py — Build CR_Vault_User_Manual.pdf

Generates the User Manual PDF in the project root with reportlab. The
version number is read from the VERSION file, so bump VERSION before rebuilding.

Usage (from anywhere):
    pip install reportlab
    python docs/gen_manual.py

Recovered on 2026-11-30 from the claude.ai development chat, where this
script was only ever kept in a temporary sandbox.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0

from pathlib import Path
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_CENTER
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Table, TableStyle, PageBreak, HRFlowable)
from reportlab.platypus.flowables import Flowable
from reportlab.lib.colors import HexColor
import io
from xml.sax.saxutils import escape as xml_escape
import re as _re

# Paragraph text is markup: a bare "&" (as in "C&R") must be written "&amp;"
# or reportlab shows it as "C&R;". _amp() escapes any "&" that doesn't
# already start an entity, so plain "C&R" can be used anywhere.
_BARE_AMP = _re.compile(r"&(?!(?:[A-Za-z]+|#[0-9]+|#x[0-9A-Fa-f]+);)")


def _amp(t):
    return _BARE_AMP.sub("&amp;", t)

# Project root (this file lives in docs/) and the version it documents.
ROOT = Path(__file__).resolve().parent.parent
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()

YEAR = "2026"
NAVY=HexColor("#1a2e4a"); GOLD=HexColor("#d4a827"); LTBLUE=HexColor("#a8c4e0")
MUTED=HexColor("#888888"); NOTEBG=HexColor("#fff8e1"); WARNBG=HexColor("#fdecea")
ROWEVEN=HexColor("#f8f8f8"); THBG=HexColor("#1a2e4a")
W,H=letter
def S(n,**k): return ParagraphStyle(n,**k)
body=S("body",fontName="Helvetica",fontSize=9.5,leading=14,spaceAfter=4)
h1=S("h1",fontName="Helvetica-Bold",fontSize=14,textColor=NAVY,spaceAfter=6,spaceBefore=16,leading=18)
h2=S("h2",fontName="Helvetica-Bold",fontSize=11,textColor=NAVY,spaceAfter=4,spaceBefore=12,leading=14)
h3=S("h3",fontName="Helvetica-Bold",fontSize=10,textColor=HexColor("#333"),spaceAfter=3,spaceBefore=8,leading=13)
bullet=S("bullet",fontName="Helvetica",fontSize=9.5,leading=14,leftIndent=16,spaceAfter=2)
note_s=S("note",fontName="Helvetica",fontSize=9,leading=13,leftIndent=10,rightIndent=6,backColor=NOTEBG,borderPadding=5,spaceAfter=5,spaceBefore=3)
warn_s=S("warn",fontName="Helvetica",fontSize=9,leading=13,leftIndent=10,rightIndent=6,backColor=WARNBG,borderPadding=5,spaceAfter=5,spaceBefore=3)
toc_s=S("toc",fontName="Helvetica",fontSize=9.5,leading=14,spaceAfter=2)
toc_sub=S("toc_sub",fontName="Helvetica",fontSize=9,leading=13,leftIndent=14,spaceAfter=2,textColor=HexColor("#444"))
footer_s=S("footer",fontName="Helvetica",fontSize=7.5,textColor=MUTED,alignment=TA_CENTER,spaceBefore=20)
def P(t,s=body): return Paragraph(_amp(t),s)
def B(t): return Paragraph(f"\u2022 {_amp(t)}",bullet)
def NOTE(t): return Paragraph(f"<b>Note:</b> {_amp(t)}",note_s)
def WARN(t): return Paragraph(f"<b>Important:</b> {_amp(t)}",warn_s)
def HR(): return HRFlowable(width="100%",thickness=1.5,color=NAVY,spaceAfter=6,spaceBefore=2)
cell_s=S("cell",fontName="Helvetica",fontSize=9,leading=11)

def _cell(v):
    """Wrap a plain-text body cell in a Paragraph so long text wraps inside its column."""
    if not isinstance(v,str): return v
    return Paragraph(xml_escape(v),cell_s)

def mktable(data,cw=None):
    data=[data[0]]+[[_cell(v) for v in row] for row in data[1:]]
    t=Table(data,colWidths=cw,repeatRows=1)
    t.setStyle(TableStyle([('FONTNAME',(0,0),(-1,0),'Helvetica-Bold'),('FONTSIZE',(0,0),(-1,0),8.5),
        ('BACKGROUND',(0,0),(-1,0),THBG),('TEXTCOLOR',(0,0),(-1,0),colors.white),
        ('FONTNAME',(0,1),(-1,-1),'Helvetica'),('FONTSIZE',(0,1),(-1,-1),9),
        ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,ROWEVEN]),('GRID',(0,0),(-1,-1),0.25,HexColor("#cccccc")),
        ('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),6),('RIGHTPADDING',(0,0),(-1,-1),6),
        ('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
    return t
class TitlePage(Flowable):
    def __init__(self,feats): Flowable.__init__(self); self.feats=feats
    def draw(self):
        c=self.canv; c.setFillColor(NAVY); c.rect(0,0,W,H,fill=1,stroke=0)
        c.setFillColor(GOLD); c.setFont("Helvetica-Bold",54); c.drawCentredString(W/2,H-1.6*inch,"C&R VAULT")
        c.setFillColor(LTBLUE); c.setFont("Helvetica",13); c.drawCentredString(W/2,H-2.05*inch,"FIREARMS INVENTORY SYSTEM")
        c.setStrokeColor(GOLD); c.setLineWidth(2); c.line(W/2-1.4*inch,H-2.3*inch,W/2+1.4*inch,H-2.3*inch)
        c.setFillColor(colors.white); c.setFont("Helvetica-Bold",20); c.drawCentredString(W/2,H-2.75*inch,"User Manual")
        c.setFillColor(HexColor("#7fa8cc")); c.setFont("Helvetica",11); c.drawCentredString(W/2,H-3.1*inch,f"Version {VERSION}  \u2022  {YEAR} Edition")
        fx=W/2-2.4*inch; fy=H-3.7*inch
        for i in range(0,len(self.feats),2):
            for ci,feat in enumerate(self.feats[i:i+2]):
                cx=fx+ci*2.4*inch
                c.setFillColor(GOLD); c.setFont("Helvetica",10); c.drawString(cx,fy,"\u2713")
                c.setFillColor(HexColor("#a8c4e0")); c.drawString(cx+14,fy,feat)
            fy-=0.26*inch
        c.setFillColor(HexColor("#6a8aaa")); c.setFont("Helvetica",8)
        c.drawCentredString(W/2,1.0*inch,"C&R Vault is a record-keeping aid, not legal advice.")
        c.drawCentredString(W/2,0.82*inch,"Consult a qualified attorney for ATF compliance questions.")
    def wrap(self,aw,ah): return (aw,ah)
def on_page(canvas,doc):
    if doc.page==1: return
    canvas.saveState(); canvas.setFont("Helvetica",7.5); canvas.setFillColor(MUTED)
    canvas.drawString(0.75*inch,H-0.5*inch,"C&R VAULT User Manual")
    canvas.drawRightString(W-0.75*inch,H-0.5*inch,f"v{VERSION}")
    canvas.line(0.75*inch,H-0.58*inch,W-0.75*inch,H-0.58*inch)
    canvas.line(0.75*inch,0.65*inch,W-0.75*inch,0.65*inch)
    canvas.drawString(0.75*inch,0.48*inch,"C&R Vault \u2014 Self-Hosted Firearms Inventory System \u2014 For Personal Record-Keeping Use Only")
    canvas.drawRightString(W-0.75*inch,0.48*inch,f"Page {doc.page}")
    canvas.restoreState()

buf=io.BytesIO()
doc=SimpleDocTemplate(buf,pagesize=letter,leftMargin=0.75*inch,rightMargin=0.75*inch,topMargin=0.85*inch,bottomMargin=0.75*inch)
st=[]
st.append(TitlePage(["ATF A&D Record Keeping","Backup & Restore","NFA Item Tracking","Multi-User Access Control",
"C&R License Support","Insurance Valuation Reports","FFL Dealer Management","FFL Renewal History",
"Photo & Document Storage","Audit Logging","FFL Directory Lookup","Shareable Collection List",
"License Renewal Reminders","Mobile-Friendly Layout"]))
st.append(PageBreak())

st.append(P("Table of Contents",h1)); st.append(HR())
toc=[("1","Overview & Quick Start",False),("2","Dashboard",False),("3","Managing Firearms",False),
("3.1","Adding a Firearm",True),("3.2","Editing & Disposition",True),("3.3","Deleting a Firearm",True),
("3.4","Photos & Attachments",True),("3.5","Firearm PDF Summary",True),
("3.6","List Views: Status Filter, Columns & Mobile Cards",True),
("4","FFL Dealers",False),("4.1","FFL Directory Lookup & Import",True),("4.2","License Renewal History",True),
("5","Individuals",False),("5.1","When Their Details Change",True),("6","Reports",False),("6.1","Shareable Collection List",True),
("7","Settings & User Management",False),("7.1","Your Profile",True),("7.2","Your License Expiration & History",True),
("7.3","Managing Users & Roles",True),("7.4","Audit Log",True),("8","Backup & Restore",False),("8.1","Applying SQL Patches",True),
("9","Security & Privacy",False),("10","Using C&R Vault on a Phone",False),
("11","ATF Compliance Notes",False),("12","Troubleshooting",False)]
for n,t,sub in toc:
    st.append(P(f"{'&nbsp;'*4 if sub else ''}{n}&nbsp;&nbsp;{t}",toc_sub if sub else toc_s))
st.append(PageBreak())

# 1
st.append(P("1. Overview & Quick Start",h1)); st.append(HR())
st.append(P("<b>What is C&amp;R Vault?</b>",h2))
st.append(P("C&amp;R Vault is a self-hosted web application for firearms collectors, particularly Type 03 Curios &amp; Relics (C&amp;R) FFL holders. It provides a complete digital implementation of the ATF-required Acquisition &amp; Disposition (A&amp;D) bound book, plus photo storage, insurance valuation reports, a shareable collection list, FFL dealer tracking with renewal history, an audit trail, and multi-user access control. It runs entirely on your own hardware via Docker \u2014 your data never leaves your network.",body))
st.append(P("Quick Start",h2))
for i,t in enumerate(["<b>Set up your profile</b> \u2014 Settings \u2192 Profile, including your license number and expiration.",
"<b>Import FFL Directory</b> \u2014 Settings \u2192 FFL Directory.",
"<b>Add FFL dealers</b> you buy from regularly.",
"<b>Enter your inventory</b> \u2014 Firearms \u2192 Add Firearm.",
"<b>Test backup &amp; restore</b> before entering significant data."],1):
    st.append(P(f"{i}.&nbsp; {t}",bullet))
st.append(NOTE("Requires Docker and a modern browser. See the separate Setup & Installation Guide to get the application running \u2014 for an always-on server, that guide recommends Docker Engine over Docker Desktop."))
st.append(PageBreak())

# 2
st.append(P("2. Dashboard",h1)); st.append(HR())
st.append(P("The dashboard summarizes your collection and provides quick access to recent acquisitions.",body))
st.append(P("Stat Cards",h2))
st.append(P("The four count cards are clickable \u2014 each opens the firearms list pre-filtered to match the number shown:",body))
for l,d in [("Active Firearms","Opens the list of all active firearms."),
("NFA Items","Opens active firearms flagged NFA."),
("C&R Items","Opens active firearms flagged Curio &amp; Relic."),
("Disposed","Opens the list filtered to disposed firearms."),
("Collection Value","Blurred by default for privacy. Click to reveal, then toggle between Acquired (sum of acquisition prices) and Estimated (sum of current values).")]:
    st.append(B(f"<b>{l}</b> \u2014 {d}"))
st.append(P("License Reminder",h2))
st.append(P("If your own license expiration is set on your profile and falls within 90 days, a reminder banner appears above the stat cards; it turns red once the license has expired (see section 7.2).",body))
st.append(P("Navigation",h2))
st.append(P("Click the <b>C&amp;R VAULT</b> logo to return to the dashboard. Use the light/dark toggle (top-right) to switch themes. On phones, tap the hamburger menu to open the sidebar.",body))
st.append(PageBreak())

# 3
st.append(P("3. Managing Firearms",h1)); st.append(HR())
st.append(P("3.1 Adding a Firearm",h2))
st.append(P("Click <b>+ Add Firearm</b>. The form is organized into sections: ATF Required Fields, Physical Details, and NFA / C&amp;R.",body))
st.append(P("<b>ATF Required Fields</b>",h3))
for l,d in [("Item Number","Sequential, matches your bound book. The form suggests the number after the highest one in use; you can change it, but each number can be used only once."),
("Manufacturer / Importer","Manufacturer; add importer for foreign-made firearms."),
("Model / Serial Number","As marked."),
("Type","Pistol, Revolver, Rifle, Shotgun, SBR, SBS, Machine Gun, Suppressor, AOW, Other."),
("Caliber / Gauge","Searchable dropdown (300+ options) or custom entry."),
("Date Acquired / Source","Date acquired and whether from an FFL, Individual, or Other. For Other, enter the name and address.")]:
    st.append(B(f"<b>{l}</b> \u2014 {d}"))
st.append(P("<b>Physical Details & NFA / C&amp;R</b>",h3))
st.append(P("Country, year, action, barrel length, finish, stock, condition and notes, current value, and storage location. Check <b>NFA Item</b> for transfer type, tax stamp, and trust name; check <b>Curio &amp; Relic</b> to flag it.",body))
st.append(P("3.2 Editing & Disposition",h2))
st.append(P("Click <b>Edit</b>, then tick <i>Disposition (item has left collection)</i> to record Date Disposed, Disposition Type, Disposed To, and Price. When adding a firearm that has already left your collection, fill in the same section on the Add form; Date Disposed is then required. For an FFL or Individual, their name, address and ID are copied from their own record when you save, so check that it is up to date first; for Other, enter the name and address. For anyone without a license, also record a date of birth and an ID: an Individual's are copied from their own record (you can enter a different ID on the firearm), and for Other you enter both on the form.",body))
st.append(NOTE("Under 27 CFR 478.125(f), licensed collectors must record each disposition within seven days: the date, and either the licensee's name and license number or, for a person without a license, their name, address, date of birth, and how they were identified (such as a driver's license number)."))
st.append(P("3.3 Deleting a Firearm",h2))
st.append(P("Admins can click <b>Delete</b> on the detail page; the button is hidden for write and read users. Deletion is permanent and is recorded in the audit log. It is meant for entries created by mistake or during testing — when a firearm leaves your possession, record a disposition instead so the A&amp;D record stays complete. FFLs and individuals can likewise only be deleted by an admin.",body))
st.append(P("3.4 Photos & Attachments",h2))
for l,d in [("Bulk Upload","Select multiple files at once."),
("Supported Types","JPEG, PNG, GIF, WebP, PDF, TXT, DOC, DOCX. Validated by actual content, not just the extension. Max 50 MB each."),
("Primary Image","Set a cover photo shown in lists and reports.")]:
    st.append(B(f"<b>{l}</b> \u2014 {d}"))
st.append(P("3.5 Firearm PDF Summary",h2))
st.append(P("The <b>PDF Summary</b> button on any detail page generates a one-page PDF with all fields, condition notes, valuation, NFA/C&amp;R details, and a photo gallery.",body))
st.append(P("3.6 List Views: Status Filter, Columns & Mobile Cards",h2))
st.append(P("The firearms list has a <b>Status</b> dropdown that controls which firearms are shown:",body))
for l,d in [("Active Only","The default \u2014 firearms still in your inventory."),
("Disposed Only","Only firearms that have been disposed."),
("All (incl. Disposed)","Everything, active and disposed together.")]:
    st.append(B(f"<b>{l}</b> \u2014 {d}"))
st.append(P("This combines with the type filter (All / C&amp;R / NFA / General), sort, and search. The <b>Columns</b> button shows or hides individual columns (saved in your browser). On phones, the table becomes tappable cards \u2014 see section 10.",body))
st.append(PageBreak())

# 4
st.append(P("4. FFL Dealers",h1)); st.append(HR())
st.append(P("Store dealer contact details; FFLs appear in acquisition/disposition dropdowns and A&amp;D entries. Fields include business name, FFL number, license type, contact, address, expiration date, and attachments (e.g. scanned licenses). An FFL can't be deleted while a firearm references it.",body))
st.append(P("4.1 FFL Directory Lookup & Import",h2))
st.append(P("After importing the ATF directory, a <b>Lookup</b> button next to the FFL Number field auto-fills name, address, phone, license type, and expiration. If existing values differ, you're asked before overwriting.",body))
st.append(P("The import (Settings \u2192 FFL Directory) offers two modes:",body))
for l,d in [("Merge (default)","Adds new dealers and updates existing ones by FFL number, keeping entries not present in the uploaded file. Best for routine monthly updates."),
("Replace","Clears the entire directory first, then loads the file fresh. Use for a clean refresh.")]:
    st.append(B(f"<b>{l}</b> \u2014 {d}"))
st.append(NOTE("Download the monthly CSV from atf.gov. Because a dealer's FFL number changes when they renew, repeated Merge imports can accumulate superseded numbers over time; an occasional Replace gives a clean slate. Type 03 C&amp;R collector licenses are excluded from the ATF bulk file and won't return lookup results."))
st.append(P("4.2 License Renewal History",h2))
st.append(P("When you edit an FFL and its license number or expiration date changes \u2014 for example when a dealer renews \u2014 C&amp;R Vault automatically records the previous number and expiration date. The FFL detail page then shows a <b>License Renewal History</b> section listing the full chain of prior license numbers with the date each change was recorded.",body))
st.append(NOTE("The ATF license number encodes the expiration month and year, so a genuine renewal usually changes the number. Just edit the FFL record with the new number/expiration and the old values are saved automatically."))
st.append(P("5. Individuals",h1)); st.append(HR())
st.append(P("Track private parties in transfers (the ATF requires transferor/transferee name and address). Fields: name, DOB, contact, address, and driver's license details as on Form 4473.",body))
st.append(P("5.1 When Their Details Change",h2))
st.append(P("Each transaction keeps its own copy of the FFL's or individual's name, address, license number, date of birth and ID, and the A&amp;D record prints that copy (v1.13.0+).",body))
st.append(B("<b>They moved, renewed or changed their name</b> \u2014 edit their record as usual. Past transactions stay as recorded; new ones use the new details."))
st.append(B("<b>You are correcting a mistake</b> \u2014 also tick <i>I'm correcting a mistake</i> on their edit form. Past transactions with exactly the mistaken value are corrected too; others are left alone."))
st.append(B("<b>Something was missing</b> \u2014 a detail you add later, such as a date of birth, is filled in where past transactions lack it."))
st.append(B("<b>One transaction is wrong</b> \u2014 open the firearm and click <i>Correct the recorded details</i>."))
st.append(NOTE("Transactions from before v1.13.0 get a copy of the details on file at the first start after the update, and the firearm's page says so. If someone had moved, renewed or changed their name before that, correct those transactions by hand. A dealer's earlier license numbers are in their License Renewal History."))
st.append(PageBreak())

# 6
st.append(P("6. Reports",h1)); st.append(HR())
st.append(P("ATF A&amp;D Bound Book",h2))
st.append(P("Landscape PDF meeting 27 CFR 478.125 fields, with your name, address, phone, C&amp;R license number, record count, and date. Options: include disposed firearms; filter All / C&amp;R only / NFA only.",body))
st.append(P("The name, address, date of birth and ID columns show the FFL or individual as recorded for that transaction (v1.13.0+), or what was entered for Other. Date of birth and ID are for recipients without a license; they stay blank for dealers. A blank address, date of birth or ID for anyone else means it is not on file. Changing a dealer's or individual's details later doesn't change earlier entries (section 5.1). The PDF can contain dates of birth and driver's license numbers, so store and share it with care.",body))
st.append(NOTE("You are responsible for ensuring records are complete and accurate. Consult the ATF or an attorney for compliance guidance."))
st.append(P("Insurance Valuation Report",h2))
st.append(P("Portrait PDF listing active firearms with current values, primary photos, and a total \u2014 designed for your insurer.",body))
st.append(P("6.1 Shareable Collection List",h2))
st.append(P("A list to share with other collectors, downloaded as <b>CSV</b> (opens in Excel or any spreadsheet) or <b>plain text</b>. It always includes manufacturer, model, type, and caliber. Tick any extras: country, year, action, barrel length, condition, C&amp;R flag, NFA flag, or item number (country and year are ticked by default). Choose Active only or Include disposed. The list is sorted by manufacturer and model.",body))
st.append(NOTE("The list is built from a fixed set of descriptive fields only. Serial numbers, values, prices, where or when items were acquired or disposed, storage location, notes, and NFA tax/trust details are never included. Each download is recorded in the audit log."))
st.append(NOTE("Think before ticking <b>NFA flag</b> or <b>Item #</b>: the NFA flag shows which items are NFA-regulated, and item numbers correspond to your bound book."))
st.append(PageBreak())

# 7
st.append(P("7. Settings & User Management",h1)); st.append(HR())
st.append(P("7.1 Your Profile",h2))
st.append(P("Settings \u2192 Profile: full name, C&amp;R license number and expiration, address, phone (used in report headers), and Change Password (minimum 10 characters). Changing your password requires your current password, and signs you out on every other browser and device; this browser stays signed in.",body))
st.append(P("<b>Sign out other sessions</b> on the same page signs you out everywhere else without changing your password \u2014 for example after using a shared computer or losing a phone. An admin resetting your password or changing your role also signs you out everywhere.",body))
st.append(P("7.2 Your License Expiration & History",h2))
st.append(P("Enter your own C&amp;R / FFL license <b>expiration date</b> on the profile page. When your license is within 90 days of expiring, a warning banner appears at the top of the dashboard; once it has expired, the banner turns red. The banner links straight to the profile page.",body))
st.append(P("When you renew, update the license number and expiration on your profile and save. The previous number and expiration are recorded automatically and listed in a <b>License History</b> section on the profile page, so you keep a record of which license was in effect when. Reports always use the current number. Entering a license for the first time is not recorded as a renewal.",body))
st.append(NOTE("Profile saves are recorded in the audit log with the old and new values. Password changes are logged only as \"password changed.\""))
st.append(P("7.3 Managing Users & Roles",h2))
st.append(P("Three roles, admin-only management under Settings \u2192 Users.",body))
st.append(mktable([["Action","Admin","Write","Read"],
["View all records","Yes","Yes","Yes"],["Add / edit inventory","Yes","Yes","No"],
["Delete records","Yes","No","No"],["Generate reports & shareable list","Yes","Yes","Yes"],
["Manage users","Yes","No","No"],["Backup / Restore","Yes","No","No"],
["FFL Directory import","Yes","No","No"],["View audit log","Yes","No","No"]],[3.0*inch,1.05*inch,1.05*inch,1.05*inch]))
st.append(P("7.4 Audit Log",h2))
st.append(P("Settings \u2192 Audit Log (admin only) records logins, failed login attempts, and create / update / delete actions on firearms, FFLs, individuals, and users, plus admin actions such as database restores and SQL patches. Each entry captures the timestamp, username, action, record type and ID, a short detail, and the client IP address. Edits list each changed value, old and new (v1.12.0+), which can include personal details such as birth dates and ID numbers; these stay in the log, and in backups, after the record itself is deleted. Files added or deleted, changed descriptions, and a changed main photo are recorded too; password changes appear as \"password changed\" with no password data. Shareable-list downloads appear as <b>export</b> entries listing the format, item count, and columns.",body))
st.append(P("Filter by action, by a date range (From / To, inclusive), and by row limit (100 / 500 / 1000 / All). Filters combine; Clear resets them. The log is append-only and included in database backups.",body))
st.append(PageBreak())

# 8
st.append(P("8. Backup & Restore",h1)); st.append(HR())
st.append(P("Settings \u2192 Backup & Restore (admin only). Regular backups are strongly recommended, especially before upgrades or migrating hosts.",body))
st.append(B("<b>Database Only (.sql)</b> \u2014 all records, users, FFLs, individuals, license histories, and the audit log. No uploaded files."))
st.append(B("<b>Full Backup (.zip)</b> \u2014 database plus all uploaded photos/documents. Recommended for disaster recovery and for moving between Docker hosts."))
st.append(B("<b>Automatic backups</b> \u2014 on by default (v1.9.0+): database and files, starting at 07:00 server time. Under <i>Automatic Backups</i> you can choose how often (every 1, 6, 12 or 24 hours), where they are saved, how many days to keep, or use <b>Back Up Now</b>. Every backup from the last 24 hours is kept, then the last one of each day. Admins see a warning on the dashboard if one fails."))
st.append(B("<b>Only new files are copied</b> \u2014 each photo and document is stored once and shared between backups, so backups after the first are quick and small (v1.10.0+). If nothing has changed since the last one, no new backup is made. Every backup still restores on its own: pick it in the list, type <font name='Courier'>RESTORE</font>, and click Restore This Backup. Clicking a backup's name downloads it as a complete .zip."))
st.append(B("<b>Deleting backups</b> \u2014 old ones are removed for you, but you can also tick backups in the list and click <b>Delete Selected</b> (v1.11.0+). This can't be undone. Photos and documents that another backup needs are kept, and so is at least one backup. Delete them here rather than on the drive or NAS, so that nothing the others need is removed."))
st.append(B("<b>Where they are saved</b> \u2014 built-in storage, or a drive, network share or folder connected on the server. <i>Add a drive, network share or folder</i> on the page shows how. Changing the location starts a new, complete backup there. To restore on a new server, connect the drive, choose it, and restore from the list."))
st.append(WARN("Built-in storage is on the server itself, so it doesn't protect against losing the server or its disk. Save to a separate drive or share, or download a backup regularly."))
st.append(P("To restore: choose the matching section, select your file, type <font name='Courier'>RESTORE</font> to confirm, and click Restore. It runs in the background and you return to the main page; the result (success or failure) is shown at the top of the Backup &amp; Restore page.",body))
st.append(B("<b>Automatic safety backup</b> \u2014 before every restore, the current database is saved automatically. The five most recent are listed under <i>Automatic Pre-Restore Backups</i> and can be downloaded and restored to undo a restore."))
st.append(B("<b>All or nothing</b> \u2014 if the backup file contains any error, the restore is rolled back and nothing changes."))
st.append(B("<b>Audit history kept</b> \u2014 audit log entries newer than the backup are carried over, so the record of what happened isn't lost."))
st.append(WARN("Restoring replaces the current records with those in the backup. Records entered after the backup was taken are replaced too (they remain in the automatic safety backup)."))
st.append(P("8.1 Applying SQL Patches",h2))
st.append(P("From v1.6.1, missing tables and columns are added automatically at startup, so patches are mainly for data corrections or older installs: Settings \u2192 Backup & Restore \u2192 Apply SQL Patch, select the file, type PATCH, click Apply. The patch runs as a single transaction: if any statement fails, nothing changes. Schema-only migrations may report \"0 statements executed\" on success.",body))

# 9
st.append(P("9. Security & Privacy",h1)); st.append(HR())
for l,d in [("HTTPS / TLS","All traffic encrypted; the self-signed cert causes browser warnings but provides full encryption."),
("JWT Authentication","Signed tokens in HttpOnly cookies, protecting against XSS."),
("Password Hashing","bcrypt; plaintext passwords are never stored."),
("Mandatory SECRET_KEY","The app refuses to start with a missing or insecure signing key, preventing forged sessions."),
("Revocable Sessions","Changing a password, or Sign out other sessions, ends every other session at once."),
("Cross-Site Request Protection","Changes are only accepted from C&amp;R Vault's own pages, so another website (or another service on the same server) can't act through your browser."),
("Least Privilege","The app runs as an unprivileged user in its container and connects to the database with an account that has no administrator rights."),
("Login Rate Limiting","Repeated failed logins from one address trigger a temporary lockout."),
("Role-Based Access Control","Three roles, enforced on every mutating route."),
("Security Headers","X-Frame-Options, X-Content-Type-Options, Referrer-Policy, and a Content-Security-Policy on all responses."),
("Upload Validation","Files are checked by content signature, not just extension."),
("Audit Trail","Logins, record changes, profile changes, and shareable-list exports are logged (section 7.4)."),
("No External Services / No Tracking","No outbound connections, analytics, or ads. Data stays on your network.")]:
    st.append(B(f"<b>{l}</b> \u2014 {d}"))
st.append(WARN("The .env file holds secrets (DB password, SECRET_KEY) in plaintext. chmod 600 .env on Linux and never commit it. Generate SECRET_KEY with: python3 -c \"import secrets; print(secrets.token_hex(32))\""))
st.append(PageBreak())

# 10
st.append(P("10. Using C&R Vault on a Phone",h1)); st.append(HR())
st.append(P("The interface adapts to small screens:",body))
for l,d in [("Sidebar","Collapses behind a hamburger menu; tap to open, tap outside to close."),
("Firearms list","Becomes a stack of tappable cards \u2014 photo, item number, manufacturer/model, serial, type, caliber, status badges, and price \u2014 instead of a wide scrolling table."),
("Dashboard cards","The clickable stat cards work the same on mobile, opening the matching filtered list."),
("Detail pages","Action buttons collapse to icons, and fields stack into a single readable column.")]:
    st.append(B(f"<b>{l}</b> \u2014 {d}"))
st.append(NOTE("Sorting controls live in the table header, hidden on phones. To sort, use a tablet or desktop. The Status filter and search remain available on mobile."))

# 11
st.append(P("11. ATF Compliance Notes",h1)); st.append(HR())
st.append(WARN("C&R Vault assists with record-keeping. It does not provide legal advice or guarantee ATF compliance. Consult a qualified attorney or the ATF directly."))
st.append(P("Required Bound Book Fields (27 CFR 478.125)",h2))
st.append(mktable([["ATF Required Field","C&R Vault Field"],
["Manufacturer and/or Importer","manufacturer + importer"],["Model","model"],
["Serial Number","serial_number"],["Type","firearm_type"],["Caliber or Gauge","caliber_gauge"],
["Date Acquired","date_acquired"],["Name & Address - Acquired From","acquired_from_* fields, or the linked FFL / individual"],
["Date Disposed","date_disposed"],["Name & Address - Disposed To","disposed_to_* fields, or the linked FFL / individual"],
["Date of Birth - Disposed To (non-licensee)","disposed_to_birth_date, or the linked individual"],
["Identification - Disposed To (non-licensee)","disposed_to_identification, or the linked individual's driver's license"]],[3.1*inch,3.4*inch]))
st.append(P("Maintain the bound book for the life of the license and 20 years after (27 CFR 478.129). ATF inspectors may request access during compliance inspections.",body))
st.append(PageBreak())

# 12
st.append(P("12. Troubleshooting",h1)); st.append(HR())
for issue,steps in [
("Web container won't start",["Most often a missing or too-short SECRET_KEY in .env \u2014 generate a 64-char key and rebuild.","Check logs: docker compose logs web --tail 50"]),
("Web server will not start: \"column ... does not exist\" in the logs",["Upgrade to v1.6.1 or later, which adds missing columns automatically at startup. On v1.6.0, apply crvault_add_user_license.sql from the command line (Setup Guide section 8, Method B), then docker compose restart web."]),
("'docker-credential-desktop' not found on a server",["Leftover from a prior Docker Desktop install. Remove the \"credsStore\": \"desktop\" line from ~/.docker/config.json (see Setup Guide 3.8)."]),
("Version or new features don't appear after updating files",["Rebuild with docker compose up -d --build (a restart keeps the old image), then hard-refresh the browser (Ctrl+Shift+R)."]),
("Can't access the app",["docker compose ps \u2014 confirm both containers run.","Ensure port 8000 isn't blocked by the firewall."]),
("Audit Log, FFL History, or profile page is empty/errors",["From v1.6.1, missing tables and columns are created automatically at startup \u2014 rebuild and check docker compose logs web for [crvault] schema messages. On older versions, apply the bundled migrations: crvault_add_audit_log.sql, crvault_add_ffl_history.sql, and crvault_add_user_license.sql."]),
("Shareable list opens with odd characters in Excel",["Use the CSV option, which is saved with a UTF-8 marker so Excel shows accented names correctly; open it by double-clicking rather than pasting."]),
("Restore appears to hang",["It runs in the background \u2014 wait 10\u201315 seconds, then check the result at the top of Settings \u2192 Backup &amp; Restore."]),
("\"Automatic backups need attention\"",["The dashboard message says why. Common causes are a nearly full disk (1 GB must stay free), an unplugged drive (reconnect it, then restart C&R Vault), or a folder the app can't write to. It tries again every hour; use Back Up Now to test a fix."]),
("Restore failed",["Nothing was changed. The message on the Backup &amp; Restore page names the first error in the backup file."]),
("Cannot delete an FFL / individual",["A firearm still references it \u2014 reassign or delete those firearms first."]),
("Dropdowns not working on the firearm form",["Check the browser console (F12) for a JavaScript error, often a stray non-ASCII character from a customized template."])]:
    st.append(P(f"<b>{issue}</b>",h3))
    for s in steps: st.append(B(s))
st.append(P(f"C&amp;R Vault User Manual \u2014 Version {VERSION} \u2014 {YEAR}  |  PolyForm Noncommercial License 1.0.0  |  Not legal advice.",footer_s))

doc.build(st,onFirstPage=on_page,onLaterPages=on_page)
open((ROOT / 'CR_Vault_User_Manual.pdf'),'wb').write(buf.getvalue())
print(f"User Manual: {len(buf.getvalue()):,} bytes")
