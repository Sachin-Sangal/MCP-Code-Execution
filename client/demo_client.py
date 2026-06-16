"""
client/demo_client.py  —  MCP Code Execution Demo  (Azure OpenAI)

Runs the SAME query in two modes and compares real token counts.

BASELINE mode:
  - All 4 tool schemas injected into GPT context upfront
  - GPT calls tools directly, raw JSON returned into context
  - Model reads everything

CODE EXECUTION mode  (as described in Anthropic engineering article):
  - Only 4 lightweight meta-tool schemas in context
  - GPT discovers tools via list_tool_files / read_tool_file (on demand)
  - GPT writes Python code → execute_code() runs it in sandbox
  - Only stdout (what the code prints) comes back to GPT
  - Raw data NEVER enters model context

Usage:
    python client/demo_client.py
    python client/demo_client.py --query "What are the top 3 budget items?"
"""

import asyncio
import json
import os
import sys
import argparse
import textwrap
from pathlib import Path
from typing import Any

from openai import AzureOpenAI
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from dotenv import load_dotenv

load_dotenv()


# ── Paths ──────────────────────────────────────────────────────────────────────
SERVER_SCRIPT = Path(__file__).parent.parent / "server" / "mcp_server.py"
MAX_TOKENS = 2048  # code execution mode may need more tokens to write code

# gpt-4o-mini Azure pricing
COST_INPUT_PER_1M = 0.165
COST_OUTPUT_PER_1M = 0.660

# ── Terminal colors ────────────────────────────────────────────────────────────
C = {
    "header": "\033[1;36m",
    "baseline": "\033[1;31m",
    "opt": "\033[1;32m",
    "yellow": "\033[1;33m",
    "dim": "\033[2m",
    "bold": "\033[1m",
    "reset": "\033[0m",
    "cyan": "\033[0;36m",
    "magenta": "\033[0;35m",
}


def c(key, text):
    return f"{C[key]}{text}{C['reset']}"


def sep(char="─", w=72):
    print(c("dim", char * w))


# ── Azure OpenAI client setup ─────────────────────────────────────────────────
def get_azure_client():
    endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
    api_key = os.environ.get("AZURE_OPENAI_API_KEY", "")
    deployment = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "")
    api_ver = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-02-15-preview")

    missing = [
        k
        for k, v in {
            "AZURE_OPENAI_ENDPOINT": endpoint,
            "AZURE_OPENAI_API_KEY": api_key,
            "AZURE_OPENAI_DEPLOYMENT": deployment,
        }.items()
        if not v
    ]

    if missing:
        print(c("baseline", "\n  Missing environment variables:"))
        for m in missing:
            print(f"    {m}")
        print()
        print("  export AZURE_OPENAI_ENDPOINT='https://<resource>.openai.azure.com'")
        print("  export AZURE_OPENAI_API_KEY='<key>'")
        print("  export AZURE_OPENAI_DEPLOYMENT='gpt-4o-mini'")
        sys.exit(1)

    return AzureOpenAI(
        azure_endpoint=endpoint, api_key=api_key, api_version=api_ver
    ), deployment


# ── Convert MCP tool schemas to OpenAI format ─────────────────────────────────
def to_openai_tools(mcp_tools):
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description or "",
                "parameters": t.inputSchema,
            },
        }
        for t in mcp_tools
    ]


