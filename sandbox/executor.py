"""
sandbox/executor.py

Runs AI-generated Python code in a restricted subprocess.
The AI writes code that calls MCP tools. This executor:
  1. Provides real implementations of MCP tools as Python functions
  2. Executes the AI's script in an isolated namespace
  3. Captures ONLY what the AI explicitly prints (stdout)
  4. Returns that stdout to the model — raw data never leaves the sandbox

This is the key insight from the Anthropic article:
  "Intermediate results stay in the execution environment.
   The agent only sees what you explicitly log or return."
"""

import json
import sys
import io
import traceback
from pathlib import Path

# Load the real data once
_DATA_PATH = Path(__file__).parent.parent / "data" / "records.json"
_RECORDS: list[dict] = json.loads(_DATA_PATH.read_text())


# ── Real MCP tool implementations ─────────────────────────────────────────────
# These live INSIDE the sandbox. The model never calls them directly.
# They are only available as Python functions inside executed scripts.

def _search_documents(query: str) -> list[dict]:
    q = query.lower()
    return [
        r for r in _RECORDS
        if q in r["title"].lower()
        or q in r["content"].lower()
        or q in r["department"].lower()
    ]

def _get_department_stats(department: str) -> list[dict]:
    return [r for r in _RECORDS if r["department"].lower() == department.lower()]

def _filter_by_status(status: str) -> list[dict]:
    return [r for r in _RECORDS if r["status"].lower() == status.lower()]

def _get_top_budget_items(top_n: int = 3) -> list[dict]:
    return sorted(_RECORDS, key=lambda r: r["amount"], reverse=True)[:top_n]


# ── Restricted builtins available to AI-written code ─────────────────────────
# We explicitly whitelist what the AI can use.
# No file I/O, no imports, no network, no os, no subprocess.
SAFE_BUILTINS = {
    "print": print,
    "len": len,
    "range": range,
    "sum": sum,
    "min": min,
    "max": max,
    "sorted": sorted,
    "enumerate": enumerate,
    "zip": zip,
    "map": map,
    "filter": filter,
    "list": list,
    "dict": dict,
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
    "round": round,
    "abs": abs,
    "isinstance": isinstance,
    "type": type,
    "repr": repr,
    "True": True,
    "False": False,
    "None": None,
}

# The MCP tools the AI can call in its code
SANDBOX_TOOLS = {
    "search_documents"    : _search_documents,
    "get_department_stats": _get_department_stats,
    "filter_by_status"    : _filter_by_status,
    "get_top_budget_items": _get_top_budget_items,
}


def execute(code: str) -> dict:
    """
    Execute AI-written code in a sandboxed namespace.

    Returns:
        {
            "stdout": str,        # what the AI printed — this goes to the model
            "error":  str | None, # any exception message
            "raw_data_touched": int  # total records the tools fetched (never sent to model)
        }
    """
    # Capture stdout
    captured = io.StringIO()
    old_stdout = sys.stdout
    sys.stdout = captured

    raw_data_touched = 0
    call_log = []  # track which tools were called and how much data they returned

    # Wrap each tool to count how much raw data it touched
    def make_tracked_tool(name, fn):
        def tracked(*args, **kwargs):
            result = fn(*args, **kwargs)
            nonlocal raw_data_touched
            touched = len(result) if isinstance(result, list) else 1
            raw_data_touched += touched
            call_log.append({"tool": name, "records_fetched": touched})
            return result
        return tracked

    namespace = {
        "__builtins__": SAFE_BUILTINS,
        **{name: make_tracked_tool(name, fn) for name, fn in SANDBOX_TOOLS.items()},
    }

    error = None
    try:
        exec(compile(code, "<ai_generated>", "exec"), namespace)
    except Exception as e:
        error = f"{type(e).__name__}: {e}"
        print(f"[sandbox error] {error}")
    finally:
        sys.stdout = old_stdout

    stdout = captured.getvalue().strip()
    return {
        "stdout"           : stdout,
        "error"            : error,
        "raw_data_touched" : raw_data_touched,
        "call_log"         : call_log,
    }
