# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.1] - 2026-12-29

### Added
- `print_bridge_language` setting (`PRINT_BRIDGE_LANGUAGE`, default `en`): set to
  `zh` for Chinese acknowledgement/result/cancel/error replies (页码指令本身中英文都识别).

## [0.1.0] - 2026-12-29

Initial community release.

### Added
- `pre_gateway_dispatch` hook that prints Weixin Word/PDF documents from the
  owner's DM without an LLM turn: quick acknowledgement, per-chat pending state,
  follow-up print instruction or fallback whole-document print after
  `print_bridge_fallback_seconds` (default 15 s), and cancel words.
- Page-range parsing for Chinese and English instructions (`打印第二页和第四页`,
  `第2-4页`, `print page 2`, `print pages 2 and 4`, `pages 2-4`).
- `print_doc.py`: LibreOffice headless DOCX/DOC/ODT/RTF → PDF conversion (with
  `soffice` auto-detection) and CUPS `lp` submission with `page-ranges`, a
  2-day PDF cache, and JSON results.
- Configuration: `print_bridge_printer`, `print_bridge_owner_chat`
  (defaults to `WEIXIN_HOME_CHANNEL`), `print_bridge_soffice`,
  `print_bridge_fallback_seconds`.
- Owner-DM-only handling with fail-open error handling; groups, other chats and
  other platforms pass through untouched.
- Test suite (63 tests: page parser, print script dry-run/lp command, hook flow,
  fallback timer, filtering, manifest/registration), CI (ubuntu × Python
  3.10–3.13), release workflow with generated notes, CHANGELOG, SECURITY,
  RELEASING and catalog-pin tooling.

[Unreleased]: https://github.com/dashiming/hermes-print-bridge/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/dashiming/hermes-print-bridge/releases/tag/v0.1.1
[0.1.0]: https://github.com/dashiming/hermes-print-bridge/releases/tag/v0.1.0