# ── Core: run one query in one mode ───────────────────────────────────────────
async def run_query(
    query: str, mode: str, az_client: AzureOpenAI, deployment: str
) -> dict[str, Any]:
    """
    Starts MCP server in given mode, runs agentic loop, returns full telemetry.

    The agentic loop (works same for both modes):
      1. Send messages + tool definitions to GPT
      2. GPT returns tool_calls → we execute them via MCP → add results → repeat
      3. GPT returns finish_reason=stop → done

    What DIFFERS between modes is what happens inside each tool call:
      BASELINE:    tool returns raw JSON → all goes into GPT context
      CODE EXEC:   GPT first reads stubs, then writes code, sandbox runs it,
                   only print() output comes back → tiny context
    """
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_SCRIPT), "--mode", mode],
    )

    r = {
        "mode": mode,
        "query": query,
        "turns": [],  # each GPT call + tool result
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "tool_result_chars": 0,  # total chars that entered GPT context as tool results
        "final_response": "",
        "generated_code": None,  # only set in code_execution mode
    }

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            mcp_tools = (await session.list_tools()).tools
            openai_tools = to_openai_tools(mcp_tools)

            # Track schema tokens: how many chars are the tool definitions?
            schema_chars = sum(
                len(t.name)
                + len(t.description or "")
                + json.dumps(t.inputSchema).__len__()
                for t in mcp_tools
            )
            r["schema_chars"] = schema_chars

            messages = [
                {
                    "role": "system",
                    "content": (
                        "You are a helpful assistant with access to an enterprise knowledge base.\n"
                        + (
                            # Baseline: just answer
                            "Use the available tools to answer questions accurately."
                            if mode == "baseline"
                            # Code execution: guide the model to use the meta-tool pattern
                            else "You interact with tools via a virtual filesystem and code execution.\n"
                            "Steps:\n"
                            "1. Call list_tool_files() to see what tools exist\n"
                            "2. Call read_tool_file() for any tool you want to use\n"
                            "3. Write Python code and call execute_code(code) to run it\n"
                            "4. Only what you print() inside the code comes back to you.\n"
                            "Important: raw data stays in the sandbox — never in this conversation."
                        )
                    ),
                },
                {"role": "user", "content": query},
            ]

            turn_num = 0
            while True:
                turn_num += 1
                response = az_client.chat.completions.create(
                    model=deployment,
                    messages=messages,
                    tools=openai_tools,
                    max_tokens=MAX_TOKENS,
                )
                r["input_tokens"] += response.usage.prompt_tokens
                r["output_tokens"] += response.usage.completion_tokens

                choice = response.choices[0]
                msg = choice.message

                turn_info = {"turn": turn_num, "tool_calls": []}

                if choice.finish_reason == "tool_calls" and msg.tool_calls:
                    messages.append(msg)
                    for tc in msg.tool_calls:
                        fn_name = tc.function.name
                        fn_args = json.loads(tc.function.arguments)
                        mcp_result = await session.call_tool(fn_name, arguments=fn_args)
                        result_text = (
                            mcp_result.content[0].text if mcp_result.content else ""
                        )

                        # In code_execution mode, capture the generated code for display
                        if fn_name == "execute_code" and "code" in fn_args:
                            r["generated_code"] = fn_args["code"]

                        r["tool_result_chars"] += len(result_text)

                        turn_info["tool_calls"].append(
                            {
                                "tool": fn_name,
                                "args": fn_args,
                                "result_chars": len(result_text),
                                "result_preview": result_text[:200]
                                + ("..." if len(result_text) > 200 else ""),
                            }
                        )

                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "content": result_text,
                            }
                        )

                elif choice.finish_reason == "stop":
                    r["final_response"] = msg.content or ""
                    r["turns"].append(turn_info)
                    break
                else:
                    r["final_response"] = f"[unexpected: {choice.finish_reason}]"
                    break

                r["turns"].append(turn_info)

    r["total_tokens"] = r["input_tokens"] + r["output_tokens"]
    return r


# ── Print one mode's results ───────────────────────────────────────────────────
def print_result(r: dict, color_key: str, deployment: str):
    is_code = r["mode"] == "code_execution"
    label = "CODE EXECUTION MODE" if is_code else "BASELINE MODE"
    print(c(color_key, f"\n  ┌─ {label} {'─' * (50 - len(label))}┐"))

    # Show the agentic conversation turns
    print(c("bold", "\n  Conversation turns:"))
    for turn in r["turns"]:
        if not turn["tool_calls"]:
            continue
        print(c("dim", f"    Turn {turn['turn']}:"))
        for tc in turn["tool_calls"]:
            args_display = json.dumps(tc["args"])
            if len(args_display) > 80:
                args_display = args_display[:77] + "..."
            print(f"      → {c('cyan', tc['tool'])}({c('dim', args_display)})")
            print(
                f"        result: {tc['result_chars']:,} chars returned to GPT context"
            )
            if tc["tool"] == "execute_code":
                print(
                    c(
                        "magenta",
                        "        ↑ sandbox ran code, only stdout returned — raw data stayed inside",
                    )
                )

    # Show generated code if present
    if r.get("generated_code"):
        print()
        print(c("bold", "  Code GPT wrote and executed in sandbox:"))
        print(c("dim", "  " + "─" * 60))
        for line in r["generated_code"].strip().split("\n"):
            print(c("cyan", f"    {line}"))
        print(c("dim", "  " + "─" * 60))

    # Schema overhead
    print()
    print(c("bold", "  Context breakdown:"))
    print(f"    Tool schema overhead : {r['schema_chars']:,} chars injected upfront")
    print(
        f"    Tool result data     : {r['tool_result_chars']:,} chars returned into context"
    )

    # Token counts
    print()
    print(c("bold", "  Token usage  (real numbers from Azure OpenAI API):"))
    print(f"    Prompt tokens    : {r['input_tokens']:>6,}")
    print(f"    Completion tokens: {r['output_tokens']:>6,}")
    total_str = f"{r['total_tokens']:,}  ◄"
    print(f"    Total            : {c(color_key, total_str)}")

    # Final answer
    print()
    print(c("bold", "  GPT's answer:"))
    wrapped = textwrap.fill(
        r["final_response"], width=65, initial_indent="    ", subsequent_indent="    "
    )
    print(c("dim", wrapped))
    print(c(color_key, f"  └{'─' * 52}┘"))


