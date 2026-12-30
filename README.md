# C&R Vault

**Self-Hosted Firearms Inventory System**  
*Version 1.12.0*

A self-hosted web application for firearms collectors, with a focus on
Curios & Relics (C&R) FFL license holders. Provides ATF-compliant
Acquisition & Disposition (A&D) bound book record-keeping, photo storage,
insurance valuation reports, FFL dealer tracking, and multi-user access control.

---

## Features

- ATF A&D bound book record-keeping (27 CFR 478.125)
- NFA and C&R item tracking
- FFL dealer and individual contact management
- Photo and document attachments per firearm
- PDF report generation (A&D record, insurance valuation)
- Multi-user access with role-based permissions (admin, write, read)
- Automatic daily backups, plus manual backup and restore (database-only or full with attachments)
- Dark and light mode
- Self-hosted — your data never leaves your network

## Requirements

- Docker Desktop (Windows/Mac) or Docker Engine (Linux)
- 2 GB RAM minimum, 4 GB recommended
- 10 GB free disk space

## Quick Start

```bash
cp .env.example .env
# Edit .env and fill in your passwords and secret key
docker compose up -d --build
```

Then open `http://localhost:8000` in your browser (`https://` once you've
added a certificate in `ssl/`).

See **CR_Vault_Setup_Guide.pdf** for full installation instructions,
including SSL certificate setup and RHEL server deployment.

## Documentation

- `CR_Vault_Setup_Guide.pdf` — Installation and configuration guide
- `CR_Vault_User_Manual.pdf` — Full user manual

## Disclaimer

C&R Vault is a record-keeping aid only. It does not constitute legal advice
and does not guarantee ATF compliance. You are solely responsible for
compliance with all applicable federal, state, and local laws.

## Security

Found a security problem? Please report it privately rather than in a public
issue. See [SECURITY.md](SECURITY.md).

## License

Copyright 2026 dincognito5

Licensed under the **PolyForm Noncommercial License 1.0.0**. The
[LICENSE](LICENSE) file contains the full terms, which are what govern; this
section is only a summary.

- **Allowed:** any noncommercial use, including personal and hobby use such
  as managing your own collection, and use by charities, schools, public
  research, public safety, and government organizations.
- **You may** modify the software and share it, changed or not. Anyone you
  give a copy to must also get the license terms (or their URL) and the
  `Required Notice:` line at the top of [LICENSE](LICENSE).
- **Not allowed:** commercial use, such as selling the software, charging
  for access to it or for hosting it, or using it to run a business.

https://polyformproject.org/licenses/noncommercial/1.0.0
