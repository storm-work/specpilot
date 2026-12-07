# ADR 0004: MCP server: the agent's retrieval tools, not its answers

**Status:** accepted · 5 Dec 2026

## Context
M3 exposes SpecPilot to MCP clients (Claude Desktop, IDE agents, other agents). DESIGN.md asks for the same tools as the agent with no second implementation. Open questions: which tools, how citations work when the client's model writes the answer, and which transports.

## Decision
1. **Official Python SDK, `mcp` 2.x** (`MCPServer`, the renamed FastMCP). One file, `src/specpilot/mcp_server.py`, registers thin wrappers that call the agent's own functions in `agent/tools.py`: same argument checks, limits (k ≤ 8, 6,000-character sections) and injection guard. Bad arguments come back as an MCP error result (`is_error`) with the same message the agent's model gets, so a client can correct itself.
2. **Retrieval only: `search_criteria`, `get_section`, `list_documents`; no `ask` tool.** An MCP client already has a model; it needs the documents, not a second model's answer. It also keeps a public server from spending the demo's LLM quota (Groq free tier) on other people's questions. All three tools are annotated read-only, idempotent and closed-world.
3. **Citations: the client cites the `citation` attribute** (`29 CFR 1926.502(b)(1)`), stated in the server instructions. The `S1`, `S2` ids are local to one tool result: the label check from ADR 0003 needs one request to own all the evidence, which an MCP session of independent calls doesn't have.
4. **Transports:** stdio (`uv run specpilot mcp`, for desktop clients) and stateless streamable HTTP (`--http`, at `/mcp`), each tool call with its own short DB connection. Deployment of the HTTP endpoint is decided with the M4 demo.

## Consequences
- ✅ One implementation: a fix to a tool or the guard applies to the agent and to MCP clients at once.
- ✅ Tested through a real MCP client: in-process against a throwaway schema, and the `specpilot mcp` entry point over stdio as a subprocess (`tests/test_mcp.py`).
- ❌ Citation checking moves to the client: SpecPilot can't verify what a client's model does with the sources. The answer evals cover SpecPilot's own agent only.
- ❌ A public HTTP endpoint would need per-IP rate limits (Voyage embeddings cost per search); not exposed until M4.
