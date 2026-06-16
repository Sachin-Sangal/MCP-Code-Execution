# MCP Code Execution Demo — Azure OpenAI

A working demo of the pattern described in the
[Anthropic engineering article on code execution with MCP](https://www.anthropic.com/engineering/code-execution-with-mcp).

---

## The core idea

```
BASELINE (how most MCP works today):
  GPT context ← ALL tool schemas loaded upfront (expensive)
  GPT calls filter_by_status("pending")
  MCP returns 3,000 chars of raw JSON  ← all enters GPT context
  GPT reads everything → answers
  Cost: ~600 tokens

CODE EXECUTION MODE (what this demo shows):
  GPT context ← only 4 lightweight meta-tool schemas (cheap)
  GPT calls list_tool_files() → sees "filter_by_status.py exists"
  GPT calls read_tool_file("...filter_by_status.py") → reads signature only
  GPT writes Python code and calls execute_code(code)
  Sandbox runs code internally, fetches data, computes result
  Only print() output (50 chars) returned to GPT  ← tiny context
  Raw JSON NEVER enters GPT context
  Cost: ~350 tokens  ✅
```

---

## Project structure

```
mcp-token-demo/
├── requirements.txt
├── data/
│   └── records.json              ← 10 sample enterprise documents
│
├── tools/servers/records_db/     ← Virtual filesystem (tool stubs)
│   ├── __init__.py               ← Index: lists all tools in this server
│   ├── search_documents.py       ← Stub: function signature only, no logic
│   ├── get_department_stats.py
│   ├── filter_by_status.py
│   └── get_top_budget_items.py
│
├── sandbox/
│   └── executor.py               ← Sandboxed Python runner
│                                    Provides real tool implementations
│                                    Restricts imports/network/file access
│                                    Returns only stdout to the model
│
├── server/
│   └── mcp_server.py             ← MCP server, two modes:
│                                    --mode baseline       (4 direct tools)
│                                    --mode code_execution (4 meta-tools)
│
└── client/
    └── demo_client.py            ← Runs both modes, prints comparison
```

---

## Setup

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

export AZURE_OPENAI_ENDPOINT="https://<resource>.openai.azure.com"
export AZURE_OPENAI_API_KEY="<your-key>"
export AZURE_OPENAI_DEPLOYMENT="gpt-4o-mini"
```

---

## Run the demo

```bash
# Default query
python client/demo_client.py

# Try different queries
python client/demo_client.py --query "What are the top 3 budget items?"
python client/demo_client.py --query "Search for AI and machine learning documents"
python client/demo_client.py --query "Show me all Engineering department records"
```

---

## What you'll see

### In baseline mode:
- All 4 tool schemas loaded into GPT context (shown as schema_chars)
- GPT calls e.g. `filter_by_status({"status":"pending"})` directly
- Full JSON of all matching records enters context (shown as result chars)
- High token count

### In code execution mode:
- Only 4 tiny meta-tool schemas in context
- GPT calls `list_tool_files()` to discover what exists
- GPT calls `read_tool_file("servers/records_db/filter_by_status.py")` — reads signature only
- GPT **writes Python code** like:
  ```python
  records = filter_by_status("pending")
  total = sum(r["amount"] for r in records)
  print(f"Found {len(records)} pending items")
  print(f"Total budget: ${total:,}")
  for r in records:
      print(f"  - {r['title']} ({r['department']}): ${r['amount']:,}")
  ```
- Sandbox runs that code, raw data stays inside, only print output returns
- Low token count ✅

---

## The sandbox

`sandbox/executor.py` runs AI-generated code in a restricted namespace:
- ✅ Can call MCP tool functions (search_documents, filter_by_status, etc.)
- ✅ Can use basic Python: print, len, sum, sorted, for loops, if/else
- ❌ No imports
- ❌ No file system access
- ❌ No network
- ❌ No os, subprocess, open()

This is the security model described in the Anthropic article.
