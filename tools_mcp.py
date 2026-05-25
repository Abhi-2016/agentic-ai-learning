"""
tools_mcp.py — MCP-Connected Tools for the Research Synthesizer

WHAT THIS IS:
  Two tools connected via the Model Context Protocol (MCP).
  These expose the same capabilities as read_page_contents and save_note,
  but the schemas come from the MCP server — not hand-crafted by us.

WHY MCP:
  Custom tools: we write the schema, we write the function, we own everything.
  MCP tools: schema comes from the server. Any MCP-compatible agent can
  use them without custom integration code ("USB-C for agent tools").

  The tradeoff:
    - MCP schemas are more verbose — more tokens consumed per agent call
    - MCP tools are composable — drop them into any agent without rewriting

THE TWO SERVERS:
  1. @modelcontextprotocol/server-everything
     → Reference server that exercises all MCP features — many tools, verbose schemas
     → Perfect for the token cost comparison: more tools = more dramatic sprawl
     → Downloaded on first use via npx — no manual install required

  2. @modelcontextprotocol/server-filesystem
     → Reads/writes files scoped to SCRATCHPAD_DIR only
     → Security boundary: the server cannot touch anything outside that path

HOW IT WORKS:
  MCP uses JSON-RPC 2.0 over stdio. Each server runs as a subprocess.
  We write JSON-RPC messages to its stdin (one per line), read the response
  from stdout, then terminate the process.

  Protocol sequence for every session:
    1. Start subprocess (npx launches the Node.js MCP server)
    2. Send "initialize" request → wait for response
    3. Send "notifications/initialized" notification (no response expected)
    4. Send "tools/list" or "tools/call" → read result
    5. Close stdin + terminate

  This is exactly what the `mcp` Python package does internally —
  we're just doing it with stdlib subprocess + json instead.
  This approach works on Python 3.9+; the `mcp` package requires 3.10+.

Requires: Node.js 18+ with npx (first run downloads the MCP server packages)
"""

import json
import subprocess
from pathlib import Path
from typing import Optional

# The filesystem server is scoped to this directory only.
# It cannot read or write anything outside this path — a hard security boundary.
SCRATCHPAD_DIR = str(Path(__file__).parent)

# ── MCP server command configs ────────────────────────────────────────────────

EVERYTHING_CMD = ["npx", "-y", "@modelcontextprotocol/server-everything"]
FILESYSTEM_CMD = ["npx", "-y", "@modelcontextprotocol/server-filesystem", SCRATCHPAD_DIR]


# ── JSON-RPC core ─────────────────────────────────────────────────────────────

def _send(proc: subprocess.Popen, method: str, params: Optional[dict] = None, req_id: Optional[int] = None) -> None:
    """
    Write one JSON-RPC message to the server's stdin.

    If req_id is None → this is a notification (no response will come back).
    If req_id is set  → this is a request (server will respond with same id).
    """
    msg: dict = {"jsonrpc": "2.0", "method": method}
    if req_id is not None:
        msg["id"] = req_id
    if params is not None:
        msg["params"] = params
    line = json.dumps(msg) + "\n"
    proc.stdin.write(line.encode())
    proc.stdin.flush()


def _recv(proc: subprocess.Popen) -> dict:
    """
    Read lines from the server's stdout until we get a JSON-RPC response
    (a message that has an "id" field). Notifications (no "id") are skipped.
    """
    while True:
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("MCP server closed stdout before sending a response")
        line = line.strip()
        if not line:
            continue                    # skip blank lines
        msg = json.loads(line)
        if "id" in msg:                 # it's a response, not a server notification
            return msg
        # else: it's an unsolicited notification — discard and keep reading


