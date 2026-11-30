# C&R Vault

**Self-Hosted Firearms Inventory System**  
*Version 1.7.1*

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
- Backup and restore (database-only or full with attachments)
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

Then open `https://localhost:8000` in your browser.

See **CR_Vault_Setup_Guide.pdf** for full installation instructions,
including SSL certificate setup and RHEL server deployment.

## Documentation

- `CR_Vault_Setup_Guide.pdf` — Installation and configuration guide
- `CR_Vault_User_Manual.pdf` — Full user manual

## Disclaimer

C&R Vault is a record-keeping aid only. It does not constitute legal advice
and does not guarantee ATF compliance. You are solely responsible for
compliance with all applicable federal, state, and local laws.

## License

Copyright (C) 2026

Licensed under the **Creative Commons Attribution-NonCommercial-ShareAlike
4.0 International License** (CC BY-NC-SA 4.0).

You are free to use, share, and modify this software for non-commercial
purposes, provided you credit the original project and release any
modifications under the same license.

**Commercial use is not permitted.** This includes selling the software,
offering it as a paid service, or incorporating it into a commercial product.

Full license text: [LICENSE](LICENSE)  
Human-readable summary: https://creativecommons.org/licenses/by-nc-sa/4.0/