# ── Final comparison table ─────────────────────────────────────────────────────
def print_summary(baseline: dict, opt: dict):
    sep("═")
    print(c("header", "\n  COMPARISON SUMMARY\n"))

    saved = baseline["total_tokens"] - opt["total_tokens"]
    pct = saved / baseline["total_tokens"] * 100 if baseline["total_tokens"] else 0
    char_saved = baseline["tool_result_chars"] - opt["tool_result_chars"]
    sch_saved = baseline["schema_chars"] - opt["schema_chars"]

    col = [26, 14, 14, 20]

    def row(*cells):
        print("  " + "".join(str(x).ljust(col[i]) for i, x in enumerate(cells)))

    row("Metric", "Baseline", "Code Exec", "Saving")
    row("─" * 24, "─" * 12, "─" * 12, "─" * 18)
    row(
        "Tool schema overhead",
        f"{baseline['schema_chars']:,} ch",
        f"{opt['schema_chars']:,} ch",
        f"−{sch_saved:,} chars",
    )
    row(
        "Tool result in context",
        f"{baseline['tool_result_chars']:,} ch",
        f"{opt['tool_result_chars']:,} ch",
        f"−{char_saved:,} chars",
    )
    row(
        "Prompt tokens",
        f"{baseline['input_tokens']:,}",
        f"{opt['input_tokens']:,}",
        f"−{baseline['input_tokens'] - opt['input_tokens']:,}",
    )
    row(
        "Completion tokens",
        f"{baseline['output_tokens']:,}",
        f"{opt['output_tokens']:,}",
        f"−{baseline['output_tokens'] - opt['output_tokens']:,}",
    )
    row(
        "TOTAL TOKENS",
        f"{baseline['total_tokens']:,}",
        f"{opt['total_tokens']:,}",
        c("opt", f"−{saved:,}  ({pct:.0f}% less)"),
    )

    # Cost
    def cost(r):
        return (
            r["input_tokens"] / 1_000_000 * COST_INPUT_PER_1M
            + r["output_tokens"] / 1_000_000 * COST_OUTPUT_PER_1M
        )

    bc, oc = cost(baseline), cost(opt)
    monthly = (bc - oc) * 50_000

    print()
    print(
        c(
            "bold",
            f"  Cost per query    :  baseline ${bc * 100:.5f}¢  →  code exec ${oc * 100:.5f}¢",
        )
    )
    print(
        c(
            "bold",
            f"  At 50,000 req/mo  :  baseline ${bc * 50000:.2f}  →  code exec ${oc * 50000:.2f}",
        )
    )
    print(
        c(
            "opt",
            f"\n  Monthly saving    :  ${monthly:.2f}  ({pct:.0f}% token reduction)\n",
        )
    )

    print(
        c(
            "dim",
            "  KEY INSIGHT: In code execution mode, the AI wrote Python code that fetched\n"
            "  and processed data inside a sandbox. Only the final print() output entered\n"
            "  GPT context. The raw records never left the sandbox.\n",
        )
    )
    sep("═")


# ── Main ───────────────────────────────────────────────────────────────────────
async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--query",
        default="Show me all pending approvals and tell me the total budget involved.",
    )
    args = parser.parse_args()
    az, dep = get_azure_client()

    sep("═")
    print(c("header", "\n  MCP CODE EXECUTION DEMO  —  Azure OpenAI / gpt-4o-mini"))
    print(c("dim", f"  Query : {args.query}\n"))
    sep("═")

    print(
        c(
            "yellow",
            "\n  [1/2] BASELINE — direct tool calls, raw results in context ...\n",
        )
    )
    baseline = await run_query(args.query, "baseline", az, dep)
    print_result(baseline, "baseline", dep)

    sep()

    print(
        c("yellow", "\n  [2/2] CODE EXECUTION — AI writes code, sandbox runs it ...\n")
    )
    optimized = await run_query(args.query, "code_execution", az, dep)
    print_result(optimized, "opt", dep)

    print_summary(baseline, optimized)


if __name__ == "__main__":
    asyncio.run(main())
