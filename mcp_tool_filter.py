"""
mcp_tool_filter.py — Tool Filter: Load Only What the Agent Needs

WHAT THIS DOES:
  Takes a user query + the full tool catalogue.
  Returns only the tools that are clearly needed for that query.
  Prevents tool sprawl: loading 60 tools when the agent needs 3.

WHY THIS MATTERS (Week 5 learning):
  Every tool schema in the catalogue burns tokens before the agent does
  anything useful. At 60 tools, that overhead compounds significantly.
  Worse: more tools in context degrades model tool selection quality —
  the agent gets confused and picks the wrong tool.

  The filter adds one Haiku call (cheap) to save many tokens per
  agent turn. At scale, this pays for itself quickly.

THE DECISION MECHANISM:
  An LLM reads the tool descriptions and reasons about which ones
  are clearly needed for the query — the same multi-step reasoning
  you'd use yourself. This is the LLM-as-filter pattern.

  Tradeoff vs. simpler approaches:
    - Keyword match: fast, zero cost, misses semantic relationships
    - Embedding similarity: semantic but adds retrieval infrastructure
    - LLM reasoning (this): most accurate, one extra Haiku call per query

System prompt written by Abhishek.

Run standalone to test:
  python3 mcp_tool_filter.py
"""

import json
import anthropic
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env", override=True)

FILTER_MODEL = "claude-haiku-4-5-20251001"

# System prompt written by Abhishek — reviewed and approved.
# Specifies: reasoning approach, output format (JSON list), confidence threshold, zero-match case.
FILTER_SYSTEM_PROMPT = """You are mcp_tool_filter, a function that receives two inputs — the current user query, and the tool catalogue that is available. It is not ideal to load the entire tool catalogue and give it access to agents because it eats up context window, and there are security concerns involved. Your job is to process the user query passed, and figure out, based on the query, what tools from the tool catalogue will be useful to get to the result. You will perform multi-step reasoning to generate the list.

Your output should be a JSON object with the following format:
[
  { "tool_name": "search_web", "reason": "..." },
  { "tool_name": "read_page_contents", "reason": "..." }
]
If you find no relevant tool, return an empty object []
When it comes to including tools, include only the ones that are clearly needed"""


def filter_tools(query: str, catalogue: list[dict]) -> list[dict]:
    """
    Filter the tool catalogue to only tools clearly needed for the query.

    Args:
        query: The user's research query (e.g. "Impact of AI on healthcare")
        catalogue: Full list of tool dicts in Anthropic format

    Returns:
        Subset of catalogue — only tools the filter decided are needed.
        Falls back to the full catalogue if parsing fails (safe default).
    """
    client = anthropic.Anthropic()

    # Summarise the catalogue: one line per tool (name + trimmed description)
    # The LLM doesn't need the full input_schema to reason about relevance
    catalogue_summary = "\n".join(
        f"- {tool['name']}: {tool['description'][:200]}"
        for tool in catalogue
    )

    user_message = f"""USER QUERY: {query}

TOOL CATALOGUE:
{catalogue_summary}"""

    response = client.messages.create(
        model=FILTER_MODEL,
        max_tokens=512,
        system=FILTER_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_message}]
    )

    raw = response.content[0].text.strip()

    # Models sometimes wrap JSON in markdown code fences (```json ... ```)
    # Strip them before parsing so json.loads doesn't fail on the backticks
    if raw.startswith("```"):
        raw = raw.split("```")[1]          # drop the opening fence + language tag
        if raw.startswith("json"):
            raw = raw[4:]                  # strip the "json" language hint
        raw = raw.strip()

    try:
        filtered = json.loads(raw)
    except json.JSONDecodeError:
        # If the LLM returns non-JSON, safe fallback is the full catalogue
        print("  [filter] Parse failed — falling back to full catalogue")
        return catalogue

    if not filtered:
        return []

    # Return full tool dicts for the names the filter selected
    selected_names = {item["tool_name"] for item in filtered}
    selected_tools = [tool for tool in catalogue if tool["name"] in selected_names]

    # Log what was selected and why
    print(f"\n  🔍 Tool filter: {len(selected_tools)}/{len(catalogue)} tools selected")
    for item in filtered:
        if item["tool_name"] in selected_names:
            print(f"     ✓ {item['tool_name']}: {item['reason'][:80]}")

    return selected_tools


# ── Standalone test ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    from tools import TOOLS

    test_queries = [
        "Impact of AI on healthcare research",
        "Summarise my saved notes on climate change",
    ]

    for query in test_queries:
        print(f"\n{'='*60}")
        print(f"Query: {query}")
        print(f"{'='*60}")
        selected = filter_tools(query, TOOLS)
        print(f"\nSelected tools: {[t['name'] for t in selected]}")
