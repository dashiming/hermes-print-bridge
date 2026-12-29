"""Page-range parsing and print script behaviour (no CUPS or LibreOffice needed)."""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_print_doc():
    spec = importlib.util.spec_from_file_location("print_doc", ROOT / "print_doc.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def print_doc(monkeypatch, tmp_path):
    mod = _load_print_doc()
    monkeypatch.setattr(mod, "WORK_ROOT", str(tmp_path / "work"))
    return mod


class TestParsePagesChinese:
    @pytest.mark.parametrize("text,expected", [
        ("打印一下这个", None),
        ("打印全部", None),
        ("打印一下这个文件的第二页和第四页", [2, 4]),
        ("打印第二页", [2]),
        ("第2-4页", [2, 3, 4]),
        ("打印第2页到第4页", [2, 3, 4]),
        ("第二页至第四页", [2, 3, 4]),
        ("打印2、4页", [2, 4]),
        ("把第二页打出来", [2]),
        ("第三页和第五页", [3, 5]),
        ("第2页", [2]),
        ("第10页", [10]),
        ("第十二页", [12]),
        ("第二十页", [20]),
        ("第99页", [99]),
    ])
    def test_chinese_instructions(self, print_doc, text, expected):
        assert print_doc.parse_pages(text) == expected

    def test_page_zero_and_out_of_range_ignored(self, print_doc):
        assert print_doc.parse_pages("第0页") is None
        assert print_doc.parse_pages("第999页") is None


class TestParsePagesEnglish:
    @pytest.mark.parametrize("text,expected", [
        ("print this", None),
        ("print page 2", [2]),
        ("print pages 2 and 4", [2, 4]),
        ("print pages 2-4", [2, 3, 4]),
        ("print pages 2 to 4", [2, 3, 4]),
        ("pages 1, 3 and 5", [1, 3, 5]),
        ("print page 2 & page 6", [2, 6]),
    ])
    def test_english_instructions(self, print_doc, text, expected):
        assert print_doc.parse_pages(text) == expected


class TestFindSoffice:
    def test_missing_soffice_gives_actionable_error(self, print_doc, monkeypatch, tmp_path):
        monkeypatch.setattr(print_doc.os.path, "isfile", lambda p: False)
        monkeypatch.setattr(print_doc.shutil, "which", lambda *a, **k: None)
        with pytest.raises(RuntimeError) as excinfo:
            print_doc.find_soffice("/no/such/soffice")
        assert "LibreOffice (soffice) not found" in str(excinfo.value)
        assert "PRINT_BRIDGE_SOFFICE" in str(excinfo.value)

    def test_explicit_executable_is_used(self, print_doc, tmp_path):
        fake = tmp_path / "soffice"
        fake.write_text("#!/bin/sh\nexit 0\n")
        fake.chmod(0o755)
        assert print_doc.find_soffice(str(fake)) == str(fake)


def _fake_soffice(tmp_path: Path) -> Path:
    """A fake LibreOffice that creates a minimal PDF in --outdir."""
    script = tmp_path / "fake_soffice"
    script.write_text(
        "#!/bin/sh\n"
        "out=''\nprev=''\n"
        "for a in \"$@\"; do\n"
        "  if [ \"$prev\" = '--outdir' ]; then out=\"$a\"; fi\n"
        "  prev=\"$a\"\n"
        "done\n"
        "printf '%%PDF-1.4\\n' > \"$out/converted.pdf\"\n"
        "echo \"convert -> $out/converted.pdf\"\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


class TestScriptMain:
    def test_direct_pdf_dry_run_skips_conversion(self, print_doc, tmp_path, capsys):
        pdf = tmp_path / "x.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        code = print_doc.main([str(pdf), "--text", "print pages 2 and 4", "--dry-run"])
        assert code == 0
        out = json.loads(capsys.readouterr().out.strip())
        assert out["ok"] is True
        assert out["pages"] == "2,4"
        assert out["dry_run"] is True
        assert out["pdf"] == str(pdf)

    def test_docx_dry_run_uses_fake_soffice(self, print_doc, tmp_path, capsys):
        docx = tmp_path / "doc.docx"
        docx.write_bytes(b"PK\x03\x04fake")
        soffice = _fake_soffice(tmp_path)
        code = print_doc.main([str(docx), "--soffice", str(soffice), "--dry-run"])
        assert code == 0
        out = json.loads(capsys.readouterr().out.strip())
        assert out["ok"] is True
        assert out["pages"] is None
        assert out["pdf"].endswith("converted.pdf")

    def test_missing_file_is_reported_as_json(self, print_doc, capsys):
        code = print_doc.main(["/no/such/file.pdf"])
        assert code == 1
        out = json.loads(capsys.readouterr().out.strip())
        assert out["ok"] is False and "file not found" in out["error"]

    def test_unsupported_extension_is_refused(self, print_doc, tmp_path, capsys):
        bad = tmp_path / "x.exe"
        bad.write_bytes(b"MZ")
        code = print_doc.main([str(bad)])
        assert code == 1
        assert "unsupported file type" in json.loads(capsys.readouterr().out.strip())["error"]

    def test_missing_lp_is_reported_as_json(self, print_doc, tmp_path, monkeypatch, capsys):
        pdf = tmp_path / "x.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        monkeypatch.setattr(print_doc.shutil, "which", lambda *a, **k: None)
        code = print_doc.main([str(pdf)])
        assert code == 1
        out = json.loads(capsys.readouterr().out.strip())
        assert out["ok"] is False and "lp" in out["error"]

    def test_lp_command_receives_page_ranges(self, print_doc, tmp_path, monkeypatch, capsys):
        pdf = tmp_path / "x.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        seen = {}

        def fake_run(cmd, **kwargs):
            seen["cmd"] = cmd
            return subprocess.CompletedProcess(cmd, 0, stdout="request id is TestQueue-42 (1 file(s))\n", stderr="")

        monkeypatch.setattr(print_doc.shutil, "which", lambda name: "/usr/bin/lp" if name == "lp" else None)
        monkeypatch.setattr(print_doc.subprocess, "run", fake_run)
        code = print_doc.main([str(pdf), "--printer", "TestQueue", "--text", "print pages 2 and 4"])
        assert code == 0
        out = json.loads(capsys.readouterr().out.strip())
        assert out["ok"] is True
        assert out["job_id"] == "TestQueue-42"
        assert seen["cmd"][:4] == ["/usr/bin/lp", "-d", "TestQueue", "-n"]
        assert "page-ranges=2,4" in seen["cmd"]
