"""Tests for the pre_gateway_dispatch hook and manifest."""

from __future__ import annotations

import asyncio
import os
import re
import types
from pathlib import Path

import pytest

import print_bridge_plugin as plugin


def ev(text="", media=None, chat="chat-owner", platform="weixin", chat_type="dm"):
    return types.SimpleNamespace(
        text=text,
        media_urls=media or [],
        media_filenames=[os.path.basename(p) for p in (media or [])],
        source=types.SimpleNamespace(
            platform=types.SimpleNamespace(value=platform), chat_id=chat, chat_type=chat_type),
    )


class FakeAdapter:
    def __init__(self):
        self.replies = []

    async def send(self, chat_id, content, **kw):
        self.replies.append((chat_id, content))
        return types.SimpleNamespace(success=True)


@pytest.fixture
def harness(monkeypatch, tmp_path):
    adapter = FakeAdapter()
    gateway = types.SimpleNamespace(adapters={})
    calls = []

    async def fake_print(source, instruction):
        calls.append((source, instruction))
        pages = "2,4" if ("四" in instruction or "and 4" in instruction) else None
        return {"ok": True, "job_id": "TestQueue-999", "pages": pages,
                "source": os.path.basename(source)}

    settings = {"print_bridge_owner_chat": "chat-owner", "print_bridge_fallback_seconds": "15"}
    plugin.set_settings_provider(lambda key, default="": settings.get(key, default))
    monkeypatch.setattr(plugin, "_adapter", lambda gw: adapter)
    monkeypatch.setattr(plugin, "_run_print_script", fake_print)
    doc = tmp_path / "doc_1234567890_homework.docx"
    doc.write_text("x")
    yield types.SimpleNamespace(adapter=adapter, gateway=gateway, calls=calls, doc=str(doc), settings=settings)
    for task in list(plugin._tasks.values()):
        task.cancel()
    plugin._tasks.clear()


def _run(coro):
    return asyncio.run(coro)


class TestDocumentFlow:
    def test_document_acknowledged_and_pending(self, harness):
        result = _run(plugin.on_pre_gateway_dispatch(event=ev(media=[harness.doc]), gateway=harness.gateway))
        assert result == {"action": "skip", "reason": "print-bridge:pending-document"}
        assert harness.calls == []
        assert "chat-owner" in plugin._pending
        ack = harness.adapter.replies[-1][1]
        assert "Received" in ack and "homework.docx" in ack and "doc_1234567890_" not in ack

    def test_followup_page_instruction_prints(self, harness):
        _run(plugin.on_pre_gateway_dispatch(event=ev(media=[harness.doc]), gateway=harness.gateway))
        result = _run(plugin.on_pre_gateway_dispatch(
            event=ev(text="打印一下这个文件的第二页和第四页"), gateway=harness.gateway))
        assert result == {"action": "skip", "reason": "print-bridge:instruction"}
        assert harness.calls == [(harness.doc, "打印一下这个文件的第二页和第四页")]
        reply = harness.adapter.replies[-1][1]
        assert "pages 2,4" in reply and "TestQueue-999" in reply

    def test_english_page_instruction_prints(self, harness):
        _run(plugin.on_pre_gateway_dispatch(event=ev(media=[harness.doc]), gateway=harness.gateway))
        result = _run(plugin.on_pre_gateway_dispatch(
            event=ev(text="print pages 2 and 4"), gateway=harness.gateway))
        assert result["action"] == "skip"
        assert harness.calls[-1][1] == "print pages 2 and 4"
        assert "all pages" not in harness.adapter.replies[-1][1]

    def test_plain_print_instruction_prints_whole_document(self, harness):
        _run(plugin.on_pre_gateway_dispatch(event=ev(media=[harness.doc]), gateway=harness.gateway))
        _run(plugin.on_pre_gateway_dispatch(event=ev(text="print"), gateway=harness.gateway))
        assert harness.calls[-1][1] == "print"
        assert "all pages" in harness.adapter.replies[-1][1]

    def test_document_with_caption_prints_immediately(self, harness):
        result = _run(plugin.on_pre_gateway_dispatch(
            event=ev(text="print page 2", media=[harness.doc]), gateway=harness.gateway))
        assert result == {"action": "skip", "reason": "print-bridge:document+instruction"}
        assert harness.calls == [(harness.doc, "print page 2")]
        assert harness.calls and "TestQueue-999" in harness.adapter.replies[-1][1]

    def test_cancel_clears_pending_without_printing(self, harness):
        _run(plugin.on_pre_gateway_dispatch(event=ev(media=[harness.doc]), gateway=harness.gateway))
        result = _run(plugin.on_pre_gateway_dispatch(event=ev(text="取消"), gateway=harness.gateway))
        assert result == {"action": "skip", "reason": "print-bridge:cancelled"}
        assert harness.calls == []
        assert "chat-owner" not in plugin._pending
        assert "cancelled" in harness.adapter.replies[-1][1].lower()

    def test_chinese_reply_language(self, harness):
        harness.settings["print_bridge_language"] = "zh"
        _run(plugin.on_pre_gateway_dispatch(event=ev(media=[harness.doc]), gateway=harness.gateway))
        ack = harness.adapter.replies[-1][1]
        assert "收到" in ack and "正在准备打印" in ack and "不指定则默认打印全部" in ack
        _run(plugin.on_pre_gateway_dispatch(
            event=ev(text="打印一下这个文件的第二页和第四页"), gateway=harness.gateway))
        reply = harness.adapter.replies[-1][1]
        assert "已提交打印" in reply and "第 2,4 页" in reply and "任务号 TestQueue-999" in reply

    def test_chinese_cancel_and_error_text(self, harness, monkeypatch):
        harness.settings["print_bridge_language"] = "zh"
        _run(plugin.on_pre_gateway_dispatch(event=ev(media=[harness.doc]), gateway=harness.gateway))
        _run(plugin.on_pre_gateway_dispatch(event=ev(text="取消"), gateway=harness.gateway))
        assert harness.adapter.replies[-1][1] == "已取消这次打印。"

        async def failing(source, instruction):
            return {"ok": False, "error": "LibreOffice 未找到"}
        monkeypatch.setattr(plugin, "_run_print_script", failing)
        _run(plugin.on_pre_gateway_dispatch(event=ev(text="打印", media=[harness.doc]), gateway=harness.gateway))
        assert "打印失败" in harness.adapter.replies[-1][1] and "LibreOffice 未找到" in harness.adapter.replies[-1][1]

    def test_failed_print_is_reported(self, harness, monkeypatch):
        async def failing(source, instruction):
            return {"ok": False, "error": "LibreOffice not found"}
        monkeypatch.setattr(plugin, "_run_print_script", failing)
        _run(plugin.on_pre_gateway_dispatch(event=ev(text="print", media=[harness.doc]), gateway=harness.gateway))
        reply = harness.adapter.replies[-1][1]
        assert "Could not print" in reply and "LibreOffice not found" in reply


