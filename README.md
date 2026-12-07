# Autonomous AI Agent & Model Context Protocol (MCP) Ecosystem

A production multi-agent orchestration and Model Context Protocol (MCP) server suite built in **Python** and **TypeScript**, combining:

1. **LangGraph Agent Orchestrator (`graph.py`, `api.py`, `memory.py`, `tools/`):**
   - Custom Groq (`ChatGroq`) structured JSON tool-calling loop with self-correction (`graph.py`), avoiding `create_react_agent` breakage on open-weight tool-calling models.
   - Modular agent tools for file editing (`file_tools.py`), shell execution (`terminal_tools.py`), web search (`search_tools.py`), and Playwright browser control (`browser_tools.py`).
   - FastAPI HTTP interface (`api.py`) with API-key authentication and cross-session memory persistence (`memory.py`).

2. **TypeScript Remote MCP Server (`mcp_servers/gemini-filesystem-mcp/`):**
   - Built with `@modelcontextprotocol/sdk`, `express`, `jose`, and `zod` implementing **Streamable HTTP + OAuth 2.0 PKCE** authentication for local filesystem operations.

3. **Python JSON-RPC 2.0 `stdio` MCP Servers (`mcp_servers/python/`):**
   - Cloud & Workspace integrations: `render_mcp_server.py`, `vercel_mcp_server.py`, `slack_mcp_server.py`, `gdrive_mcp_server.py`, `kaggle_mcp_server.py`, `linkedin_mcp_server.py`.
   - Local & System integrations: `local_files_mcp_server.py`, `system_wide_mcp_server.py`, `test_mcp_server.py`.
   - Silicon/EDA toolchain integrations: `yosys_mcp_server.py`, `magic_mcp_server.py`, `openroad_mcp_server.py`.

---

## Project Layout

```text
├── api.py                              # FastAPI gateway (/health, /chat)
├── graph.py                            # LangGraph tool-calling orchestration & recovery loop
├── memory.py                           # Cross-turn context & workspace memory
├── state.py                            # Typed agent state schema
├── prompts.py                          # System & tool-use prompt builders
├── tools/                              # File, terminal, DuckDuckGo search & Playwright tools
└── mcp_servers/
    ├── gemini-filesystem-mcp/          # TypeScript MCP server (@modelcontextprotocol/sdk + OAuth2 PKCE)
    └── python/                         # 11 JSON-RPC 2.0 stdio MCP servers + tests
```

## Quick Start

```bash
# 1. Agent Orchestrator
pip install -r requirements.txt
uvicorn api:app --host 0.0.0.0 --port 8000

# 2. TypeScript Remote Filesystem MCP Server
cd mcp_servers/gemini-filesystem-mcp
npm install && npm run build && npm test

# 3. Python Local Files MCP Server Test
python3 mcp_servers/python/test_mcp_server.py
```
