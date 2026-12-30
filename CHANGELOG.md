# Changelog

All notable changes to C&R Vault are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/),
and this project adheres to [Semantic Versioning](https://semver.org/).

---

## [1.13.0] - 2026-12-30

### Added
- **The A&D record keeps each dealer's and person's details as they were.**
  Their name, address, license number, date of birth and ID are now copied
  when a transaction is recorded, and the A&D record, the firearm's page and
  its PDF summary show that copy. Before, editing a dealer or person also
  changed every past entry with them.
- When editing a dealer or person: "I'm correcting a mistake" also corrects
  past transactions that hold the mistaken value. Details that were missing
  are filled in without it.
- "Correct the recorded details" on a firearm's page changes one transaction.
  All of these changes are recorded in the audit log.

### Migration
- None by hand. New columns are added at startup, and existing transactions
  get a copy of the details on file at that moment. **Check the entries of
  anyone who moved, renewed or changed their name since the transaction**,
  and correct them on the firearm's page.

## [1.12.0] - 2026-12-30

### Added
- **Old and new values in the audit log.** Editing a firearm, dealer,
  individual or your profile now records each changed value, old -> new.
  This can include personal details such as birth dates and ID numbers. Only
  admins can open the log, but these values stay in it, and in backups, after
  the record itself is deleted. Passwords are never recorded.
- The audit log now also records files added to dealers and individuals,
  deleted files, changed file descriptions, a changed main photo, FFL
  directory imports, and a user's previous role.

### Changed
- Adding files to a firearm is recorded as "upload" with the file names,
  instead of as an edit. Nothing is recorded if no file was accepted.

### Fixed
- Wide tables, such as the firearms list and the audit log, could stretch
  the whole page past the edge of the screen. They now scroll on their own.

### Migration
- None. Entries made before this version keep their shorter text.

## [1.11.0] - 2026-12-30

### Added
- **Delete automatic backups** from Settings -> Backup & Restore: tick them
  and click Delete Selected. Photos and documents that another backup needs
  are kept, and so is at least one backup. Admins only, and recorded in the
  audit log.

### Fixed
- If a network share dropped out while old backups were being cleaned up,
  the stored photos and documents could be mistaken for unused and removed.

### Migration
- None.

## [1.10.1] - 2026-12-30

### Fixed
- Backups saved to a drive or network share could be opened only by the app,
  even by people with full access to the share. They now follow the
  permissions of the folder they are in. Files written by 1.10.0 are
  corrected by the next backup. Built-in storage stays private to the app.
- A new backup file was made even if nothing had changed. Now none is made
  until a record, a file or the audit log changes. Entries about backups
  themselves don't count.

### Migration
- None.

## [1.10.0] - 2026-12-30

### Added
- **Choose where automatic backups are saved**: the built-in storage, or any
  drive, network share or folder connected in `backup-locations` on the
  server (`CRVAULT_BACKUP_LOCATIONS` in `.env` sets a different folder). If a
  drive is unplugged, the backup fails with a warning instead of quietly
  filling the server's own disk. The Setup Guide has steps for a NAS.
- **Choose how often**: every 1, 6, 12 or 24 hours.
- **Incremental backups**: each photo and document is stored once and shared
  between backups, so after the first backup only new files are copied. Every
  backup still restores on its own.
- Restore an automatic backup directly from the list. Downloading one still
  gives a complete `.zip`.

### Changed
- "Backups to keep" is now "Days to keep": every backup from the last 24
  hours, then the last one of each day. Existing settings carry over.
- The stored files are re-read once a week. A damaged copy is replaced from
  the original and reported.

### Migration
- None. Backups made by 1.9.0 stay in the list and can still be used.

## [1.9.0] - 2026-12-30

### Added
- **Automatic daily backups**, on by default: database and uploaded files,
  every day at 07:00 server time (UTC unless changed), keeping the newest 14.
  Change the time, number and contents, back up now, or download a backup
  under Settings -> Backup & Restore. A backup missed while the server was
  off is made after it starts.
- Admins see a warning on the dashboard if an automatic backup fails or none
  has succeeded for two days. Failures are also in the audit log.
- `CRVAULT_BACKUP_DIR` in `.env` (optional) stores the backups in a folder on
  the host instead of a Docker volume, so they are easy to copy elsewhere.

### Notes
- Each backup is checked before older ones are removed. A failed backup never
  removes an old one, and a backup is skipped if it would leave less than
  1 GB of disk space free.
- Automatic backups are stored on the same server, so keep copying one to
  another device regularly.

### Security
- The backup folder, including the snapshots made before each restore, can
  now be read only by the app and root.

### Migration
- None. The first automatic backup starts about a minute after the update.

## [1.8.5] - 2026-12-30

### Added
- The A&D record has two new columns, **Date of Birth** and **ID**, which
  27 CFR 478.125(f) requires when a collector transfers a firearm to a person
  without a license. For a linked individual they come from the date of birth
  and driver's license on their record. They stay blank for dealers.
- The firearm form has a date of birth field for an "Other" recipient, and an
  identification field for "Other" and individual recipients. Use it for a
  passport or any other ID.
- The firearm page shows both, or "Not recorded" if one is missing. **Check
  firearms you have transferred to people without a license.**

### Changed
- The A&D record PDF can now contain dates of birth and driver's license
  numbers. Store and share it with care. The shareable list never includes
  them.

### Fixed
- The User Manual cited the dealers' paragraph, 478.125(e), and gave an
  incorrect list of what a collector must record for a disposition.

### Migration
- None needed. Two columns are added to the `firearms` table automatically at
  startup.

---

## [1.8.4] - 2026-12-30

### Added
- Address fields on the firearm form for an "Other" source or recipient.
- The firearm page shows the recipient's address.

### Fixed
- **The address columns of the A&D record were blank** for firearms entered
  through the app, even when the linked dealer or individual had an address
  on file. The record now prints that address. Existing firearms are covered
  too, with no changes to them. **Create a new A&D record and look for blank
  addresses**: add missing ones to the dealer or individual, or edit the
  firearm if the source or recipient is "Other".

---

## [1.8.3] - 2026-12-30

### Fixed
- Add Firearm ignored the Disposition section, so a firearm entered as
  already disposed was saved as still in the collection. Last Valued Date was
  ignored too. Add and Edit now save through the same code. **Check firearms
  that were added with a disposition in earlier versions**: if they still
  show as active, edit them and enter the disposition again.
- Add Firearm asks for Date Disposed when other disposition details are
  filled in, instead of saving the firearm as active.
- Editing a firearm erased its stored "acquired from" and "disposed to"
  addresses, which the form doesn't show. They are now kept unless the person
  or dealer changes.
- A missing manufacturer, model, serial number or caliber is reported on the
  form.

---

## [1.8.2] - 2026-12-30

### Security
- The shareable list CSV no longer lets a spreadsheet run a cell as a
  formula. Text starting with `=`, `+`, `-` or `@` gets a leading apostrophe.

### Changed
- Add Firearm suggests the number after the highest item number in use.
  Before, it was based on the internal record id and could suggest a number
  that was already taken.

### Fixed
- Saving a firearm with an item number that is already in use, or an FFL with
  a license number that is already on file, showed a server error. The form
  now comes back with a message and keeps the entries. The same applies to
  item numbers over 20 characters.
- Invalid dates on the firearm, FFL and individual forms no longer cause a
  server error. On the firearm form, an invalid disposal, tax stamp or
  valuation date was silently dropped, and an invalid disposal date marked a
  disposed firearm as active again. The form now reports the date and changes
  nothing.
- Attachments with accented or other non-Latin file names can be opened, and
  so can the summary PDF of a firearm with such a maker or model.

---

## [1.8.1] - 2026-12-14

### Changed
- Setup Guide examples use placeholders (`name@<server-IP>`,
  `https://<server-IP>:8000`) instead of a specific LAN address and login.
  The Windows LAN-access steps now point to the certificate command in
  section 3.6.

### Fixed
- The Setup Guide and User Manual showed "C&R;" (with a stray semicolon) in
  14 places, including Windows paths such as `C:\C&R;\ssl` that would fail
  if copied. The PDF scripts now escape a bare `&` themselves.

---

## [1.8.0] - 2026-12-01

### Upgrading (read first)
1. Download a Full Backup (Settings -> Backup & Restore).
2. **Add `DB_APP_PASSWORD` to `.env`**: a new strong password, at least 16
   characters, different from `DB_PASSWORD`:
   `python3 -c "import secrets; print(secrets.token_urlsafe(24))"`.
   Without it, `docker compose` stops with "required variable
   DB_APP_PASSWORD is missing a value".
3. `git pull` (or copy the new files), then `docker compose up -d --build`.
   On first start, the new `db-init` step creates the app's database account
   and hands it the existing tables, and the web container hands the
   existing data volumes to its unprivileged user. Your data is not changed.
   If the web app doesn't come up, `docker compose logs db-init` says why.
4. `docker image prune` to remove the previous image.

Existing sessions stay signed in. Scripts that POST to C&R Vault must now
send an `Origin` header matching the server address (browsers always do).

### Security
- **Dependencies updated.** pip-audit reported 138 known vulnerabilities in
  the pinned packages; there are now none. FastAPI 0.165 / Starlette 1.10,
  Jinja2 3.1.6, python-multipart 0.0.34, Pillow 13.0, WeasyPrint 70.0,
  python-dotenv 1.2.4, Uvicorn 0.55, SQLAlchemy 2.0.58, psycopg2 2.9.13,
  bcrypt 4.3.0; pip is upgraded in the image. python-jose (and its ecdsa and
  pyasn1 dependencies) was replaced by PyJWT. Unused alembic, aiofiles and
  httpx were removed.
- **The app no longer has database superuser rights.** It connects as a new
  role, `crvault_app`, with no superuser, create-database or create-role
  rights, which owns the app's tables. The superuser password is given only
  to the database containers. Before, a compromised web app could have used
  superuser-only features (such as `COPY ... TO PROGRAM`) to run commands in
  the database container.
- **The app runs as an unprivileged user** (`crvault`, UID 10001) inside its
  container instead of root. A new entrypoint prepares the data volumes and
  TLS files as root, then drops privileges.
- **Cross-site request protection.** Every state-changing request must come
  from a C&R Vault page (checked via the `Origin`/`Referer` header). This
  closes the gap left by SameSite cookies, under which other services on the
  same host or LAN address count as the same site.
- **Sessions can be revoked.** Changing your password signs you out on every
  other browser and device, and the profile page has a new "Sign out other
  sessions" button. An admin password reset or role change signs that user
  out everywhere. Logging out on one device still leaves your others signed
  in.
- **Changing your password requires your current password.** A refused
  attempt saves nothing and is recorded in the audit log.
- **Placeholder secrets are refused.** The `SECRET_KEY` check missed the
  placeholder actually shipped in `.env.example`; every documented
  placeholder is now rejected. The first admin account is not created from a
  missing or placeholder `ADMIN_PASSWORD`, and the log warns about any
  account still using a well-known default password.

### Changed
- **Restores are safe to try.** Before every restore the current database is
  saved automatically (the newest five are kept and can be downloaded from
  the Backup page). The backup runs as one transaction, so a file with any
  error changes nothing. Audit entries newer than the backup are carried
  over, and the result is shown on the Backup page and in the audit log.
  A full restore extracts files only after the database restore succeeds.
  Previously restores ignored errors, so a bad file could leave the database
  half-restored.
- SQL patches also run as one transaction: a failing patch changes nothing.
- Backup and snapshot downloads are recorded in the audit log.
- New `backups` Docker volume for the automatic pre-restore snapshots.

### Fixed
- **Restores of the app's own backups would have failed under the new safe
  restore.** The image's pg_dump (17, from Debian) wrote a setting the
  PostgreSQL 16 server rejects; the old restore ignored the error. The image
  now installs the PostgreSQL 16 client tools to match the server, and
  restoring backups made before 1.8.0 skips that line (and the superuser
  `OWNER TO` lines, so the app role ends up owning the restored tables).
- The Backup page's notes said you would be sent to the login page after a
  restore, and that a failed SQL patch was rolled back (it wasn't, before).

---

## [1.7.6] - 2026-11-30

### Security
- **Uvicorn no longer interprets proxy headers.** By default Uvicorn trusts
  `X-Forwarded-For` on connections from `127.0.0.1` and rewrites the client
  address before the app sees it. Normal traffic (arriving through Docker's
  port mapping) was not affected, but anything connecting from inside the
  container could choose the IP recorded in the audit log and used for the
  login lockout. Found while testing 1.7.4 on a live instance. The container
  now starts Uvicorn with `--no-proxy-headers`, so the app's
  `TRUSTED_PROXIES` check is the only place proxy headers are honored.

---

## [1.7.5] - 2026-11-30

### Added
- **Configurable published address and port.** The new `CRVAULT_PUBLISH`
  setting in `.env` controls where the web interface is published on the
  host. The default (`8000`, all interfaces) is unchanged. A second instance
  on the same server, such as a dev/test copy, can use e.g.
  `CRVAULT_PUBLISH=127.0.0.1:8001` so it neither clashes with production nor
  is reachable from the network.

---

## [1.7.4] - 2026-11-30

### Security
- **Full-backup restore could write files anywhere in the container.**
  Entries in an uploaded backup zip were extracted without checking their
  paths, so a crafted zip (`uploads/../app/main.py`, absolute paths) could
  overwrite application code. Every entry is now confined to the upload
  directory; unsafe entries are skipped and logged.
- **PDF reports could be made to embed server files.** Record text was
  inserted into the report HTML unescaped, and WeasyPrint follows `file://`
  and `http(s)://` references by default. Text such as a `<link
  rel="attachment" href="file:///proc/self/environ">` in a notes field could
  embed the container's environment (including `SECRET_KEY` and passwords)
  in the next A&D, insurance or firearm-summary PDF. All values are now
  HTML-escaped, and the PDF renderer only accepts embedded `data:` images.
- **Stored cross-site scripting.** Delete-confirmation prompts placed record
  names inside inline JavaScript, where a name containing `');` could run
  script when Delete was clicked. The prompt text now comes from an escaped
  `data-confirm` attribute. Listing / reference URLs only accept `http(s)`
  links (a bare `www.` address gets `https://`); other schemes such as
  `javascript:` are discarded on save and never rendered as links.
- **Login lockout could be bypassed.** The client IP was taken from the
  `X-Forwarded-For` header whenever present, so changing the header on each
  attempt avoided the lockout and also put fake IPs in the audit log. The
  header is now ignored unless the connection comes from an address listed in
  the new `TRUSTED_PROXIES` setting (empty by default; only needed behind a
  reverse proxy).
- The attachment delete route now uses the same upload-path check as the
  other file operations.

### Changed
- **Deleting firearms, FFLs and individuals is admin-only.** The Delete
  button is hidden for write and read users, and the server rejects their
  requests. Recording a disposition remains the normal way to retire a
  firearm; deleting is for entries made by mistake or during testing.

### Fixed
- The A&D record and insurance report listed item numbers in text order
  (1, 10, 100, 2). They now sort numerically, like the firearms list.

### Added
- Automated tests (`tests/`) for these fixes: run `pytest` after
  `pip install -r requirements-dev.txt`. They need no database server or
  WeasyPrint.
- `.gitattributes` keeps LF line endings on every OS.

---

## [1.7.3] - 2026-11-30

### Changed
- **License changed from CC BY-NC-SA 4.0 to the PolyForm Noncommercial
  License 1.0.0.** Creative Commons advises against using its licenses for
  software. PolyForm Noncommercial was written for software, keeps the same
  intent (free for noncommercial use, sharing and modification; no commercial
  use), and adds a patent license. Unlike CC BY-NC-SA, it has no share-alike
  requirement.
  - `LICENSE` now contains the full license text. It previously held only a
    summary and a link.
  - Copyright is now attributed to `dincognito5`; it previously named no
    holder.
  - Source file headers, `NOTICE`, and the README license section are updated.
- Copies distributed before this release remain available under CC BY-NC-SA
  4.0 to the people who received them.
- **Setup Guide and User Manual regenerated** with the new license and
  version. The Setup Guide's file reference now covers `.dockerignore` and the
  read-only `ssl/` mount from 1.7.2.

### Added
- **PDF build scripts in `docs/`** (`gen_setup.py`, `gen_manual.py`). They
  were recovered from the original development history, where they were never
  saved. Before regenerating, they were checked to reproduce the 1.7.0 PDFs
  with identical text. They now read the version from `VERSION` and write
  the PDFs to the project root. Run `python docs/gen_setup.py` and
  `python docs/gen_manual.py` (requires `reportlab`).

### Fixed
- Long table cells in the Setup Guide ran past the right margin, some almost
  off the page (OS support table and file reference). Table cells now wrap in
  both PDFs.

---

## [1.7.2] - 2026-11-30

### Security
- **Secrets and data are no longer baked into the Docker image.** The
  Dockerfile's `COPY . .` used to copy the whole project folder into the web
  image, including `.env` (database password, `SECRET_KEY`, admin password),
  the SSL private key, and any inventory SQL, backups or CSVs left in the
  folder. A new `.dockerignore` excludes everything by default and lets in
  only `app/`, `requirements.txt` and the user manual.

### Changed
- **The SSL certificate is now mounted instead of copied.** `docker-compose.yml`
  mounts `./ssl` read-only at `/app/ssl`. Keep `localhost.crt` and
  `localhost.key` in the `ssl/` folder as before; no other change is needed.
  If the folder has no certificate, the app serves plain HTTP, as before.

### Upgrading
- Before rebuilding, confirm that `ssl/localhost.crt` and `ssl/localhost.key`
  exist in the project folder on the server. Then run
  `docker compose up -d --build`.
- Older images still contain the copied secrets. After upgrading, remove them
  with `docker image prune`. If an older image was ever copied, pushed or
  shared, treat the secrets in it as exposed:
  - Change `SECRET_KEY` in `.env`. This signs everyone out.
  - Change the admin password in the app (Settings -> Profile).
    `ADMIN_PASSWORD` in `.env` only applies when the first admin is created.
  - To change the database password, run
    `docker compose exec db psql -U crvault -c "ALTER USER crvault PASSWORD '...';"`
    first, then set the same value as `DB_PASSWORD` in `.env`. Postgres only
    reads `.env` when the database is first created, so changing `.env` alone
    locks the app out of its database.

---

## [1.7.1] - 2026-11-30

### Security
- **`.gitignore` now keeps inventory data out of source control.** Added
  exclusions for all `.sql` files (data-correction scripts and database dumps
  hold real inventory data), backup and release zips, CSV/spreadsheet files
  (ATF FFL directory, collection-list exports, imports), legacy SQLite
  databases, any `.env.*` variant, everything in `ssl/` except its README, and
  files in `app/static/uploads/`. The `crvault_add_*.sql` schema migrations are
  also kept out of the repository and ship in release zips only.
- Local development files (Claude Code notes, virtualenvs, test caches,
  `docker-compose.override.yml`, logs) are ignored as well.

### Fixed
- README showed version 1.1.0 and referred to Rocky Linux; it now shows the
  current version and says RHEL.
- The 1.4.4 changelog entry contained literal `—` escape text instead of
  dashes.

---

## [1.7.0] - 2026-11-12

### Added
- **Shareable Collection List** (Reports page). Downloads a list of firearms
  for sharing with other collectors, as CSV (opens in Excel) or plain text.
  Always includes manufacturer, model, type, and caliber; optional extras are
  country, year, action, barrel length, condition, C&R flag, NFA flag, and item
  number (country and year are pre-selected). Active only by default, with an
  option to include disposed firearms. Sorted by manufacturer and model.
  - Built from a fixed allow-list of fields: serial numbers, values, prices,
    acquisition/disposition details, dates, storage location, notes, and NFA
    tax/trust details can never appear in the output, whatever the request asks
    for.
  - Each download is recorded in the audit log (action `export`) with the format,
    item count, and columns included.

---

## [1.6.1] - 2026-10-22

### Added
- **Automatic schema updates at startup.** In addition to creating missing
  tables, the application now adds any columns that the code expects but the
  database lacks, using `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`. New releases
  that add columns no longer require applying a SQL migration before deploying,
  and skipping one can no longer prevent the web server from starting. Each
  added column is reported in the startup log (`[crvault] schema: added column
  ...`).
  - Strictly additive: existing columns and data are never dropped, renamed, or
    retyped. Added columns are nullable; foreign keys and indexes on added
    columns are not created automatically (a release needing them still ships a
    SQL migration).

### Fixed
- Upgrading to 1.6.0 without first applying `crvault_add_user_license.sql`
  stopped the web server from starting (the startup user check failed on the
  missing `users.license_expiration` column). 1.6.1 adds the column
  automatically.

### Changed
- Setup Guide and User Manual updated: migrations are described as automatic,
  and the bundled `.sql` files as optional and safe to re-run.

---

## [1.6.0] - 2026-10-22

### Added
- **Own-license expiration and renewal history.** The profile page has a new
  License Expiration field. When your C&R / FFL license number or expiration
  changes, the previous values are recorded automatically in a new
  `user_license_history` table and listed in a "License History" section on the
  profile page. A first-time entry is not treated as a renewal.
- **Dashboard license reminder.** When your license expires within 90 days, a
  warning banner appears on the dashboard; once expired, it turns red. The banner
  links to the profile page for updating the license after renewal.
- **Profile changes are now audited.** Saving the profile writes an audit entry
  noting license number and expiration changes (old -> new). Password changes are
  logged as "password changed" with no password data recorded. Previously profile
  saves were not audited at all.

### Migration
- Apply `crvault_add_user_license.sql` **before** deploying v1.6.0 code. It adds
  the `users.license_expiration` column; the new code reads that column on login,
  so running the new code without the migration prevents logging in.

---

## [1.5.1] - 2026-10-22

### Fixed
- **Applying a SQL patch via the web UI reported "name 'db' is not defined".**
  The patch route logged an audit entry on success but its signature was missing
  the database dependency, raising a NameError after the SQL had already run. The
  patch's SQL executed and committed regardless (it runs through psql in a
  separate process), so affected migrations were in fact applied despite the error
  message; this fix makes the route report success correctly and record the audit
  entry. Added the missing `db` dependency.

---

## [1.5.0] - 2026-10-18

### Added
- **FFL license renewal tracking.** When an FFL dealer's license number or
  expiration date changes on edit, the previous number and expiration are
  recorded automatically in a new `ffl_license_history` table. The FFL detail
  page shows a "License Renewal History" section listing the full chain of prior
  license numbers with the dates they were recorded. Requires the
  `crvault_add_ffl_history.sql` migration.
- **FFL directory merge import.** The ATF directory import now offers two modes:
  **Merge** (default) adds new dealers and updates existing ones by FFL number
  while keeping entries not present in the uploaded file, and **Replace** clears
  the directory first for a clean monthly refresh. Previously every import
  wiped and reloaded the whole directory.

### Changed
- The directory import now reports added/updated/skipped counts (merge) or
  imported/skipped counts (replace).

### Migration
- Apply `crvault_add_ffl_history.sql` (Settings -> Backup & Restore -> Apply SQL
  Patch) before using renewal tracking. Safe to run more than once.

---

## [1.4.4] - 2026-10-18

### Added
- **"Disposed Only" firearms view.** The firearms list's disposition control is
  now a three-way Status dropdown — Active Only (default), Disposed Only, and
  All (incl. Disposed) — replacing the previous Show Disposed checkbox. This
  makes it possible to view disposed firearms on their own.
- **Clickable dashboard stat cards.** The Active Firearms, C&R Items, NFA Items,
  and Disposed cards on the dashboard are now links that open the firearms list
  pre-filtered to match the card (e.g. clicking Disposed opens the list showing
  only disposed firearms).

### Changed
- The firearms list `show_disposed=true/false` query parameter was replaced by
  `disposition=active|disposed|all`. Old bookmarks using `show_disposed` fall
  back to the default Active Only view.

---

## [1.4.3] - 2026-06-09

### Fixed
- **Deleting a firearm returned HTTP 500.** The delete route called the audit
  logger with a request reference that was never declared as a parameter,
  raising a NameError at runtime. The delete failed before committing, so no
  records were partially removed. Added the missing parameter. This bug was
  present since 1.4.0 and only affected firearm deletion.

### Added
- **Audit coverage for FFL and Individual records.** Creating, editing, and
  deleting FFL dealers and individuals is now recorded in the audit log, matching
  the existing coverage for firearms and users. Previously these actions were not
  logged.

---

## [1.4.2] - 2026-06-09

### Added
- **Audit log filtering.** The Audit Log page now has a date-range filter
  (from / to, inclusive) and a row-limit selector (100 / 500 / 1000 / All) in
  addition to the existing action-type filter. All filters combine.

### Changed
- **Mobile polish.** On phones (≤480px), detail-page action buttons
  (PDF Summary, Edit, Delete, Back) collapse to icon-only to stop them wrapping
  awkwardly, and detail pages drop to a single readable column (including the
  NFA and disposition sections). The ≤380px breakpoint now also tightens stat
  cards and shrinks firearm-card thumbnails.
- Standardized the Edit / Delete / Back icons on the FFL and Individual detail
  pages to match the firearm detail page (replacing literal emoji with
  consistent glyphs).

---

## [1.4.1] - 2026-06-09

### Changed
- **Mobile firearms list.** On screens 768px and narrower, the firearms table
  is replaced by a stacked card layout — each firearm shows its photo, item
  number, manufacturer/model, serial, type, caliber, status/NFA/C&R badges, and
  price, with the whole card tappable. Eliminates horizontal scrolling on phones.
  Tablet and desktop continue to show the full sortable table with the
  column-visibility toggle.

### Fixed
- Removed a duplicate `id="firearms-table"` attribute on the firearms list table
  (invalid HTML, no functional effect).

---

## [1.4.0] - 2026-06-09

### Added
- **Audit log.** A new `audit_log` table records logins, failed login attempts,
  and create / update / delete actions on firearms, FFLs, individuals, and users,
  plus admin actions (database restore, SQL patch). Viewable at
  Settings → Audit Log (admin only) with an action-type filter, newest first.
  Entries are append-only and included in database backups. Apply
  `crvault_add_audit_log.sql` to create the table on existing installs.
- **Magic-byte upload validation.** Uploaded files are now validated by their
  actual content signature (JPEG, PNG, GIF, WebP, PDF, DOC/DOCX, plain text)
  rather than trusting the client-supplied MIME type, closing a file-type
  spoofing gap.
- **Security headers** on all responses via middleware: `X-Frame-Options: DENY`,
  `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`, and a
  Content-Security-Policy restricting sources to self.

### Changed
- Version bumped to 1.4.0.

---

## [1.3.0] - 2026-06-09

### Security
- **Removed the Docker socket mount** (`/var/run/docker.sock`) from the web
  container in `docker-compose.yml`. This mount granted the container
  host-root-equivalent privileges and was unused — backups shell out to
  `pg_dump`/`psql` directly. This was the single highest-risk finding in the
  security review.
- **`SECRET_KEY` is now mandatory.** The application refuses to start if the
  key is missing, still set to the insecure placeholder, or shorter than 32
  characters, instead of silently falling back to a publicly known default.
- **Bumped `python-jose` from 3.3.0 to 3.4.0**, closing CVE-2024-33663
  (algorithm confusion) and CVE-2024-33664 (JWE decompression DoS).
- **Added login brute-force protection.** Five failed attempts from an IP
  within a 15-minute window triggers a 15-minute lockout (HTTP 429). Honors
  `X-Forwarded-For` for correct client IPs behind a proxy. Failed logins now
  correctly return HTTP 401.
- Removed the unused `docker==7.1.0` dependency.

### Changed
- Version bumped to 1.3.0.
- Added this changelog.

---

## [1.2.0] - 2026-05-21

### Added
- **FFL Directory** — import the ATF monthly FFL bulk file (auto-detects both
  the current CSV format and the legacy fixed-width TXT format), storing ~80,000
  dealer records locally for lookup.
- **FFL auto-lookup** — a Lookup button on the FFL add/edit form fills in dealer
  name, address, phone, license type, and decoded expiration date from the local
  directory, with a warning before overwriting existing field values.
- **Per-firearm PDF summary** — a button on each firearm detail page generates a
  full PDF with all fields, condition notes, valuation, NFA/C&R details, and an
  embedded photo gallery.
- **Column visibility toggle** on the firearms list with All/None controls;
  preferences persist in the browser.
- **Collection value toggle** on the dashboard — switch between acquired and
  estimated totals; blurred by default and revealed on click.
- **Associated Firearms tables** on FFL and Individual detail pages, listing all
  firearms acquired from or disposed to that party.
- **SQL Patch tool** under Settings → Backup & Restore for applying targeted
  `.sql` updates without a full restore (admin-only, `ON_ERROR_STOP=1`).
- **Help / Manual link** in the sidebar that opens the user manual PDF.
- **Mobile layout** — hamburger menu, slide-in sidebar drawer, responsive
  breakpoints at 380px / 768px / 1024px.
- **Vault-door logo** (inline SVG) in the sidebar replacing the text wordmark.
- **CC BY-NC-SA 4.0 license** with LICENSE, NOTICE, and README files plus
  source-file license headers.

### Changed
- **Numeric sort for item numbers** — the firearms list now sorts `item_number`
  numerically (1, 2, ... 89, 90) rather than lexicographically (1, 10, 11, 2).
- Setup Guide and User Manual regenerated for 1.2.0 with redesigned title pages
  and split Local/Remote install sections for both Windows and RHEL.
- WeasyPrint pinned to 60.0 with pydyf 0.8.0 to avoid a PDF rendering
  incompatibility in newer releases.

### Fixed
- Non-ASCII characters (em dashes, ✕, bullets) in JavaScript blocks that
  silently broke all searchable dropdowns — all script blocks are now ASCII-only.
- A quote character inside a caliber list entry (`.410 Bore (2.5")`) that broke
  the dropdown script with a syntax error.
- FFL lookup fields not populating because the form fields used `name`
  attributes but the script queried by `id`.
- Associated-firearms query accidentally dropped from the FFL detail route.

### Data
- Migrated the full collection from the legacy SQLite database, added 37 missing
  firearms from the master spreadsheet, and renumbered all items 1–104 to match
  spreadsheet order (using a constraint-drop/re-add two-pass renumber).
- Two full valuation passes against 2025–2026 market data, condition-adjusted
  and numbers-matching aware.

---

## [1.1.0] - 2026-05-20

### Added
- **Backup & Restore** — database-only (`.sql`) and full (`.zip`) backups via
  `pg_dump`; restore runs in a background thread with proper engine disposal.
- **FFL directory import** (initial TXT-format version).
- **Resizable sidebar** with drag handle and persisted width.
- **Resizable columns** on the firearms list with double-click-to-reset.
- **Per-page selector** (25 / 50 / 100 / All) on the firearms list.
- **Searchable dropdowns** for caliber (300+ entries), action, finish, stock,
  and country, with clear buttons and free-text fallback.
- **Self-signed SSL** support with `HTTPS` toggle and conditional secure cookie.

### Changed
- Secrets moved out of `docker-compose.yml` into a `.env` file.
- All Python source fully docstringed and commented.

### Fixed
- Acquisition-source switching no longer disables unrelated dropdowns.
- `item_number` unique-constraint conflicts during restore resolved with a
  constraint drop/re-add around renumbering.

---

## [1.0.0] - 2026-05-17

### Added
- Initial release of C&R Vault — self-hosted firearms inventory for C&R FFL
  holders.
- Firearms inventory with full ATF A&D bound-book fields (27 CFR 478.125).
- FFL dealer and Individual contact records with associated firearms.
- Photo and document attachments per record, with primary-image selection.
- PDF reports: ATF A&D bound book and insurance valuation report.
- Multi-user authentication (JWT in HttpOnly cookies, bcrypt password hashing).
- Role-based access control: admin, write, and read roles.
- NFA item tracking (transfer type, tax stamp, trust) and C&R eligibility flags.
- Dark and light mode.
- Docker Compose deployment (FastAPI + PostgreSQL 16).
- Setup Guide and User Manual PDFs.

[1.7.0]: #170---2026-11-12
[1.6.1]: #161---2026-10-22
[1.6.0]: #160---2026-10-22
[1.5.1]: #151---2026-10-22
[1.5.0]: #150---2026-10-18
[1.4.4]: #144---2026-10-18
[1.4.3]: #143---2026-06-09
[1.4.2]: #142---2026-06-09
[1.4.1]: #141---2026-06-09
[1.4.0]: #140---2026-06-09
[1.3.0]: #130---2026-06-09
[1.2.0]: #120---2026-05-21
[1.1.0]: #110---2026-05-20
[1.0.0]: #100---2026-05-17
