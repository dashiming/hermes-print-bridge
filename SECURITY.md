# Security Policy

## Supported versions

| Version | Supported          |
| ------- | ------------------ |
| 0.1.x (latest) | :white_check_mark: |
| < 0.1.0 | :x: |

## Reporting a vulnerability

**Please do not open a public issue for security problems.**

- Preferred: use GitHub's **private vulnerability reporting** — open the
  **Security** tab of this repository and click **Report a vulnerability**.
- If that is unavailable, open a minimal issue asking the maintainer to enable
  private contact — without any vulnerability details or tokens.

Please include the plugin version / commit, Hermes Agent version, OS, impact and
a minimal reproduction (redact chat ids, file contents and tokens).

### In scope (examples)

- **Unauthorized printing**: a message from a non-owner chat, a group, another
  platform, or a non-document attachment triggering `soffice`/`lp`.
- **Owner-chat spoofing / allowlist bypass**: `print_bridge_owner_chat` or
  `WEIXIN_HOME_CHANNEL` not enforced, or a fallback path bypassing the check.
- **Command or argument injection** into `lp` (printer name, page ranges, file
  path) or into LibreOffice invocation.
- **Unsafe file access**: printing files outside the attachment paths handed by
  the gateway, or symlink/path traversal tricks against the cache.
- **Data leakage**: document content or local paths sent to a model provider,
  network calls, telemetry, or secrets written to logs.
- **Prompt/dispatch breakage**: the hook blocking or crashing normal message
  dispatch (it must fail open).

### Out of scope

- The fact that auto-printing sends real print jobs from the owner's DM, or that
  anyone controlling the owner WeChat account can print — documented behaviour.
- Risks that follow from documented disclosures (e.g. files being converted by
  the local LibreOffice process, or CUPS queue configuration).
- LibreOffice, CUPS, Weixin/iLink or Hermes Agent bugs — report upstream.
- Model-side behaviour for messages that pass through untouched.

### Response

Community plugin maintained best-effort by [@dashiming](https://github.com/dashiming).
Confirmed issues are fixed in a `vX.Y.Z` release and recorded in
[CHANGELOG.md](CHANGELOG.md).
