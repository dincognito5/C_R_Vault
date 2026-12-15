# Security Policy

C&R Vault stores sensitive records: firearm serial numbers, values, and the
names, addresses and ID details of people in transfers. Security reports are
welcome and taken seriously.

## Reporting a vulnerability

**Please don't open a public issue for a security problem.** Report it
privately instead:

1. Go to this repository's **Security** tab.
2. Click **Report a vulnerability**.
3. Describe the problem.

Only the maintainer can see private reports. The fix can then be prepared,
and you credited if you'd like, before anything is made public.

A useful report includes:

- the version (shown in the sidebar, or the `VERSION` file)
- what an attacker could do, and what access they would need (none, a
  read-only account, a write account, an admin account, or access to the
  server)
- steps to reproduce it, or a proof of concept
- a suggested fix, if you have one

## What to expect

This is a personal, non-commercial project maintained in spare time, so
there are no guaranteed response times and no bug bounty. Confirmed issues
are fixed in a new release and noted in [CHANGELOG.md](CHANGELOG.md). Please
allow time for a fix before disclosing an issue publicly.

## Supported versions

Only the **latest release** receives security fixes. If you run C&R Vault,
keep it up to date. The changelog's "Upgrading" notes cover any steps a
release needs.

## Scope

In scope: the application in this repository (the web app, its Docker
configuration and its database setup).

Out of scope:

- issues that need an attacker to already control the server, Docker host or
  `.env` file
- denial of service through very large volumes of requests
- problems in third-party software (Python packages, PostgreSQL, Docker);
  please report those to their own projects
- an installation exposed directly to the internet, which isn't a supported
  setup (see below)

## Running it safely

C&R Vault is built for a trusted home network. To reach it from elsewhere,
use a private VPN such as Tailscale or WireGuard rather than opening a port
on your router. Also:

- set strong, unique values for every secret in `.env` (the app refuses
  placeholder values)
- use HTTPS (see the Setup Guide)
- keep regular backups somewhere other than the server
