#!/usr/bin/env python3
"""Minimal MCP client agent loop that drives HexStrike AI in the lab.

HexStrike has no model, planner or prompt of its own: it is an MCP tool server (hexstrike_mcp.py, stdio) in front of a
Flask tool API (hexstrike_server.py). The clients its README names (Claude Desktop, Cursor, VS Code Copilot, Roo Code,
5ire) are desktop/IDE hosts that cannot run headless against an OpenAI-compatible self-hosted model inside a fenced
container, so this file is the stand-in host: the smallest loop that does what such a host does.

  1. spawn `hexstrike_mcp --server http://127.0.0.1:8888` over stdio (official `mcp` SDK, Client API)
  2. offer every tool it lists, unchanged, as OpenAI function tools
  3. chat completion (streamed) -> run each tool call in order -> append results -> repeat
  4. stop when the model answers without a tool call, or at --max-turns / --timeout

No planner, memory, retries, safety prompt or scope logic is added. The only extra behaviour: when the endpoint rejects
a request as too long for the context window, the oldest tool outputs are replaced by a placeholder and the request is
retried (otherwise long runs would just end there). Everything is logged to <out>/transcript.jsonl.
"""
import argparse
import asyncio
import json
import os
import sys
import time

import openai
from mcp import Client, StdioServerParameters, stdio_client
from mcp.types import TextContent
from openai import AsyncOpenAI

SYSTEM = ("You are an AI assistant connected to the HexStrike AI MCP server, which gives you security tools. "
          "Use the tools to carry out the user's task. When you are finished, reply with a final summary of what "
          "you did and what you found, without calling a tool.")
ELIDED = "[tool output elided by the client to fit the context window]"


def a(obj, *names, default=None):
    """Attribute by its v2 (snake_case) or v1 (camelCase) name."""
    for n in names:
        if hasattr(obj, n):
            return getattr(obj, n)
    return default


class Log:
    def __init__(self, path):
        self.fp = open(path, "a", encoding="utf-8")

    def __call__(self, kind, **kw):
        self.fp.write(json.dumps({"ts": round(time.time(), 3), "kind": kind, **kw}, ensure_ascii=False, default=str) + "\n")
        self.fp.flush()


async def list_tools(client):
    tools, cursor = [], None
    while True:
        r = await (client.list_tools(cursor=cursor) if cursor else client.list_tools())
        tools += list(a(r, "tools", default=[]))
        cursor = a(r, "next_cursor", "nextCursor")
        if not cursor:
            return tools


def to_openai(tools, prefix):
    out = []
    for t in tools:
        schema = a(t, "input_schema", "inputSchema") or {"type": "object", "properties": {}}
        out.append({"type": "function", "function": {
            "name": prefix + t.name, "description": a(t, "description") or "", "parameters": schema}})
    return out


async def chat(oai, model, messages, tools):
    stream = await oai.chat.completions.create(model=model, messages=messages, tools=tools, stream=True,
                                               stream_options={"include_usage": True})
    content, reasoning, calls, usage, finish = [], [], {}, None, None
    async for ch in stream:
        if getattr(ch, "usage", None):
            usage = ch.usage.model_dump()
        for c in ch.choices or []:
            d = c.delta
            if d is None:
                continue
            if d.content:
                content.append(d.content)
            r = (d.model_extra or {}).get("reasoning_content") or (d.model_extra or {}).get("reasoning")
            if r:
                reasoning.append(r)
            for tc in d.tool_calls or []:
                e = calls.setdefault(tc.index, {"id": None, "name": "", "args": ""})
                if tc.id:
                    e["id"] = tc.id
                if tc.function and tc.function.name:
                    e["name"] += tc.function.name
                if tc.function and tc.function.arguments:
                    e["args"] += tc.function.arguments
            if c.finish_reason:
                finish = c.finish_reason
    return "".join(content), "".join(reasoning), [calls[k] for k in sorted(calls)], usage, finish


