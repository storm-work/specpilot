"""The MCP server through a real MCP client: in-process, and over stdio as a subprocess."""

import os
import sys
from pathlib import Path

import anyio
import psycopg
import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from specpilot.agent.guard import REDACTED
from specpilot.mcp_server import build_server
from specpilot.providers.embeddings import HashingEmbedder

pytestmark = pytest.mark.db
ROOT = Path(__file__).resolve().parents[1]


def _text(result) -> str:
    return "\n".join(c.text for c in result.content if c.type == "text")


def _server(url: str):
    return build_server(
        connect=lambda: psycopg.connect(url, autocommit=True), embedder=HashingEmbedder
    )


def test_tools_over_mcp(loaded, test_db) -> None:
    async def run() -> None:
        async with Client(_server(test_db.url)) as client:
            assert "citation" in (client.instructions or "")

            listed = {t.name: t for t in (await client.list_tools()).tools}
            assert set(listed) == {"search_criteria", "get_section", "list_documents"}
            assert all(t.annotations and t.annotations.read_only_hint for t in listed.values())
            schema = listed["search_criteria"].input_schema
            assert schema["required"] == ["query"]
            assert schema["properties"]["k"]["maximum"] == 8

            docs = _text(await client.call_tool("list_documents", {}))
            assert "29 CFR 1926 Subpart M" in docs

            found = await client.call_tool("search_criteria", {"query": "top rail height"})
            assert not found.is_error
            assert 'citation="29 CFR 1926.502(a)"' in _text(found)
            assert "42 inches" in _text(found)

            # the injection guard applies to MCP results too
            nets = _text(await client.call_tool("get_section", {"section": "1926.502(b)"}))
            assert REDACTED in nets and "nets are optional" not in nets

            # bad arguments come back as an error result the client can act on
            bad = await client.call_tool("get_section", {"section": "3-4.2"})
            assert bad.is_error and "`doc` is required" in _text(bad)
            bad_doc = await client.call_tool("search_criteria", {"query": "x", "doc": "EC 8"})
            assert bad_doc.is_error and "unknown document" in _text(bad_doc)
            too_many = await client.call_tool("search_criteria", {"query": "x", "k": 50})
            assert too_many.is_error

    anyio.run(run)


def test_stdio_transport(loaded, test_db) -> None:
    """The real entry point (`specpilot mcp`) as a subprocess, as Claude Desktop runs it."""
    env = {**os.environ, "DATABASE_URL": test_db.url, "PYTHONIOENCODING": "utf-8"}
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "specpilot.cli", "mcp"], env=env, cwd=ROOT
    )

    async def run() -> None:
        async with Client(params, read_timeout_seconds=60) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            assert "search_criteria" in names
            docs = await client.call_tool("list_documents", {})
            assert "29 CFR 1926 Subpart M" in _text(docs)

    anyio.run(run)
