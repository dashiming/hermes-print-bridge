# hermes-print-bridge

**Weixin (WeChat) document → PDF → CUPS print, without an LLM turn.**

A small Hermes plugin: when you send a Word/PDF document to your Hermes Weixin
bot from the owner's DM and follow it with a print instruction, the plugin
converts it with LibreOffice headless and submits it directly to CUPS with `lp`,
then replies with the job id. The document never goes to a model provider —
so it is fast (seconds instead of minutes), free (0 tokens), and works even when
your model is slow or offline.

## Requirements

- Hermes Agent `>=0.22.3`
- The Weixin gateway plugin (official `weixin` plugin; `hermes gateway setup`)
- **macOS or Linux** with:
  - CUPS client tools (`lp`, `lpstat`)
  - [LibreOffice](https://www.libreoffice.org/) (`soffice`) — macOS:
    `brew install --cask libreoffice`; Debian/Ubuntu:
    `sudo apt install libreoffice-writer`
- A Weixin DM with the bot, and `WEIXIN_HOME_CHANNEL` set to that DM chat id
  (the plugin only handles messages from this chat).

## Install

From this repository (community plugin):

```bash
hermes plugins install dashiming/hermes-print-bridge
```

or from a local clone:

```bash
hermes plugins install /path/to/hermes-print-bridge
hermes plugins enable print-bridge
```

Restart/reload the gateway after enabling (`hermes gateway restart` from a
terminal outside the running gateway) so the hook is loaded.

## How it works

Weixin delivers a document and the following text as **two separate messages**,
so the plugin keeps a small per-chat pending state:

1. **Document arrives** (owner DM only): reply `📄 Received《name》, preparing to
   print…` and wait `print_bridge_fallback_seconds` (default 15 s) for an
   instruction.
2. **Follow-up text** within that window:
   - `print` / `打印` / `打一下这个` → print the whole document
   - `print page 2` / `打印第2页` → only page 2
   - `print pages 2 and 4` / `打印第二页和第四页` → pages 2 and 4
   - `print pages 2-4` / `第2-4页` → pages 2–4
   - `cancel` / `取消` / `不打印` → cancel the pending print
3. **No instruction within the window** → print the whole document.
4. If you put the instruction in the caption of the document message itself, it
   prints immediately.

Every handled document/text is swallowed before the agent turn (the hook
returns `skip`), so no model call happens and no context tokens are spent.
Non-print text messages, other chats, groups and other platforms pass through
untouched to normal Hermes dispatch.

### Comparison with existing catalog plugins

- [`print-tools`](https://github.com/alxspiker/hermes-print-tools): general
  Linux CUPS tools (`printer_status`, `print_file`, `print_text`,
  `print_letter`) that the model calls; adds 4 tool schemas to every turn,
  targets Linux only, does not convert `.docx` and has no Weixin/document hook.
- `weixin` (official): receives documents and hands them to the model.
- **print-bridge** (this plugin): event-driven, zero per-turn tokens, DOCX/DOC/
  ODT/RTF conversion via LibreOffice, Chinese and English page ranges, owner-DM
  allowlisting, direct reply with the CUPS job id.

## Configuration

All settings are optional (`hermes plugins config print-bridge`, or env vars):

| Setting | Env | Default | Description |
|---|---|---|---|
| `print_bridge_printer` | `PRINT_BRIDGE_PRINTER` | system default | CUPS queue passed to `lp -d` (e.g. `HP_LaserJet_1020`). Empty uses the default printer. |
| `print_bridge_owner_chat` | `PRINT_BRIDGE_OWNER_CHAT` | `WEIXIN_HOME_CHANNEL` | The only Weixin DM chat id allowed to trigger prints. |
| `print_bridge_soffice` | `PRINT_BRIDGE_SOFFICE` | auto-detect | Path to `soffice` if not in `/Applications/LibreOffice.app` or on `PATH`. |
| `print_bridge_fallback_seconds` | `PRINT_BRIDGE_FALLBACK_SECONDS` | `15` | Wait for a page instruction before printing the whole document (clamped 3–120 s). |
| `print_bridge_language` | `PRINT_BRIDGE_LANGUAGE` | `en` | Reply language: `en` (English) or `zh` (Chinese, 中文回复). Page instructions are parsed in both languages regardless. |

The converted PDFs are cached under `~/.hermes/cache/weixin-print/` (kept 2
days for CUPS spooling, pruned automatically on the next conversion).

Running the converter/print script manually:

```bash
python3 print_doc.py /path/to/file.docx --text "print pages 2 and 4" --printer HP_LaserJet_1020 --dry-run
# drop --dry-run to actually submit the CUPS job
```

## Disclosure

- Unofficial community plugin; not affiliated with Tencent, LibreOffice or HP.
- Only messages from the configured owner Weixin DM chat are handled; messages
  from anyone else, groups and other platforms are untouched.
- The received document is converted and printed **locally**; its content is
  **not** sent to the model provider. The acknowledgement/reply contains only
  the filename, page selection and CUPS job id.
- **Auto-printing sends real print jobs** to the configured printer (or the
  system default) with no interactive approval prompt. Anyone controlling the
  owner WeChat account can therefore print to the configured printer.
- Runs `soffice`, `lp` and reads the attached document as child/local
  processes; no network calls, no credentials, no telemetry, no self-update.
- Requires CUPS and LibreOffice; Windows is not supported.

## Development

```bash
python3 -m pytest -q
hermes plugins validate . --install-deps   # when Hermes is available
```

## Project files

- [CHANGELOG.md](CHANGELOG.md)
- [SECURITY.md](SECURITY.md)
- [RELEASING.md](RELEASING.md)
- [LICENSE](LICENSE) — Apache-2.0