def _run_mcp_session(cmd: list[str], method: str, params: Optional[dict] = None) -> dict:
    """
    Full MCP session lifecycle for a single call:
      1. Spawn the MCP server subprocess
      2. Handshake: initialize → initialized notification
      3. Send the real request (method + params)
      4. Return the result dict
      5. Terminate the subprocess

    The MCP handshake (steps 2–3) is required by the protocol.
    Without it, the server rejects all subsequent requests.
    """
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=None,   # let server stderr flow to terminal — visible for debugging
    )

    try:
        # ── Step 1: Handshake ─────────────────────────────────────────────────
        # The MCP protocol requires an initialize/initialized exchange before
        # any tool calls. clientInfo identifies us; protocolVersion must match.
        _send(proc, "initialize", params={
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "research-synthesizer", "version": "1.0"},
        }, req_id=1)
        _recv(proc)   # wait for initialize response (id=1)

        # Send the initialized notification — no response comes back for this
        _send(proc, "notifications/initialized")

        # ── Step 2: The real request ──────────────────────────────────────────
        _send(proc, method, params=params, req_id=2)
        response = _recv(proc)   # wait for response (id=2)

        if "error" in response:
            raise RuntimeError(f"MCP error: {response['error']}")

        return response.get("result", {})

    finally:
        # Always clean up the subprocess, even if something raised
        proc.stdin.close()
        proc.terminate()
        proc.wait()


# ── Public API ────────────────────────────────────────────────────────────────

def get_everything_tool_schemas() -> list[dict]:
    """
    Return tool schemas from the Everything MCP server in Anthropic format.
    This server exercises all MCP features and exposes many tools —
    ideal for demonstrating token sprawl vs. hand-crafted schemas.
    First run downloads via npx — subsequent runs use the npx cache.
    """
    result = _run_mcp_session(EVERYTHING_CMD, "tools/list")
    return _to_anthropic_format(result.get("tools", []))


def get_filesystem_tool_schemas() -> list[dict]:
    """
    Return tool schemas from the Filesystem MCP server in Anthropic format.
    Server is scoped to SCRATCHPAD_DIR — cannot access anything outside it.
    """
    result = _run_mcp_session(FILESYSTEM_CMD, "tools/list")
    return _to_anthropic_format(result.get("tools", []))


def call_everything_tool(tool_name: str, tool_input: dict) -> str:
    """Execute a tool call on the Everything MCP server and return the text result."""
    return _call_mcp_tool(EVERYTHING_CMD, tool_name, tool_input)


def call_filesystem_tool(tool_name: str, tool_input: dict) -> str:
    """Execute a filesystem tool call via MCP and return the text result."""
    return _call_mcp_tool(FILESYSTEM_CMD, tool_name, tool_input)


# ── Internal helpers ──────────────────────────────────────────────────────────

def _to_anthropic_format(tools: list[dict]) -> list[dict]:
    """
    Convert MCP tool objects → Anthropic tool dicts.

    MCP format:  {"name": ..., "description": ..., "inputSchema": {...}}
    Anthropic:   {"name": ..., "description": ..., "input_schema": {...}}
    """
    return [
        {
            "name": t["name"],
            "description": t.get("description", ""),
            "input_schema": t.get("inputSchema", {}),
        }
        for t in tools
    ]


def _call_mcp_tool(cmd: list[str], tool_name: str, tool_input: dict) -> str:
    """Call a named tool on an MCP server and return the concatenated text result."""
    result = _run_mcp_session(
        cmd,
        method="tools/call",
        params={"name": tool_name, "arguments": tool_input},
    )
    # MCP tool results are a list of typed content blocks
    content = result.get("content", [])
    return "\n".join(
        block["text"] for block in content if block.get("type") == "text"
    )


# ── Standalone: inspect the MCP tool schemas ─────────────────────────────────
# Run this directly to see what schemas the MCP servers expose.
# Compare these to the lean hand-crafted schemas in tools.py.

if __name__ == "__main__":
    print("\nFetching MCP tool schemas (first run downloads via npx)...")

    print("\n── Everything server tools ───────────────────────────────")
    everything_tools = get_everything_tool_schemas()
    for tool in everything_tools:
        print(f"\n  {tool['name']}")
        print(f"  Description: {tool['description'][:150]}")
        print(f"  Schema: {json.dumps(tool['input_schema'], indent=4)[:300]}")

    print("\n── Filesystem server tools ───────────────────────────────")
    fs_tools = get_filesystem_tool_schemas()
    for tool in fs_tools:
        print(f"\n  {tool['name']}")
        print(f"  Description: {tool['description'][:150]}")

    print(f"\n── Summary ───────────────────────────────────────────────")
    print(f"  Everything server: {len(everything_tools)} tool(s)")
    print(f"  Filesystem server: {len(fs_tools)} tool(s)")
    print(f"  Total MCP tools:   {len(everything_tools) + len(fs_tools)}")
    print(f"\n  Custom tools in tools.py: 3")
    print(f"  Run token_cost.py to compare token overhead.")
