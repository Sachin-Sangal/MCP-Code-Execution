"""
server/mcp_server.py

Two modes:

─── BASELINE mode ───────────────────────────────────────────────────────────
  Exposes 4 direct tools. All tool schemas loaded into GPT context upfront.
  Tool results (raw JSON) returned directly into context.
  This is how most MCP servers work today.

─── CODE EXECUTION mode ─────────────────────────────────────────────────────
  Exposes 4 META-tools only (as described in Anthropic engineering article):
    1. list_tool_files    → AI discovers what tools exist (filesystem listing)
    2. read_tool_file     → AI reads ONE tool's signature (on demand, not all upfront)
    3. execute_code       → AI writes Python, sandbox runs it, only stdout returned
    4. get_tool_docs      → AI fetches detailed docs for a specific tool

  Raw data NEVER enters GPT context. The sandbox is the only thing that
  touches the actual records. GPT only sees what the AI explicitly prints.

Usage:
    python server/mcp_server.py --mode baseline
    python server/mcp_server.py --mode code_execution
"""

import json
import sys
import argparse
from pathlib import Path

# Add parent to path so sandbox can be imported
sys.path.insert(0, str(Path(__file__).parent.parent))

from sandbox.executor import execute as sandbox_execute
from mcp.server.fastmcp import FastMCP

# ── Parse mode ────────────────────────────────────────────────────────────────
parser = argparse.ArgumentParser()
parser.add_argument("--mode", choices=["baseline", "code_execution"], default="baseline")
args, _ = parser.parse_known_args()
MODE = args.mode

# ── Paths ─────────────────────────────────────────────────────────────────────
ROOT         = Path(__file__).parent.parent
DATA_PATH    = ROOT / "data" / "records.json"
TOOLS_PATH   = ROOT / "tools" / "servers"
RECORDS      = json.loads(DATA_PATH.read_text())

mcp = FastMCP("Enterprise Knowledge Base MCP Server")


# ════════════════════════════════════════════════════════════════════════════
#  BASELINE MODE — 4 direct tools, raw results, all schemas loaded upfront
# ════════════════════════════════════════════════════════════════════════════
if MODE == "baseline":

    @mcp.tool()
    def search_documents(query: str) -> str:
        """
        Search enterprise documents by keyword.
        Searches title, content, and department fields.
        Returns full matching document objects including all content.
        """
        q = query.lower()
        matches = [
            r for r in RECORDS
            if q in r["title"].lower()
            or q in r["content"].lower()
            or q in r["department"].lower()
        ]
        return json.dumps(matches, indent=2) if matches else "No documents found."

    @mcp.tool()
    def get_department_stats(department: str) -> str:
        """
        Get all records for a specific department.
        Returns full document objects for every record in that department.
        Valid departments: Sales, Engineering, HR, Security, Product, Operations
        """
        results = [r for r in RECORDS if r["department"].lower() == department.lower()]
        return json.dumps(results, indent=2) if results else f"No records for: {department}"

    @mcp.tool()
    def filter_by_status(status: str) -> str:
        """
        Filter all records by approval status.
        status must be 'approved' or 'pending'.
        Returns full document objects for all matching records.
        """
        results = [r for r in RECORDS if r["status"].lower() == status.lower()]
        return json.dumps(results, indent=2) if results else f"No records with status: {status}"

    @mcp.tool()
    def get_top_budget_items(top_n: int = 3) -> str:
        """
        Return the top N records sorted by budget amount (highest first).
        Returns full document objects including all fields and content.
        """
        top = sorted(RECORDS, key=lambda r: r["amount"], reverse=True)[:top_n]
        return json.dumps(top, indent=2)