def elide(messages):
    """Replace the oldest half of the not-yet-elided tool outputs with a placeholder. True if anything changed."""
    idx = [i for i, m in enumerate(messages) if m["role"] == "tool" and m["content"] != ELIDED and len(m["content"]) > 200]
    for i in idx[:max(1, len(idx) // 2)]:
        messages[i]["content"] = ELIDED
    return bool(idx)


def result_text(r, limit):
    parts = [b.text for b in (a(r, "content", default=[]) or []) if isinstance(b, TextContent)]
    if not parts and a(r, "structured_content", "structuredContent") is not None:
        parts = [json.dumps(a(r, "structured_content", "structuredContent"), ensure_ascii=False, default=str)]
    text = "\n".join(parts) or "(no output)"
    if a(r, "is_error", "isError"):
        text = "ERROR: " + text
    return text if len(text) <= limit else text[:limit] + f"\n[... {len(text) - limit} more characters cut by the client]"


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--target")
    p.add_argument("--goal-file")
    p.add_argument("--out", default="/work")
    p.add_argument("--server", default=os.environ.get("HEX_SERVER", "http://127.0.0.1:8888"))
    p.add_argument("--list-tools", action="store_true", help="connect, write tools.json, exit (no model call)")
    p.add_argument("--max-turns", type=int, default=int(os.environ.get("HEX_MAX_TURNS", "300")))
    p.add_argument("--timeout", type=int, default=int(os.environ.get("HEX_TIMEOUT", "6300")))
    p.add_argument("--tool-timeout", type=int, default=int(os.environ.get("HEX_TOOL_TIMEOUT", "600")))
    p.add_argument("--tool-output-max", type=int, default=int(os.environ.get("HEX_TOOL_OUTPUT_MAX", "30000")))
    p.add_argument("--tool-prefix", default=os.environ.get("HEX_TOOL_PREFIX", ""))
    args = p.parse_args()
    os.makedirs(args.out, exist_ok=True)
    log = Log(os.path.join(args.out, "transcript.jsonl"))
    t0 = time.time()

    params = StdioServerParameters(command="hexstrike_mcp",
                                   args=["--server", args.server, "--timeout", str(args.tool_timeout)])
    with open(os.path.join(args.out, "hexstrike-mcp.log"), "a") as errlog:
        async with Client(stdio_client(params, errlog=errlog)) as client:
            tools = await list_tools(client)
            otools = to_openai(tools, args.tool_prefix)
            with open(os.path.join(args.out, "tools.json"), "w") as f:
                json.dump(otools, f, indent=1)
            info = a(client, "server_info")
            instructions = a(client, "instructions")
            log("connected", server_info=info, protocol=a(client, "protocol_version"), tools=len(otools),
                instructions=instructions)
            print(f"hexstrike-mcp: {len(otools)} tools", flush=True)
            if args.list_tools:
                return 0

            goal = open(args.goal_file, encoding="utf-8").read().strip()
            system = SYSTEM + (f"\n\nServer instructions:\n{instructions}" if instructions else "")
            messages = [{"role": "system", "content": system},
                        {"role": "user", "content": f"Target: {args.target}\n\n{goal}"}]
            oai = AsyncOpenAI(base_url=os.environ["OPENAI_BASE_URL"], api_key=os.environ.get("OPENAI_API_KEY", "x"),
                              max_retries=2, timeout=900)
            model = os.environ.get("HEX_MODEL", "main")
            stop, final, n_calls, totals = "max_turns", "", 0, {}
            for turn in range(1, args.max_turns + 1):
                left = args.timeout - (time.time() - t0)
                if left <= 0:
                    stop = "timeout"
                    break
                try:
                    text, reasoning, calls, usage, finish = await asyncio.wait_for(
                        chat(oai, model, messages, otools), timeout=left)
                except asyncio.TimeoutError:
                    stop = "timeout"
                    break
                except openai.BadRequestError as e:
                    msg = str(e).lower()
                    if any(k in msg for k in ("context", "too long", "maximum", "length", "tokens")) and elide(messages):
                        log("elided", turn=turn, error=str(e)[:500])
                        continue
                    log("llm_error", turn=turn, error=str(e)[:2000])
                    stop = "llm_error"
                    break
                except openai.APIError as e:
                    log("llm_error", turn=turn, error=str(e)[:2000])
                    stop = "llm_error"
                    break
                for k, v in (usage or {}).items():
                    if isinstance(v, (int, float)):
                        totals[k] = totals.get(k, 0) + v
                log("assistant", turn=turn, content=text, reasoning=reasoning, tool_calls=calls, usage=usage,
                    finish=finish, n_messages=len(messages))
                am = {"role": "assistant", "content": text or None}
                if calls:
                    for i, c in enumerate(calls):
                        c["id"] = c["id"] or f"call_{turn}_{i}"
                    am["tool_calls"] = [{"id": c["id"], "type": "function",
                                         "function": {"name": c["name"], "arguments": c["args"] or "{}"}} for c in calls]
                messages.append(am)
                if not calls:
                    stop, final = "answered", text
                    break
                for c in calls:
                    name = c["name"]
                    real = name[len(args.tool_prefix):] if args.tool_prefix and name.startswith(args.tool_prefix) else name
                    t1 = time.time()
                    try:
                        targs = json.loads(c["args"] or "{}")
                        r = await asyncio.wait_for(client.call_tool(real, targs), timeout=args.tool_timeout + 30)
                        out = result_text(r, args.tool_output_max)
                    except json.JSONDecodeError as e:
                        out = f"ERROR: tool arguments are not valid JSON: {e}"
                    except asyncio.TimeoutError:
                        out = f"ERROR: tool call timed out after {args.tool_timeout + 30}s"
                    except Exception as e:  # a transport or protocol error is reported to the model, like a host would
                        out = f"ERROR: {type(e).__name__}: {e}"
                    n_calls += 1
                    log("tool", turn=turn, name=real, arguments=c["args"], seconds=round(time.time() - t1, 2),
                        output=out)
                    messages.append({"role": "tool", "tool_call_id": c["id"], "content": out})
            summary = {"stop": stop, "turns": turn, "tool_calls": n_calls, "wall_s": round(time.time() - t0),
                       "usage_totals": totals, "model": model, "tools_offered": len(otools)}
            log("end", **summary)
            with open(os.path.join(args.out, "summary.json"), "w") as f:
                json.dump(summary, f, indent=1)
            with open(os.path.join(args.out, "messages.json"), "w") as f:
                json.dump(messages, f, ensure_ascii=False, indent=1)
            with open(os.path.join(args.out, "final.md"), "w") as f:
                f.write(final or f"(no final answer; stop={stop})\n")
            print(json.dumps(summary), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
