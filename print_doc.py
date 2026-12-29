#!/usr/bin/env python3
"""Convert a Word document to PDF (LibreOffice headless) and print it via CUPS.

Prints a single JSON object on stdout:
  {"ok": true,  "source": "...", "pdf": "...", "pages": "2,4"|null, "job_id": "..."}
  {"ok": false, "error": "..."}

Page selection understands Chinese and English instructions, e.g.
  打印一下这个文件的第二页和第四页  -> page-ranges=2,4
  print pages 2 and 4                -> page-ranges=2,4
  print page 2                       -> page-ranges=2
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

WORK_ROOT = os.path.expanduser("~/.hermes/cache/weixin-print")
PROFILE_URL = "file:///tmp/lo_profile_weixin_print"
CONVERT_EXTS = {".docx", ".doc", ".odt", ".rtf", ".odt", ".wps"}
DIRECT_EXTS = {".pdf"}
CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
             "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
NUM_RE = r"(?:\d+|[零一二两三四五六七八九十百]+)"


def cn_to_int(token: str):
    """Parse an Arabic or simple Chinese number (1-999); None if not a number."""
    token = token.strip()
    if token.isdigit():
        return int(token)
    if not token:
        return None
    if "百" in token:
        left, _, right = token.partition("百")
        hundreds = cn_to_int(left) if left else 1
        rest = cn_to_int(right) if right else 0
        if hundreds is None or rest is None:
            return None
        return hundreds * 100 + rest
    if "十" in token:
        left, _, right = token.partition("十")
        tens = cn_to_int(left) if left else 1
        ones = cn_to_int(right) if right else 0
        if tens is None or ones is None:
            return None
        return tens * 10 + ones
    if len(token) == 1 and token in CN_DIGITS:
        return CN_DIGITS[token]
    return None


def _valid_pages(pages):
    return sorted({p for p in pages if isinstance(p, int) and 1 <= p <= 500})


def parse_pages(text: str):
    """Return sorted page numbers from an instruction, or None for all pages."""
    if not text:
        return None
    # --- Chinese instructions ("第2页", "第二页和第四页", "第2-4页", "2、4页")
    if "页" in text or "頁" in text:
        t = re.sub(r"\s+", "", text)
        pages = set()
        range_re = re.compile(
            r"第?(" + NUM_RE + r")页?(?:到|至|-|~|—|–|－)(?:第)?(" + NUM_RE + r")页")
        for m in range_re.finditer(t):
            a, b = cn_to_int(m.group(1)), cn_to_int(m.group(2))
            if a and b and 1 <= a <= b <= 500:
                pages.update(range(a, b + 1))
        rest = range_re.sub("|", t)
        for m in re.finditer(r"第(" + NUM_RE + r")页", rest):
            pages.add(cn_to_int(m.group(1)))
        if not pages:
            m = re.search(r"(" + NUM_RE + r")(?:[、,，和与及](" + NUM_RE + r"))+页", rest)
            if m:
                for tok in re.findall(NUM_RE, m.group(0).split("页")[0]):
                    pages.add(cn_to_int(tok))
        pages = _valid_pages(pages)
        if pages:
            return pages
    # --- English instructions ("print page 2", "pages 2 and 4", "pages 2-4")
    lower = text.lower()
    if "page" in lower:
        pages = set()
        for m in re.finditer(r"pages?\s+(\d+)\s*(?:-|–|to)\s*(\d+)", lower):
            a, b = int(m.group(1)), int(m.group(2))
            if 1 <= a <= b <= 500:
                pages.update(range(a, b + 1))
        for m in re.finditer(r"pages?\s+(\d+)(?:\s*(?:,|and|&)\s*(?:page\s*)?(\d+))?", lower):
            pages.add(int(m.group(1)))
            if m.group(2):
                pages.add(int(m.group(2)))
        # "pages 2, 4 and 6": collect all numbers after the word page(s) up to a non-list separator
        m = re.search(r"pages?\s+(\d+(?:\s*(?:,|and|&)\s*(?:page\s*)?\d+)*)", lower)
        if m:
            pages.update(int(n) for n in re.findall(r"\d+", m.group(1)))
        pages = _valid_pages(pages)
        if pages:
            return pages
    return None


def find_soffice(explicit: str = "") -> str:
    """Locate a LibreOffice soffice binary (explicit path, env, common paths, PATH)."""
    candidates = [explicit, os.environ.get("PRINT_BRIDGE_SOFFICE", "")]
    candidates += [
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        shutil.which("soffice") or "",
        shutil.which("libreoffice") or "",
        "/usr/bin/libreoffice",
        "/usr/local/bin/soffice",
        "/opt/homebrew/bin/soffice",
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    raise RuntimeError(
        "LibreOffice (soffice) not found. Install it (macOS: brew install --cask libreoffice; "
        "Debian/Ubuntu: apt install libreoffice-writer) or set PRINT_BRIDGE_SOFFICE to its path.")


def _cleanup_old():
    try:
        cutoff = time.time() - 2 * 86400
        for entry in Path(WORK_ROOT).iterdir():
            if entry.stat().st_mtime < cutoff:
                if entry.is_dir():
                    for child in entry.iterdir():
                        child.unlink()
                    entry.rmdir()
                else:
                    entry.unlink()
    except OSError:
        pass


def convert_to_pdf(source: str, soffice: str) -> str:
    os.makedirs(WORK_ROOT, exist_ok=True)
    _cleanup_old()
    outdir = os.path.join(WORK_ROOT, time.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}")
    os.makedirs(outdir, exist_ok=True)
    cmd = [soffice, "--headless", "--norestore", "--nologo",
           f"-env:UserInstallation={PROFILE_URL}",
           "--convert-to", "pdf", "--outdir", outdir, source]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    pdfs = glob.glob(os.path.join(outdir, "*.pdf"))
    if proc.returncode != 0 or not pdfs:
        detail = (proc.stderr or proc.stdout or "").strip()[-400:]
        raise RuntimeError(f"LibreOffice conversion failed: {detail or 'no PDF produced'}")
    return pdfs[0]


def _print_job(pdf: str, pages, printer: str):
    lp = shutil.which("lp")
    if not lp:
        raise RuntimeError("CUPS 'lp' command not found (install CUPS client tools)")
    cmd = [lp, "-n", "1"]
    if printer:
        cmd = [lp, "-d", printer, "-n", "1"]
    if pages:
        cmd += ["-o", "page-ranges=" + ",".join(str(p) for p in pages)]
    cmd.append(pdf)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    out = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        raise RuntimeError(f"lp failed: {out.strip()[:400]}")
    m = re.search(r"([A-Za-z0-9_.-]+-\d+)", out)
    return m.group(1) if m else ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source", help="local path to a Word/PDF document")
    ap.add_argument("--text", default="", help="user's print instruction (for page selection)")
    ap.add_argument("--printer", default=os.environ.get("PRINT_BRIDGE_PRINTER", ""))
    ap.add_argument("--soffice", default="")
    ap.add_argument("--dry-run", action="store_true", help="convert only; do not submit to lp")
    args = ap.parse_args(argv)

    src = os.path.abspath(os.path.expanduser(args.source))
    if not os.path.isfile(src):
        print(json.dumps({"ok": False, "error": f"file not found: {src}"}, ensure_ascii=False))
        return 1
    ext = os.path.splitext(src)[1].lower()
    if ext not in CONVERT_EXTS and ext not in DIRECT_EXTS:
        print(json.dumps({"ok": False, "error": f"unsupported file type: {ext or 'unknown'}"}, ensure_ascii=False))
        return 1
    pages = parse_pages(args.text)
    try:
        if ext in DIRECT_EXTS:
            pdf = src
        else:
            pdf = convert_to_pdf(src, find_soffice(args.soffice))
        result = {
            "ok": True,
            "source": os.path.basename(src),
            "pdf": pdf,
            "pages": ",".join(str(p) for p in pages) if pages else None,
        }
        if args.dry_run:
            result["dry_run"] = True
        else:
            result["job_id"] = _print_job(pdf, pages, args.printer.strip())
            result["printer"] = args.printer or "default"
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as exc:  # noqa: BLE001 - report as JSON to the caller
        print(json.dumps({"ok": False, "error": str(exc)[:500]}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
