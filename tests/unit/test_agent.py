"""Agente: parsing del protocollo tool e suggerimenti."""

from __future__ import annotations

import pytest

from meshai.agent import MAX_STEPS_DEFAULT, build_system_prompt, parse_tool_call, tools_prompt_block


def test_prompt_contiene_i_tool():
    prompt = build_system_prompt()
    assert "system_status" in prompt
    assert "plan_model" in prompt
    assert "```json" in prompt
    assert "list_nodes" in tools_prompt_block()
    assert MAX_STEPS_DEFAULT >= 4


def test_parse_tool_call_fenced():
    text = 'Prima guardo lo stato.\n```json\n{"tool": "system_status", "args": {}}\n```'
    call = parse_tool_call(text)
    assert call == ("system_status", {})
    text = '[{"tool": "list_nodes"}]'
    assert parse_tool_call(text) is None


def test_parse_tool_call_plain_e_sconosciuto():
    call = parse_tool_call('{"tool": "list_nodes", "args": {"limit": 2}}')
    assert call == ("list_nodes", {"limit": 2})
    assert parse_tool_call('{"tool": "esegui_rm", "args": {}}') is None
    assert parse_tool_call("") is None
    assert parse_tool_call("risposta normale senza tool") is None


@pytest.mark.asyncio
async def test_agente_suggerisce_modelli(hub):
    result, ok = await hub.agent._execute_tool("recommend_models", {"class_id": "gpu_entry", "limit": 2})
    assert ok is True
    assert result["class_id"] == "gpu_entry"
    assert len(result["models"]) <= 2