class TestFallbackAndFiltering:
    def test_fallback_prints_whole_document_after_wait(self, harness, monkeypatch):
        monkeypatch.setattr(plugin, "_fallback_seconds", lambda: 0.02)

        async def flow():
            await plugin.on_pre_gateway_dispatch(event=ev(media=[harness.doc]), gateway=harness.gateway)
            assert harness.calls == []
            await asyncio.sleep(0.15)

        _run(flow())
        assert harness.calls == [(harness.doc, "")]
        assert "all pages" in harness.adapter.replies[-1][1]

    def test_instruction_cancels_fallback_timer(self, harness, monkeypatch):
        monkeypatch.setattr(plugin, "_fallback_seconds", lambda: 0.1)

        async def flow():
            await plugin.on_pre_gateway_dispatch(event=ev(media=[harness.doc]), gateway=harness.gateway)
            await plugin.on_pre_gateway_dispatch(event=ev(text="print"), gateway=harness.gateway)
            await asyncio.sleep(0.2)

        _run(flow())
        assert len(harness.calls) == 1

    def test_stranger_chat_is_ignored(self, harness):
        assert _run(plugin.on_pre_gateway_dispatch(
            event=ev(media=[harness.doc], chat="stranger"), gateway=harness.gateway)) is None
        assert harness.adapter.replies == []

    def test_group_chat_is_ignored(self, harness):
        assert _run(plugin.on_pre_gateway_dispatch(
            event=ev(media=[harness.doc], chat_type="group"), gateway=harness.gateway)) is None

    def test_non_weixin_platform_is_ignored(self, harness):
        assert _run(plugin.on_pre_gateway_dispatch(
            event=ev(media=[harness.doc], platform="telegram"), gateway=harness.gateway)) is None

    def test_plain_text_passes_through(self, harness):
        assert _run(plugin.on_pre_gateway_dispatch(event=ev(text="hello"), gateway=harness.gateway)) is None

    def test_non_document_attachment_passes_through(self, harness, tmp_path):
        img = tmp_path / "photo.jpg"
        img.write_bytes(b"x")
        assert _run(plugin.on_pre_gateway_dispatch(
            event=ev(media=[str(img)]), gateway=harness.gateway)) is None
        assert harness.adapter.replies == []

    def test_missing_owner_config_is_inert(self, harness):
        harness.settings["print_bridge_owner_chat"] = ""
        assert _run(plugin.on_pre_gateway_dispatch(
            event=ev(media=[harness.doc]), gateway=harness.gateway)) is None

    def test_home_channel_env_fallback(self, harness, monkeypatch):
        harness.settings["print_bridge_owner_chat"] = ""
        monkeypatch.setenv("WEIXIN_HOME_CHANNEL", "chat-owner")
        result = _run(plugin.on_pre_gateway_dispatch(event=ev(media=[harness.doc]), gateway=harness.gateway))
        assert result["action"] == "skip"

    def test_hook_exception_fails_open(self, harness, monkeypatch):
        monkeypatch.setattr(plugin, "_owner_chat", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        assert _run(plugin.on_pre_gateway_dispatch(event=ev(media=[harness.doc]), gateway=harness.gateway)) is None


class TestRegistrationAndManifest:
    def test_register_registers_hook(self, plugin_module, monkeypatch):
        monkeypatch.setenv("WEIXIN_HOME_CHANNEL", "chat-owner")

        class Ctx:
            def __init__(self):
                self.hooks = []
                self.settings = {}

            def register_hook(self, hook_name, callback, **kwargs):
                self.hooks.append((hook_name, callback))

            def get_config(self, key, default=""):
                return self.settings.get(key, default)

        ctx = Ctx()
        plugin_module.register(ctx)
        assert [h[0] for h in ctx.hooks] == ["pre_gateway_dispatch"]
        assert ctx.hooks[0][1] is plugin_module.on_pre_gateway_dispatch

    def test_manifest_declares_hook_and_no_tools(self):
        text = (Path(__file__).resolve().parents[1] / "plugin.yaml").read_text(encoding="utf-8")
        assert "name: print-bridge" in text
        assert "version: 0.1.1" in text
        assert "provides_tools: []" in text
        block = re.search(r"provides_hooks:\n((?:\s+-\s+\S+\n)+)", text)
        assert block and "pre_gateway_dispatch" in block.group(1)
