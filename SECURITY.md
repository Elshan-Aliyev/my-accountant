# Security

Accounting Intelligence handles bank and card statements, so the design keeps everything on the user's computer:

- The backend listens only on 127.0.0.1, on a random port, and requires a per-launch bearer token on every call.
- The AI check talks only to a local Ollama at 127.0.0.1:11434; a test fails if that address changes.
- Logs record route templates, status codes and error types, never amounts, descriptions, file names or messages.
- The only network request the app makes is **Check for updates** (Settings → Preferences), and only when clicked. It
  downloads `latest.json` and the installer from this repository's published releases. Installers are signed with the
  project's update key (minisign); the app refuses an update whose signature does not match the public key built into
  it.

## Reporting a problem

Please use GitHub's **private vulnerability reporting** (Security → Report a vulnerability) rather than a public issue,
and do not attach real statements or databases. Synthetic examples are enough; `python tools/demo.py --seed-only`
builds a made-up ledger.