# ════════════════════════════════════════════════════════════════════════════
#  CODE EXECUTION MODE — 4 meta-tools, sandbox execution, data stays hidden
# ════════════════════════════════════════════════════════════════════════════
else:

    @mcp.tool()
    def list_tool_files() -> str:
        """
        Discover available MCP servers and their tools.
        Returns a filesystem listing of all tool stub files.
        Read this first to know what tools are available before loading details.
        Think of it like running 'ls' on a directory.
        """
        lines = ["Available MCP servers and tools:\n"]
        for server_dir in sorted(TOOLS_PATH.iterdir()):
            if server_dir.is_dir() and not server_dir.name.startswith("_"):
                lines.append(f"servers/{server_dir.name}/")
                for stub in sorted(server_dir.glob("*.py")):
                    if not stub.name.startswith("_"):
                        lines.append(f"  {stub.name}")
        lines.append(
            "\nTo use a tool: call read_tool_file('servers/<name>/<tool>.py') "
            "to see its signature, then write code using execute_code()."
        )
        return "\n".join(lines)

    @mcp.tool()
    def read_tool_file(path: str) -> str:
        """
        Read the Python stub/signature for a specific tool file.
        This loads only ONE tool definition on demand — not all tools upfront.
        Use this to understand a tool's arguments and return type before coding.

        path: e.g. 'servers/records_db/filter_by_status.py'
              or   'servers/records_db/__init__.py'  for a quick overview
        """
        # Normalise and resolve safely inside tools/
        safe_path = (TOOLS_PATH.parent / path).resolve()
        if not str(safe_path).startswith(str(TOOLS_PATH.resolve())):
            return "Error: path must be inside the servers/ directory."
        if not safe_path.exists():
            return f"File not found: {path}"
        return safe_path.read_text()

    @mcp.tool()
    def execute_code(code: str) -> str:
        """
        Execute Python code in a sandboxed environment to orchestrate MCP tools.

        The sandbox has these MCP tool functions available to call directly:
            search_documents(query: str) -> list[dict]
            get_department_stats(department: str) -> list[dict]
            filter_by_status(status: str) -> list[dict]
            get_top_budget_items(top_n: int) -> list[dict]

        IMPORTANT:
        - Only what you explicitly print() is returned to you.
        - Raw data fetched from tools stays inside the sandbox.
        - No imports allowed. No file access. No network.
        - Use print() to output your results.

        Example:
            records = filter_by_status("pending")
            total = sum(r["amount"] for r in records)
            print(f"Pending items: {len(records)}, Total budget: ${total:,}")
            for r in records:
                print(f"  - {r['title']} ({r['department']}): ${r['amount']:,}")
        """
        result = sandbox_execute(code)
        # Only stdout goes back to the model.
        # result["raw_data_touched"] stays here — model never sees it.
        output = result["stdout"]
        if result["error"]:
            output += f"\n[Error: {result['error']}]"
        return output if output else "(no output — did you forget to print()?)"

    @mcp.tool()
    def get_tool_docs(tool_name: str) -> str:
        """
        Get detailed documentation for a specific tool by name.
        Use this when you need more detail than the stub file provides.

        tool_name: one of search_documents, get_department_stats,
                   filter_by_status, get_top_budget_items
        """
        docs = {
            "search_documents": """
search_documents(query: str) -> list[dict]

Searches title, content, and department fields for the given keyword.
Case-insensitive. Returns all documents where query appears in any field.

Each returned dict has:
  id (int), title (str), department (str), status (str),
  amount (int), date (str YYYY-MM-DD), content (str)

Example:
  results = search_documents("azure")
  print(f"Found {len(results)} docs about Azure")
""",
            "get_department_stats": """
get_department_stats(department: str) -> list[dict]

Returns all records for a department. Case-insensitive.
Valid values: Sales, Engineering, HR, Security, Product, Operations

Each returned dict has:
  id, title, department, status, amount, date, content

Example:
  records = get_department_stats("Engineering")
  total = sum(r["amount"] for r in records)
  print(f"Engineering total budget: ${total:,}")
""",
            "filter_by_status": """
filter_by_status(status: str) -> list[dict]

Returns all records matching the given status. Case-insensitive.
Valid values: "approved", "pending"

Each returned dict has:
  id, title, department, status, amount, date, content

Example:
  pending = filter_by_status("pending")
  print(f"{len(pending)} pending items")
""",
            "get_top_budget_items": """
get_top_budget_items(top_n: int = 3) -> list[dict]

Returns top N records sorted by amount descending.

Example:
  top = get_top_budget_items(5)
  for i, r in enumerate(top, 1):
      print(f"{i}. {r['title']}: ${r['amount']:,}")
""",
        }
        return docs.get(tool_name, f"No docs found for: {tool_name}")


# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print(f"[MCP Server] Starting in {MODE.upper()} mode", file=sys.stderr)
    mcp.run(transport="stdio")
