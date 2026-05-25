"""
token_cost.py — Token Cost: Custom Tools vs. MCP Tools

WHAT THIS MEASURES:
  Tool schemas consume tokens before the agent does anything useful.
  This script uses Anthropic's token counting API to measure exactly
  how many tokens each approach costs.

WHY THIS MATTERS:
  Every tool in the catalogue is loaded into the context window on
  every agent call. At scale:
    - 3 custom tools: lean, targeted schemas you wrote yourself
    - MCP tools: verbose schemas from the server — you don't control the length
    - 60 MCP tools: potentially thousands of tokens before the agent acts

  This number is the concrete justification for the tool filter.
  If MCP schemas cost 3x more than custom ones, filtering 60 → 5 tools
  saves ~10x the overhead per call.

  This is also the PM metric that justifies the filter to a stakeholder:
  "Each agent call burns N extra tokens on tool schemas. At our scale,
  that's $X/month. The filter pays for itself in one day."

Run with:
  python3 token_cost.py
"""

import anthropic
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env", override=True)

from tools import TOOLS as CUSTOM_TOOLS
from tools_mcp import get_everything_tool_schemas, get_filesystem_tool_schemas


def count_tool_tokens(tools: list[dict], label: str) -> int:
    """
    Measure the exact token cost of a tool catalogue using Anthropic's
    count_tokens API.

    We pass a minimal placeholder message to get a baseline, then subtract
    it from the tool-loaded count to isolate the schema overhead alone.
    """
    client = anthropic.Anthropic()
    placeholder = [{"role": "user", "content": "x"}]

    with_tools = client.messages.count_tokens(
        model="claude-haiku-4-5-20251001",
        tools=tools,
        messages=placeholder,
    )
    without_tools = client.messages.count_tokens(
        model="claude-haiku-4-5-20251001",
        messages=placeholder,
    )

    tool_tokens = with_tools.input_tokens - without_tools.input_tokens
    tokens_per_tool = tool_tokens / len(tools) if tools else 0

    print(f"  {label}")
    print(f"    Total schema tokens: {tool_tokens}")
    print(f"    Avg tokens per tool: {tokens_per_tool:.0f}")
    return tool_tokens


def run_comparison():
    print(f"\n{'='*60}")
    print("Token Cost Comparison: Custom Tools vs. MCP Tools")
    print(f"{'='*60}")

    print("\n── Custom tool schemas (tools.py) ────────────────────────")
    custom_tokens = count_tool_tokens(
        CUSTOM_TOOLS, f"{len(CUSTOM_TOOLS)} hand-crafted tools"
    )

    print("\n── MCP tool schemas (via npx servers) ────────────────────")
    print("  Connecting to MCP servers (first run downloads via npx)...")
    everything_tools = get_everything_tool_schemas()
    fs_tools = get_filesystem_tool_schemas()
    mcp_tools = everything_tools + fs_tools
    mcp_tokens = count_tool_tokens(
        mcp_tools, f"{len(mcp_tools)} MCP tools (everything + filesystem servers)"
    )

    print("\n── Comparison ────────────────────────────────────────────")
    ratio = mcp_tokens / custom_tokens if custom_tokens else 0
    overhead = mcp_tokens - custom_tokens
    print(f"  Custom tools:      {custom_tokens:>5} tokens")
    print(f"  MCP tools:         {mcp_tokens:>5} tokens ({ratio:.1f}x)")
    print(f"  Extra overhead:    {overhead:>5} tokens per agent call")

    # Extrapolate to the 60-tool catalogue from the Week 5 quiz
    avg_mcp_per_tool = mcp_tokens / len(mcp_tools) if mcp_tools else 0
    sixty_tool_estimate = int(avg_mcp_per_tool * 60)
    print(f"\n  At 60 MCP tools (extrapolated): ~{sixty_tool_estimate} tokens/call")
    print(f"  That is before the agent reads a single message.")
    print(f"\n  This is why the tool filter matters.")


if __name__ == "__main__":
    run_comparison()
