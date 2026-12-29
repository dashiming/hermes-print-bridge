"""print-bridge — deterministic fast printing for Weixin document attachments.

Uses the public ``pre_gateway_dispatch`` hook. Only messages from the owner's
Weixin DM (``print_bridge_owner_chat`` or ``WEIXIN_HOME_CHANNEL``) are handled;
everything else passes through untouched.

Flow (Weixin documents and follow-up text arrive as separate messages):
  * document event  -> remember it as pending for this chat, send a quick ack,
                       schedule a fallback timer that prints the whole document
                       if no instruction arrives.
  * follow-up text  -> if pending exists, parse page ranges (第2页 / 第二页和第四页
                       / page 2 / pages 2 and 4), print the pending document,
                       reply with the CUPS job id, and swallow the text message
                       (no LLM turn). "cancel"/"取消"/"不打印" cancels it.
  * document with text already containing a print instruction -> print at once.

Conversion and printing run in a child process (``print_doc.py``) so the
gateway event loop is never blocked. No document content is sent to a model.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

PRINT_SCRIPT = str(Path(__file__).resolve().parent / "print_doc.py")
DOC_EXTS = {".docx", ".doc", ".odt", ".rtf", ".wps", ".pdf"}
DEFAULT_FALLBACK_SECONDS = 15.0
PENDING_TTL = 300.0
PRINT_WORDS = ("打印", "打一下", "打出来", "印一下", "打一份", "打这个", "打这个文件",
               "print", "印出来")
CANCEL_WORDS = ("取消", "不打印", "别打", "不用打", "算了", "cancel", "don't print", "do not print")

_pending: dict[str, dict[str, Any]] = {}
_tasks: dict[str, asyncio.Task] = {}
_settings_provider = None


def set_settings_provider(provider) -> None:
    """Inject the plugin-settings reader (wired from ``register`` for testability)."""
    global _settings_provider
    _settings_provider = provider


def _setting(key: str, default: Any = "") -> Any:
    value = None
    if _settings_provider is not None:
        try:
            value = _settings_provider(key, default)
        except Exception:
            value = None
    if value is None or (isinstance(value, str) and not value.strip()):
        env_key = key.upper()
        value = os.environ.get(env_key)
    return default if value is None or (isinstance(value, str) and not value.strip()) else value


def _owner_chat() -> str:
    """Owner DM chat id: explicit setting, else WEIXIN_HOME_CHANNEL."""
    explicit = str(_setting("print_bridge_owner_chat", "") or "").strip()
    return explicit or (os.environ.get("WEIXIN_HOME_CHANNEL") or "").strip()


def _fallback_seconds() -> float:
    raw = _setting("print_bridge_fallback_seconds", DEFAULT_FALLBACK_SECONDS)
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        value = DEFAULT_FALLBACK_SECONDS
    return max(3.0, min(120.0, value))


def _lang() -> str:
    """Reply language: 'zh' (Chinese) or 'en' (English, default)."""
    raw = str(_setting("print_bridge_language", "en") or "en").strip().lower()
    if raw.startswith("zh") or raw in ("cn", "chinese"):
        return "zh"
    return "en"


def _ack_text(filename: str, wait: float) -> str:
    if _lang() == "zh":
        return (f"📄 收到《{filename}》，正在准备打印…\n"
                f"请回复「打印」「打印第2页」或「打印第二页和第四页」（{int(wait)} 秒内）；"
                f"不指定则默认打印全部。")
    return (f"📄 Received《{filename}》, preparing to print…\n"
            f"Reply \"print\", \"print page 2\" or \"print pages 2 and 4\" within {int(wait)}s; "
            f"otherwise I will print the whole document.")


def _result_text(result: dict, filename: str) -> str:
    zh = _lang() == "zh"
    if not result.get("ok"):
        if zh:
            return f"❌ 打印失败：《{filename}》\n{result.get('error', '未知错误')}"
        return f"❌ Could not print《{filename}》: {result.get('error', 'unknown error')}"
    job = result.get("job_id") or ""
    pages = result.get("pages")
    if zh:
        page_note = f"第 {pages} 页" if pages else "全部页"
        job_note = f"（任务号 {job}）" if job else ""
        return f"🖨️ 已提交打印：《{filename}》{page_note}{job_note}，去打印机取吧。"
    page_note = f"pages {pages}" if pages else "all pages"
    job_note = f" (job {job})" if job else ""
    return f"🖨️ Submitted print job: 《{filename}》{page_note}{job_note}."


def _cancel_text() -> str:
    return "已取消这次打印。" if _lang() == "zh" else "Print cancelled."


def _is_doc(path: str) -> bool:
    return Path(path).suffix.lower() in DOC_EXTS


def _doc_paths(event: Any) -> list[str]:
    """Local document attachment paths carried by the event."""
    paths = []
    for raw in list(getattr(event, "media_urls", None) or []):
        if isinstance(raw, str) and raw and os.path.isfile(raw) and _is_doc(raw):
            paths.append(raw)
    return paths


def _display_name(path: str, event: Any = None) -> str:
    try:
        names = list(getattr(event, "media_filenames", None) or [])
        urls = list(getattr(event, "media_urls", None) or [])
        if path in urls:
            idx = urls.index(path)
            if idx < len(names) and names[idx]:
                return re.sub(r"^doc_[0-9a-f]{8,}_", "", str(names[idx]))
    except Exception:
        pass
    base = os.path.basename(path)
    return re.sub(r"^doc_[0-9a-f]{8,}_", "", base)


def _adapter(gateway: Any):
    adapters = getattr(gateway, "adapters", None) or {}
    try:
        from gateway.config import Platform
        adapter = adapters.get(Platform("weixin"))
        if adapter is not None:
            return adapter
    except Exception:
        pass
    for key, adapter in adapters.items():
        if getattr(key, "value", str(key)) == "weixin" or getattr(adapter, "name", "") == "weixin":
            return adapter
    return None


async def _reply(gateway: Any, chat_id: str, text: str) -> None:
    adapter = _adapter(gateway)
    if adapter is None:
        logger.warning("print-bridge: no Weixin adapter to send reply")
        return
    try:
        await adapter.send(chat_id, text)
    except Exception as exc:  # never break dispatch because a reply failed
        logger.warning("print-bridge: reply failed: %s", exc)


async def _run_print_script(source: str, instruction: str) -> dict:
    printer = str(_setting("print_bridge_printer", "") or "").strip()
    soffice = str(_setting("print_bridge_soffice", "") or "").strip()
    cmd = [sys.executable, PRINT_SCRIPT, source, "--text", instruction or ""]
    if printer:
        cmd += ["--printer", printer]
    if soffice:
        cmd += ["--soffice", soffice]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except Exception as exc:
        return {"ok": False, "error": f"could not start print script: {exc}"}
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=210)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        return {"ok": False, "error": "printing timed out after 210 seconds"}
    text = (out or b"").decode("utf-8", "replace").strip().splitlines()
    for line in reversed(text):
        try:
            data = json.loads(line)
            if isinstance(data, dict):
                return data
        except Exception:
            continue
    detail = ((err or b"").decode("utf-8", "replace") or "").strip()[-300:]
    return {"ok": False, "error": detail or "print script returned no result"}


def _fmt_result(result: dict, filename: str) -> str:
    return _result_text(result, filename)


async def _fallback_print(gateway: Any, chat_id: str, token: int, wait: float) -> None:
    """No instruction arrived: print the whole pending document after the wait."""
    await asyncio.sleep(wait)
    entry = _pending.get(chat_id)
    if not entry or entry.get("token") != token:
        return
    _pending.pop(chat_id, None)
    _tasks.pop(chat_id, None)
    filename = entry.get("filename") or os.path.basename(entry["path"])
    result = await _run_print_script(entry["path"], "")
    await _reply(gateway, chat_id, _fmt_result(result, filename))


def _spawn_fallback(gateway: Any, chat_id: str, token: int, wait: float) -> None:
    old = _tasks.pop(chat_id, None)
    if old and not old.done():
        old.cancel()
    try:
        _tasks[chat_id] = asyncio.create_task(_fallback_print(gateway, chat_id, token, wait))
    except RuntimeError:
        _tasks.pop(chat_id, None)


def _clear_pending(chat_id: str) -> None:
    _pending.pop(chat_id, None)
    old = _tasks.pop(chat_id, None)
    if old and not old.done():
        old.cancel()


async def on_pre_gateway_dispatch(event: Any = None, gateway: Any = None, **kwargs):
    """pre_gateway_dispatch hook entry point."""
    try:
        source = getattr(event, "source", None)
        platform = getattr(getattr(source, "platform", None), "value", "")
        if platform != "weixin":
            return None
        owner = _owner_chat()
        chat_id = getattr(source, "chat_id", "") or ""
        chat_type = getattr(source, "chat_type", "") or ""
        if not owner or chat_id != owner or (chat_type and chat_type != "dm"):
            return None

        docs = _doc_paths(event)
        text = (getattr(event, "text", None) or "").strip()

        if docs:
            path = docs[0]
            filename = _display_name(path, event)
            if any(w in text.lower() for w in PRINT_WORDS):
                _clear_pending(chat_id)
                result = await _run_print_script(path, text)
                await _reply(gateway, chat_id, _fmt_result(result, filename))
                return {"action": "skip", "reason": "print-bridge:document+instruction"}
            _clear_pending(chat_id)
            token = int(time.time() * 1000)
            wait = _fallback_seconds()
            _pending[chat_id] = {"path": path, "filename": filename, "ts": time.time(),
                                 "token": token, "wait": wait}
            _spawn_fallback(gateway, chat_id, token, wait)
            await _reply(gateway, chat_id, _ack_text(filename, wait))
            return {"action": "skip", "reason": "print-bridge:pending-document"}

        if not text:
            return None
        entry = _pending.get(chat_id)
        if entry and time.time() - entry.get("ts", 0) <= PENDING_TTL:
            low = text.lower()
            if any(w in low for w in CANCEL_WORDS):
                _clear_pending(chat_id)
                await _reply(gateway, chat_id, _cancel_text())
                return {"action": "skip", "reason": "print-bridge:cancelled"}
            has_pages = bool(re.search(r"(?i)pages?\s*\d", text)) or "页" in text or "頁" in text
            if any(w in low for w in PRINT_WORDS) or has_pages:
                _clear_pending(chat_id)
                filename = entry.get("filename") or os.path.basename(entry["path"])
                result = await _run_print_script(entry["path"], text)
                await _reply(gateway, chat_id, _fmt_result(result, filename))
                return {"action": "skip", "reason": "print-bridge:instruction"}
        return None
    except Exception as exc:  # fail open: let normal dispatch continue
        logger.warning("print-bridge hook failed: %s", exc, exc_info=True)
        return None


def register(ctx) -> None:
    try:
        set_settings_provider(lambda key, default="": ctx.get_config(key, default=default))
    except Exception:
        pass
    ctx.register_hook("pre_gateway_dispatch", on_pre_gateway_dispatch)
    logger.info("print-bridge: pre_gateway_dispatch hook registered (owner configured=%s)",
                bool(_owner_chat()))
