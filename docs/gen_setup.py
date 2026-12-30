"""
gen_setup.py — Build CR_Vault_Setup_Guide.pdf

Generates the Setup & Installation Guide PDF in the project root with
reportlab. The version number is read from the VERSION file, so bump VERSION before rebuilding.

Usage (from anywhere):
    pip install reportlab
    python docs/gen_setup.py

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
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer, Table,
    TableStyle, PageBreak, HRFlowable)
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
CODEBG=HexColor("#f4f4f4"); ROWEVEN=HexColor("#f8f8f8"); THBG=HexColor("#1a2e4a")
W,H = letter

def S(n,**k): return ParagraphStyle(n,**k)
body=S("body",fontName="Helvetica",fontSize=9.5,leading=14,spaceAfter=4)
h1=S("h1",fontName="Helvetica-Bold",fontSize=14,textColor=NAVY,spaceAfter=6,spaceBefore=16,leading=18)
h2=S("h2",fontName="Helvetica-Bold",fontSize=11,textColor=NAVY,spaceAfter=4,spaceBefore=12,leading=14)
h3=S("h3",fontName="Helvetica-Bold",fontSize=10,textColor=HexColor("#333"),spaceAfter=3,spaceBefore=8,leading=13)
bullet=S("bullet",fontName="Helvetica",fontSize=9.5,leading=14,leftIndent=16,spaceAfter=2)
code_s=S("code",fontName="Courier",fontSize=8,leading=11,backColor=CODEBG,leftIndent=8,rightIndent=8,borderPadding=5,spaceAfter=5,spaceBefore=3)
note_s=S("note",fontName="Helvetica",fontSize=9,leading=13,leftIndent=10,rightIndent=6,backColor=NOTEBG,borderPadding=5,spaceAfter=5,spaceBefore=3)
warn_s=S("warn",fontName="Helvetica",fontSize=9,leading=13,leftIndent=10,rightIndent=6,backColor=WARNBG,borderPadding=5,spaceAfter=5,spaceBefore=3)
toc_s=S("toc",fontName="Helvetica",fontSize=9.5,leading=14,spaceAfter=2)
toc_sub=S("toc_sub",fontName="Helvetica",fontSize=9,leading=13,leftIndent=14,spaceAfter=2,textColor=HexColor("#444"))
footer_s=S("footer",fontName="Helvetica",fontSize=7.5,textColor=MUTED,alignment=TA_CENTER,spaceBefore=20)

def P(t,s=body): return Paragraph(_amp(t),s)
def B(t): return Paragraph(f"\u2022 {_amp(t)}",bullet)
def NOTE(t): return Paragraph(f"<b>Note:</b> {_amp(t)}",note_s)
def WARN(t): return Paragraph(f"<b>Important:</b> {_amp(t)}",warn_s)
def CODE(t): return Paragraph(_amp(t).replace('\n','<br/>').replace(' ','&nbsp;'),code_s)
def HR(): return HRFlowable(width="100%",thickness=1.5,color=NAVY,spaceAfter=6,spaceBefore=2)

cell_s=S("cell",fontName="Helvetica",fontSize=9,leading=11)

def _cell(v):
    """Wrap a plain-text body cell in a Paragraph so long text wraps inside its column."""
    if not isinstance(v,str): return v
    return Paragraph(xml_escape(v),cell_s)

def mktable(data,cw=None):
    data=[data[0]]+[[_cell(v) for v in row] for row in data[1:]]
    t=Table(data,colWidths=cw,repeatRows=1)
    t.setStyle(TableStyle([
        ('FONTNAME',(0,0),(-1,0),'Helvetica-Bold'),('FONTSIZE',(0,0),(-1,0),8.5),
        ('BACKGROUND',(0,0),(-1,0),THBG),('TEXTCOLOR',(0,0),(-1,0),colors.white),
        ('FONTNAME',(0,1),(-1,-1),'Helvetica'),('FONTSIZE',(0,1),(-1,-1),9),
        ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,ROWEVEN]),
        ('GRID',(0,0),(-1,-1),0.25,HexColor("#cccccc")),('VALIGN',(0,0),(-1,-1),'TOP'),
        ('LEFTPADDING',(0,0),(-1,-1),6),('RIGHTPADDING',(0,0),(-1,-1),6),
        ('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
    return t

class TitlePage(Flowable):
    def __init__(self,items): Flowable.__init__(self); self.items=items
    def draw(self):
        c=self.canv
        c.setFillColor(NAVY); c.rect(0,0,W,H,fill=1,stroke=0)
        c.setFillColor(GOLD); c.setFont("Helvetica-Bold",54)
        c.drawCentredString(W/2,H-1.6*inch,"C&R VAULT")
        c.setFillColor(LTBLUE); c.setFont("Helvetica",13)
        c.drawCentredString(W/2,H-2.05*inch,"FIREARMS INVENTORY SYSTEM")
        c.setStrokeColor(GOLD); c.setLineWidth(2)
        c.line(W/2-1.4*inch,H-2.3*inch,W/2+1.4*inch,H-2.3*inch)
        c.setFillColor(colors.white); c.setFont("Helvetica-Bold",20)
        c.drawCentredString(W/2,H-2.75*inch,"Setup & Installation Guide")
        c.setFillColor(HexColor("#7fa8cc")); c.setFont("Helvetica",11)
        c.drawCentredString(W/2,H-3.1*inch,f"Version {VERSION}  \u2022  {YEAR} Edition")
        y=H-3.6*inch; cw=2.2*inch; tw=cw*2; x0=(W-tw)/2
        c.setFillColor(HexColor("#243d5c")); c.rect(x0,y-0.28*inch,tw,0.28*inch,fill=1,stroke=0)
        c.setFillColor(GOLD); c.setFont("Helvetica-Bold",9)
        c.drawCentredString(x0+cw/2,y-0.2*inch,"Windows")
        c.drawCentredString(x0+cw*1.5,y-0.2*inch,"RHEL (server)")
        rh=0.22*inch
        for i,(l,r) in enumerate(self.items):
            ry=y-0.28*inch-(i+1)*rh
            if i%2==0:
                c.setFillColor(HexColor("#1e3550")); c.rect(x0,ry,tw,rh,fill=1,stroke=0)
            c.setFillColor(HexColor("#c0d8f0")); c.setFont("Helvetica",8.5)
            c.drawString(x0+8,ry+5,l); c.drawString(x0+cw+8,ry+5,r)
        c.setStrokeColor(HexColor("#3a5a7a")); c.setLineWidth(0.5)
        c.rect(x0,y-0.28*inch-len(self.items)*rh,tw,0.28*inch+len(self.items)*rh,fill=0)
        c.line(x0+cw,y-0.28*inch-len(self.items)*rh,x0+cw,y)
        c.setFillColor(HexColor("#6a8aaa")); c.setFont("Helvetica",8)
        c.drawCentredString(W/2,y-0.28*inch-len(self.items)*rh-0.35*inch,
            "See the separate User Manual for day-to-day usage of the application.")
    def wrap(self,aw,ah): return (aw,ah)

def on_page(canvas,doc):
    if doc.page==1: return
    canvas.saveState(); canvas.setFont("Helvetica",7.5); canvas.setFillColor(MUTED)
    canvas.drawString(0.75*inch,H-0.5*inch,"C&R VAULT Setup Guide")
    canvas.drawRightString(W-0.75*inch,H-0.5*inch,f"v{VERSION}")
    canvas.line(0.75*inch,H-0.58*inch,W-0.75*inch,H-0.58*inch)
    canvas.line(0.75*inch,0.65*inch,W-0.75*inch,0.65*inch)
    canvas.drawString(0.75*inch,0.48*inch,"C&R Vault Setup Guide \u2014 Self-Hosted Firearms Inventory System")
    canvas.drawRightString(W-0.75*inch,0.48*inch,f"Page {doc.page}")
    canvas.restoreState()

buf=io.BytesIO()
doc=SimpleDocTemplate(buf,pagesize=letter,leftMargin=0.75*inch,rightMargin=0.75*inch,topMargin=0.85*inch,bottomMargin=0.75*inch)
st=[]
st.append(TitlePage([
    ("Local: Docker Desktop","Docker Engine (recommended)"),
    ("Remote: Accessible from LAN","Start automatically on boot"),
    ("SSL certificate setup","Firewall configuration"),
    ("Browser trust config","Migrate from Docker Desktop"),
    ("Backup & Restore","Running as a service"),
]))
st.append(PageBreak())

# TOC
st.append(P("Table of Contents",h1)); st.append(HR())
toc=[("1","Prerequisites & Choosing Docker Engine vs Desktop",False),
("2","Windows Installation",False),
("2.1","Local \u2014 Install, Configure & Run",True),
("2.2","Local \u2014 SSL Certificate (Recommended)",True),
("2.3","Remote \u2014 Accessing from Other Machines on LAN",True),
("3","RHEL Installation (Server)",False),
("3.1","Install Docker Engine",True),
("3.2","Copy Application Files",True),
("3.3","Configure .env",True),
("3.4","Open Firewall Port",True),
("3.5","First Run",True),
("3.6","SSL Certificate for Network Access",True),
("3.7","Start Automatically on Boot",True),
("3.8","Migrating from Docker Desktop to Docker Engine",True),
("4","First-Time Application Setup",False),
("5","Upgrading",False),
("6","Uninstalling",False),
("7","File Structure Reference",False),
("8","Applying SQL Patches & Migrations",False),
("9","Automatic Backups to a NAS (NFS or SMB)",False)]
for n,t,sub in toc:
    st.append(P(f"{'&nbsp;'*4 if sub else ''}{n}&nbsp;&nbsp;{t}",toc_sub if sub else toc_s))
st.append(PageBreak())

# 1 Prerequisites
st.append(P("1. Prerequisites & Choosing Docker Engine vs Desktop",h1)); st.append(HR())
st.append(P("Both platforms require:",body))
st.append(mktable([
    ["Component","Windows","RHEL (server)"],
    ["Docker","Docker Desktop 4.x+","Docker Engine 25+ (docker-ce)"],
    ["CPU","x86_64, 2+ cores","x86_64, 2+ cores"],
    ["RAM","4 GB min, 8 GB recommended","2 GB minimum"],
    ["Disk","10 GB free","10 GB free"],
    ["Network","Local only (default)","LAN access on port 8000"],
    ["Browser","Chrome, Edge, Firefox, Safari","Any modern browser on LAN"],
],[1.3*inch,2.6*inch,2.6*inch]))
st.append(Spacer(1,8))
st.append(P("Docker Engine vs Docker Desktop (read before installing on a server)",h2))
st.append(P("There are two different Docker products, and the right choice depends on whether this machine is a desktop or an unattended server:",body))
st.append(B("<b>Docker Engine (docker-ce)</b> \u2014 the lightweight, headless daemon. It installs a real system service (<font name='Courier'>docker.service</font>) that can be enabled to start at boot with <font name='Courier'>systemctl enable docker</font>. <b>This is the correct choice for an always-on server</b> and is what this guide uses for RHEL."))
st.append(B("<b>Docker Desktop</b> \u2014 a GUI application that runs the engine inside its own virtual machine. On Linux it runs as a per-user service tied to a graphical login session, so there is <i>no</i> system <font name='Courier'>docker.service</font> and it does not reliably start on a headless boot. It is intended for desktop development, not servers."))
st.append(WARN("If you installed Docker Desktop on a RHEL server and found that <font name='Courier'>sudo systemctl enable docker</font> fails with \"docker.service does not exist,\" that is expected \u2014 Docker Desktop does not create that service. For a server, use Docker Engine (section 3.1), and if you already installed Docker Desktop, see section 3.8 to migrate."))
st.append(Spacer(1,6))
st.append(P("Tested and supported OS versions:",body))
st.append(mktable([
    ["Platform","Tested On","Expected to Work"],
    ["Windows","Windows 11","Windows 10 (build 21H2+, with WSL2)"],
    ["RHEL","RHEL 9.7","RHEL 8.x and 9.x; other RHEL-family distros may require adjusted Docker install steps"],
],[1.0*inch,1.5*inch,4.0*inch]))
st.append(PageBreak())

# 2 Windows
st.append(P("2. Windows Installation",h1)); st.append(HR())
st.append(NOTE("Tested on Windows 11. Windows 10 (21H2+, WSL2 enabled) should also work. On Windows, Docker Desktop is the normal choice, but note it starts at user sign-in, not at boot \u2014 for an unattended always-on host, prefer the RHEL + Docker Engine setup in section 3."))
st.append(P("2.1 Local \u2014 Install, Configure & Run",h2))
st.append(P("<b>Install Docker Desktop</b>",h3))
for i,t in enumerate(["<b>Download</b> \u2014 https://docker.com/products/docker-desktop",
"<b>Run installer</b> \u2014 Accept defaults. Enable WSL 2 backend when prompted. Restart when required.",
"<b>Start Docker Desktop</b> \u2014 Launch from Start menu; wait for the whale icon to show <i>Running</i>.",
"<b>Verify</b> \u2014 PowerShell: <font name='Courier'>docker --version</font> and <font name='Courier'>docker compose version</font>"],1):
    st.append(P(f"{i}.&nbsp; {t}",bullet))
st.append(P("<b>Copy Application Files</b>",h3))
st.append(CODE("mkdir C:\\C&R\nmkdir C:\\C&R\\ssl"))
st.append(P("Extract the distribution zip into <font name='Courier'>C:\\C&amp;R\\</font> so it contains docker-compose.yml, Dockerfile, requirements.txt, .env.example, VERSION, the app/ directory, and the PDF guides.",body))
st.append(P("<b>Configure .env</b>",h3))
for i,t in enumerate(["<font name='Courier'>copy C:\\C&amp;R\\.env.example C:\\C&amp;R\\.env</font>",
"Open .env in Notepad and replace every placeholder with strong values.",
"Generate a SECRET_KEY: <font name='Courier'>python3 -c \"import secrets; print(secrets.token_hex(32))\"</font>",
"Set <font name='Courier'>DB_PASSWORD</font> and <font name='Courier'>DB_APP_PASSWORD</font> to two different strong passwords (generate each with <font name='Courier'>python3 -c \"import secrets; print(secrets.token_urlsafe(24))\"</font>). Since v1.8.0 the app uses its own unprivileged database account (DB_APP_PASSWORD); the superuser password (DB_PASSWORD) is only given to the database containers.",
"Set <font name='Courier'>HTTPS=false</font> for local-only use (or see 2.2 for HTTPS)."],1):
    st.append(P(f"{i}.&nbsp; {t}",bullet))
st.append(WARN("SECRET_KEY, DB_APP_PASSWORD and ADMIN_PASSWORD are mandatory. Nothing starts if DB_APP_PASSWORD is missing; the containers refuse to start if any of them is still the example placeholder, if SECRET_KEY is shorter than 32 characters, or if DB_APP_PASSWORD is shorter than 16 characters or the same as DB_PASSWORD."))
st.append(P("<b>First Run</b>",h3))
st.append(CODE("cd C:\\C&R\ndocker compose up -d --build"))
st.append(P("Wait 20\u201330 seconds, then open <b>http://localhost:8000</b>. Log in with ADMIN_USERNAME / ADMIN_PASSWORD from .env.",body))
st.append(mktable([["Action","Command"],
["View logs","docker compose logs web --tail 50"],
["Stop","docker compose down"],
["Restart","docker compose restart web"],
["Rebuild (after a version update)","docker compose up -d --build"],
["Wipe all data","docker compose down -v"]],[2.2*inch,4.3*inch]))
st.append(P("2.2 Local \u2014 SSL Certificate Setup (Recommended)",h2))
st.append(P("HTTPS encrypts traffic and enables secure cookie handling.",body))
st.append(P("<b>Step 1</b> \u2014 Generate the certificate (PowerShell):",body))
st.append(CODE('docker run --rm -v "C:\\C&R\\ssl:/ssl" alpine/openssl req -x509 ^\n  -newkey rsa:2048 -nodes -days 3650 ^\n  -keyout /ssl/localhost.key -out /ssl/localhost.crt ^\n  -subj "/CN=localhost" ^\n  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"'))
st.append(P("<b>Step 2</b> \u2014 Set <font name='Courier'>HTTPS=true</font> in .env, then rebuild:",body))
st.append(CODE("docker compose down\ndocker compose up -d --build"))
st.append(P("<b>Step 3</b> \u2014 Trust the certificate (admin PowerShell):",body))
st.append(CODE('certutil -addstore -f "Root" "C:\\C&R\\ssl\\localhost.crt"'))
st.append(P("<b>Step 4</b> \u2014 Restart your browser and open <b>https://localhost:8000</b>",body))
st.append(NOTE("Chrome and Edge use the Windows certificate store automatically. Brave: import via brave://settings/certificates \u2192 Authorities."))
st.append(P("2.3 Remote \u2014 Accessing from Other Machines on Your LAN",h2))
st.append(P("C&R Vault listens on all interfaces, so other machines on your LAN can reach it once Windows Firewall allows the connection.",body))
st.append(P("<b>Step 1</b> \u2014 Allow port 8000 (admin PowerShell):",body))
st.append(CODE('New-NetFirewallRule -DisplayName "C&R Vault" `\n  -Direction Inbound -Protocol TCP `\n  -LocalPort 8000 -Action Allow'))
st.append(P("<b>Step 2</b> \u2014 Find your IP: <font name='Courier'>ipconfig</font> (look for IPv4 Address).",body))
st.append(P("<b>Step 3</b> \u2014 Regenerate the certificate so it includes this PC's LAN IP: use the command in section 3.6, with the IP from Step 2 in place of &lt;server-IP&gt;. Then import the new localhost.crt on each client with certutil.",body))
st.append(P("<b>Step 4</b> \u2014 Access at <b>https://&lt;server-IP&gt;:8000</b>",body))
st.append(NOTE("Mobile devices that can't import the certificate can still use the app by accepting the browser's self-signed warning. The connection remains encrypted."))
st.append(PageBreak())

# 3 RHEL
st.append(P("3. RHEL Installation (Server)",h1)); st.append(HR())
st.append(NOTE("Tested on RHEL 9.7. RHEL 8.x should work with the same commands. This section uses Docker Engine (docker-ce), the correct choice for an unattended server (see section 1)."))
st.append(P("3.1 Install Docker Engine",h2))
st.append(CODE("sudo dnf install -y yum-utils\nsudo yum-config-manager --add-repo \\\n  https://download.docker.com/linux/rhel/docker-ce.repo\nsudo dnf install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin\nsudo systemctl enable --now docker\nsudo usermod -aG docker $USER && newgrp docker"))
st.append(P("<font name='Courier'>systemctl enable --now docker</font> both starts Docker now and sets it to start on every boot. Confirm with <font name='Courier'>systemctl is-enabled docker</font> (should print <font name='Courier'>enabled</font>).",body))
st.append(P("3.2 Copy Application Files",h2))
st.append(CODE("sudo mkdir -p /opt/crvault\nsudo chown $USER:$USER /opt/crvault\ncd /opt/crvault && mkdir -p ssl"))
st.append(P("Transfer the distribution (from Windows PowerShell):",body))
st.append(CODE('scp -r "C:\\C&R\\*" name@&lt;server-IP&gt;:/opt/crvault/'))
st.append(P("3.3 Configure .env",h2))
st.append(CODE("cp .env.example .env\nnano .env\npython3 -c \"import secrets; print(secrets.token_hex(32))\"      # SECRET_KEY\npython3 -c \"import secrets; print(secrets.token_urlsafe(24))\"  # DB_PASSWORD, DB_APP_PASSWORD\nchmod 600 .env"))
st.append(WARN("Set real values for SECRET_KEY (64 hex characters), DB_PASSWORD, DB_APP_PASSWORD (different from DB_PASSWORD) and ADMIN_PASSWORD before the first run; the containers refuse to start with missing or placeholder values. Set HTTPS=true for any networked server."))
st.append(P("3.4 Open Firewall Port",h2))
st.append(CODE("sudo firewall-cmd --permanent --add-port=8000/tcp\nsudo firewall-cmd --reload"))
st.append(P("3.5 First Run",h2))
st.append(CODE("cd /opt/crvault\ndocker compose up -d --build"))
st.append(P("Access from any LAN machine at <b>https://&lt;server-IP&gt;:8000</b>, using your server's LAN IP address.",body))
st.append(P("3.6 SSL Certificate for Network Access",h2))
st.append(CODE("docker run --rm -v \"$(pwd)/ssl:/ssl\" alpine/openssl req -x509 \\\n  -newkey rsa:2048 -nodes -days 3650 \\\n  -keyout /ssl/localhost.key -out /ssl/localhost.crt \\\n  -subj \"/CN=&lt;server-IP&gt;\" \\\n  -addext \"subjectAltName=DNS:localhost,IP:127.0.0.1,IP:&lt;server-IP&gt;\"\ndocker compose down && docker compose up -d --build"))
st.append(P("3.7 Start Automatically on Boot",h2))
st.append(P("Two independent layers must both be in place for the app to come back after a reboot:",body))
st.append(B("<b>Docker starts on boot</b> \u2014 handled by <font name='Courier'>sudo systemctl enable docker</font> from section 3.1."))
st.append(B("<b>The containers restart</b> \u2014 handled by <font name='Courier'>restart: unless-stopped</font>, already set on both services in docker-compose.yml. Containers that were started once and not manually stopped come back automatically."))
st.append(P("No extra service file is needed. To test end to end:",body))
st.append(CODE("sudo reboot\n# wait ~1 minute, then from another machine:\n# open https://<server-ip>:8000"))
st.append(WARN("Because SECRET_KEY is mandatory, make sure .env is present and valid before rebooting, or the web container will loop on startup refusing to run."))
st.append(P("3.8 Migrating from Docker Desktop to Docker Engine",h2))
st.append(P("If you started on Docker Desktop and are moving to Engine for proper boot behavior, follow these steps. Docker Desktop and Engine use separate storage contexts, so data does not carry over automatically.",body))
for i,t in enumerate(["<b>Back up first (if you have real data)</b> \u2014 in the app: Settings \u2192 Backup & Restore \u2192 download a <b>Full Backup (.zip)</b>, while still on Docker Desktop. Your pgdata and uploads volumes live inside the Docker Desktop VM and are NOT visible to Engine.",
"<b>Stop and remove Docker Desktop:</b> <font name='Courier'>systemctl --user stop docker-desktop</font> then <font name='Courier'>sudo dnf remove -y docker-desktop</font>.",
"<b>Install Docker Engine</b> \u2014 section 3.1.",
"<b>Fix the leftover credential helper</b> \u2014 see the warning below.",
"<b>Select the default context:</b> <font name='Courier'>docker context use default</font> (confirm with <font name='Courier'>docker context ls</font>).",
"<b>Start fresh:</b> <font name='Courier'>cd /opt/crvault && docker compose up -d --build</font>.",
"<b>Restore</b> your backup: Settings \u2192 Backup & Restore \u2192 upload the .zip, type RESTORE."],1):
    st.append(P(f"{i}.&nbsp; {t}",bullet))
st.append(WARN("After removing Docker Desktop you may see: <font name='Courier'>error getting credentials \u2014 err: exec: \"docker-credential-desktop\": executable file not found</font>. Docker Desktop left a credential helper in <font name='Courier'>~/.docker/config.json</font>. Edit that file and remove the <font name='Courier'>\"credsStore\": \"desktop\"</font> line (keeping the JSON valid \u2014 watch trailing commas), or if the file has nothing else in it, replace its contents with <font name='Courier'>{}</font>. Then retry <font name='Courier'>docker compose up -d --build</font>. Public images such as postgres:16-alpine need no credentials."))
st.append(PageBreak())

# 4 First-time
st.append(P("4. First-Time Application Setup",h1)); st.append(HR())
st.append(P("These steps apply to both platforms after the first successful login.",body))
for i,t in enumerate(["<b>Log in</b> with ADMIN_USERNAME / ADMIN_PASSWORD from .env.",
"<b>Set up your profile</b> \u2014 Settings \u2192 Profile: name, C&amp;R license number and expiration, address, phone (these appear in report headers; the expiration drives the dashboard renewal reminder).",
"<b>Change your admin password</b> \u2014 Settings \u2192 Profile \u2192 Change Password.",
"<b>Database migrations</b> \u2014 applied automatically at startup (v1.6.1+): any missing tables and columns are created when the web container starts. The bundled <font name='Courier'>.sql</font> migration files are still included and are harmless to re-run manually (Settings \u2192 Backup & Restore \u2192 Apply SQL Patch).",
"<b>Import FFL Directory</b> \u2014 Settings \u2192 FFL Directory: upload the current ATF monthly CSV from atf.gov (see section 8 note on merge vs replace).",
"<b>Add FFL dealers</b> \u2014 use the Lookup button to auto-fill from the directory.",
"<b>Add your first firearm</b> \u2014 Firearms \u2192 Add Firearm.",
"<b>Test backup and restore</b> \u2014 Settings \u2192 Backup & Restore.",
"<b>Create additional users (optional)</b> \u2014 Settings \u2192 Users."],1):
    st.append(P(f"{i}.&nbsp; {t}",bullet))
st.append(PageBreak())

# 5 Upgrading
st.append(P("5. Upgrading",h1)); st.append(HR())
st.append(WARN("Always download a full backup (Settings \u2192 Backup & Restore) before upgrading."))
st.append(NOTE("<b>Saving backups to a drive or network share (v1.10.0+).</b> Mount it as a folder inside <font name='Courier'>backup-locations</font> (or set <font name='Courier'>CRVAULT_BACKUP_LOCATIONS</font> in .env to the folder that holds your mounts, e.g. /mnt, and run <font name='Courier'>docker compose up -d</font>). Give the app access with <font name='Courier'>sudo chown 10001 FOLDER</font>, or mount an SMB share with the option <font name='Courier'>uid=10001</font>. See section 9 for a NAS. Run <font name='Courier'>docker compose restart web</font>, then choose it under Settings \u2192 Backup & Restore. Mount it before Docker starts at boot; if it is mounted later, restart the web container again. Don't let two C&R Vault servers save to the same folder."))
st.append(NOTE("<b>Built-in backup storage (v1.9.0+).</b> By default this is a Docker volume. To use a folder on the server instead, set <font name='Courier'>CRVAULT_BACKUP_DIR</font> in .env to the full path of a host folder used for nothing else, then run <font name='Courier'>docker compose up -d</font>. The files contain personal data, so on Linux only root and the app can read them. Backups already in the volume are not moved; download any you need first."))
st.append(P("Copy the new files over the old ones, then rebuild:",body))
st.append(CODE("cd /opt/crvault      # or C:\\C&R on Windows\ndocker compose down\ndocker compose up -d --build"))
st.append(NOTE("Code and template changes always require <font name='Courier'>docker compose up -d --build</font> \u2014 a plain restart keeps running the old image, because the application code is built into the image rather than mounted. After rebuilding, hard-refresh the browser (Ctrl+Shift+R)."))
st.append(NOTE("<b>Automatic schema updates (v1.6.1+).</b> At startup the application creates any missing tables and adds any missing columns, so new releases no longer require applying a SQL migration before deploying. Updates are strictly additive: existing columns and data are never dropped, renamed, or changed. Startup logs report each column added, e.g. <font name='Courier'>[crvault] schema: added column users.license_expiration DATE</font> (view with <font name='Courier'>docker compose logs web</font>). Upgrading to exactly v1.6.0 is the exception: that release needs <font name='Courier'>crvault_add_user_license.sql</font> applied first, from the command line (section 8, Method B), or the web container will not start."))
st.append(NOTE("<b>Upgrading to v1.8.0 or later from an older version.</b> First add a <font name='Courier'>DB_APP_PASSWORD</font> line to .env: a new strong password, different from DB_PASSWORD (generate one with <font name='Courier'>python3 -c \"import secrets; print(secrets.token_urlsafe(24))\"</font>). Then rebuild as usual. On the first start, a one-time <font name='Courier'>db-init</font> step creates the app's own unprivileged database account and hands it the existing tables; the web container waits for it and won't start if it fails (<font name='Courier'>docker compose logs db-init</font> says why). Existing upload and backup volumes are handed to the app's unprivileged user automatically. Your data is not changed."))
st.append(P("6. Uninstalling",h1)); st.append(HR())
st.append(WARN("Download a full backup first \u2014 this is your only copy of the data."))
st.append(CODE("cd /opt/crvault      # or C:\\C&R\ndocker compose down -v\n# then delete the application folder"))
st.append(PageBreak())

# 7 File structure
st.append(P("7. File Structure Reference",h1)); st.append(HR())
st.append(mktable([["File / Directory","Description"],
["docker-compose.yml","Defines the db, db-init and web services (restart: unless-stopped) and the pgdata, uploads and backups volumes. Port: CRVAULT_PUBLISH in .env. Backups: CRVAULT_BACKUP_LOCATIONS, CRVAULT_BACKUP_DIR."],
["backup-locations/","Folders in here can be chosen as the place for automatic backups (v1.10.0+)."],
["docker-entrypoint.sh","Container start-up: prepares the data volumes and TLS files, then runs the app as the unprivileged crvault user (v1.8.0+)."],
["db/app-role.sql, db/init-app-role.sh","Run by db-init on every start: create/update the app's unprivileged database account and give it the app's tables (v1.8.0+)."],
["Dockerfile","Builds the web container image."],
["requirements.txt","Python dependencies. Changing it requires a rebuild."],
[".env","Your credentials (passwords, SECRET_KEY). Never commit."],
[".env.example","Template for .env. Safe to share."],
["VERSION",f"Current version ({VERSION})."],
["LICENSE / NOTICE","PolyForm Noncommercial 1.0.0 license, copyright, and third-party attributions."],
["CHANGELOG.md","Version history."],
["ssl/localhost.crt / .key","TLS certificate and key (you generate these). Mounted read-only into the container, not copied into the image (v1.7.2+)."],
[".dockerignore","Limits the image to the application code, requirements, and user manual, so .env, keys, and data files are never built in (v1.7.2+)."],
["app/main.py","FastAPI routes and startup logic."],
["app/models.py","Database models (firearms, FFLs, individuals, users, audit_log, license history tables)."],
["app/auth.py","JWT auth, password hashing, SECRET_KEY enforcement."],
["app/autobackup.py","Automatic daily backups: schedule, checks and clean-up (v1.9.0+)."],
["app/parties.py","Dealer and individual details as recorded for each transaction (v1.13.0+)."],
["app/reports.py","PDF generation (A&D, insurance, firearm summary)."],
["app/templates/","Jinja2 HTML templates."],
["app/static/","Static assets and uploaded files."],
["crvault_add_audit_log.sql","Migration: adds the audit_log table (v1.4.0+)."],
["crvault_add_ffl_history.sql","Migration: adds the ffl_license_history table (v1.5.0+)."],
["crvault_add_user_license.sql","Migration: adds users.license_expiration and user_license_history (v1.6.0+)."],
["app/database.py","Engine, sessions, and the automatic startup schema update (v1.6.1+)."],
["CR_Vault_User_Manual.pdf","User manual (also served via the in-app Help link)."]],[2.5*inch,4.0*inch]))
st.append(PageBreak())
st.append(P("8. Applying SQL Patches & Migrations",h1)); st.append(HR())
st.append(P("Schema changes are applied automatically at startup from v1.6.1, so SQL files are now mainly for data corrections, for installs older than v1.6.1, or for re-running a bundled migration by hand. Two methods:",body))
st.append(P("<b>Method A \u2014 Web UI (Recommended)</b>",h3))
for i,t in enumerate(["Settings \u2192 Backup & Restore \u2192 <b>Apply SQL Patch</b>",
"Select the .sql file","Type <font name='Courier'>PATCH</font> to confirm","Click <b>Apply Patch</b>"],1):
    st.append(P(f"{i}.&nbsp; {t}",bullet))
st.append(P("Runs with ON_ERROR_STOP=1. Schema-only migrations (such as the audit-log and FFL-history migrations) may report \"0 statements executed\" even on success, since the counter only tallies UPDATE/INSERT lines.",body))
st.append(P("<b>Method B \u2014 Command Line</b>",h3))
st.append(CODE("docker cp patch.sql crvault-db-1:/tmp/patch.sql\ndocker compose exec db psql -U crvault -d crvault -f /tmp/patch.sql"))
st.append(NOTE("Container names: crvault-db-1 and crvault-web-1 (run docker ps to confirm)."))
st.append(P("<b>FFL Directory import \u2014 merge vs replace</b>",h3))
st.append(P("When importing the ATF monthly CSV (Settings \u2192 FFL Directory), choose <b>Merge</b> (default) to add new dealers and update existing ones while keeping entries not in the file, or <b>Replace</b> to clear the directory first for a clean reload. Because a dealer's FFL number changes when they renew, repeated merges can accumulate superseded numbers over time; an occasional Replace import gives a clean slate.",body))

# 9 NAS
st.append(PageBreak())
st.append(P("9. Automatic Backups to a NAS (NFS or SMB)",h1)); st.append(HR())
st.append(P("The RHEL server mounts the share as a folder, and C&R Vault saves to that folder (v1.10.0+). The app never sees a NAS address or password. The steps use a QNAP NAS as the example; menu names vary between versions.",body))
st.append(B("<b>NFS (recommended)</b> \u2014 no password anywhere. The NAS trusts the server's IP address, so give the server a fixed one. The connection isn't encrypted: use it only on a network you trust."))
st.append(B("<b>SMB</b> \u2014 can encrypt the connection, but the server needs the password at every boot, so it is kept in a file only root can read."))
st.append(P("9.1 On the NAS",h2))
for i_,t_ in enumerate(["Create a shared folder used only for this, for example <b>crvault-backups</b>.",
"Create a user just for C&R Vault with read/write access to that folder and nothing else.",
"<b>NFS:</b> turn on the NFS service with NFSv4. In the folder's NFS host access, allow only the server's IP address, with read/write access. Choose to squash all users, and set the anonymous user to the one from step 2.",
"<b>SMB:</b> in the Microsoft networking settings, allow SMB 3."],1):
    st.append(P(f"{i_}. {t_}",bullet))
st.append(P("9.2 On the server",h2))
st.append(P("Install the client and create the mount folder. The last two commands let only the app (user 10001) and root in; with NFS, any account on the server could otherwise read the backups:",body))
st.append(CODE("sudo dnf install nfs-utils        # for SMB: cifs-utils\nsudo mkdir -p /mnt/crvault/qnap\nsudo chown 10001 /mnt/crvault\nsudo chmod 700 /mnt/crvault"))
st.append(P("Add <b>one</b> of these to <font name='Courier'>/etc/fstab</font>, as a single line, with your NAS's address:",body))
st.append(P("<b>NFS:</b> <font name='Courier'>NAS_IP:/crvault-backups /mnt/crvault/qnap nfs vers=4.1,soft,timeo=100,retrans=3, nosuid,nodev,noexec,_netdev,nofail 0 0</font>",body))
st.append(P("<b>SMB:</b> <font name='Courier'>//NAS_IP/crvault-backups /mnt/crvault/qnap cifs credentials=/etc/crvault-qnap.cred,uid=10001,gid=10001, file_mode=0600,dir_mode=0700,vers=3.1.1,seal, nosuid,nodev,noexec,_netdev,nofail 0 0</font>",body))
st.append(WARN("The options are one word: leave out the spaces shown after the commas."))
st.append(P("SMB only: put the NAS user's name and password in a file that only root can read. Create it with <font name='Courier'>sudo install -m 600 /dev/null /etc/crvault-qnap.cred</font>, then edit it with <font name='Courier'>sudo vi /etc/crvault-qnap.cred</font>:",body))
st.append(CODE("username=NAS_USER\npassword=NAS_PASSWORD"))
st.append(P("Make Docker wait for the share at boot. It still starts if the NAS is off:",body))
st.append(CODE("sudo mkdir -p /etc/systemd/system/docker.service.d\nprintf '[Unit]\\nWants=mnt-crvault-qnap.mount\\nAfter=mnt-crvault-qnap.mount\\n' | \\\n  sudo tee /etc/systemd/system/docker.service.d/crvault-nas.conf"))
st.append(P("Mount it and check that it is listed:",body))
st.append(CODE("sudo systemctl daemon-reload\nsudo mount /mnt/crvault/qnap\nfindmnt /mnt/crvault/qnap"))
st.append(P("9.3 In C&R Vault",h2))
for i_,t_ in enumerate(["Add <font name='Courier'>CRVAULT_BACKUP_LOCATIONS=/mnt/crvault</font> to .env, then run <font name='Courier'>docker compose up -d</font>.",
"Under Settings \u2192 Backup & Restore \u2192 Automatic Backups, set <b>Save to</b> to <b>qnap (separate drive or share)</b> and save. The first backup starts within about a minute.",
"Download one backup from the list to confirm that it works."],1):
    st.append(P(f"{i_}. {t_}",bullet))
st.append(NOTE("If it shows as <i>not writable</i>, check the NAS user's rights. If it shows as <i>same disk as built-in storage</i>, the share isn't mounted: don't choose it, mount it and run <font name='Courier'>docker compose restart web</font>. For SMB on a NAS that can't do encryption, remove <font name='Courier'>seal</font>."))
st.append(NOTE("Backups contain personal data and are not encrypted on the NAS. They follow the shared folder's permissions, so everyone with access to it can open them: limit who that is, or use an encrypted shared folder. Don't rename or delete anything in <font name='Courier'>crvault_files</font>; the backups need it."))

st.append(P(f"C&amp;R Vault Setup Guide \u2014 Version {VERSION} \u2014 {YEAR}  |  Copyright {YEAR} dincognito5  |  PolyForm Noncommercial License 1.0.0",footer_s))
doc.build(st,onFirstPage=on_page,onLaterPages=on_page)
with open((ROOT / 'CR_Vault_Setup_Guide.pdf'),'wb') as f:
    f.write(buf.getvalue())
print(f"Setup Guide: {len(buf.getvalue()):,} bytes")
