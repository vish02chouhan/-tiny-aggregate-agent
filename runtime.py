"""Thin runtime for the tiny aggregate agent.

All instructions live in markdown (agent.md + skills/*/SKILL.md). This file
only loads that text into every prompt, runs the loop and enforces guardrails:

    agent.md + skills + history -> LLM returns ONE JSON tool call
        -> Python validates name/args -> executes via tools.py
        -> result appended to history -> repeat until `finish`

Who decides what:
  * LLM    : which tool next, and how to aggregate (guided by the skills).
  * Python : validation, execution, ALL arithmetic, state, step limit.
"""

import glob
import json
import os
import subprocess
import sys
from datetime import datetime

import tools

HERE = os.path.dirname(os.path.abspath(__file__))
AGENT_SPEC = os.path.join(HERE, "agent.md")
SKILLS_GLOB = os.path.join(HERE, "skills", "*", "SKILL.md")
TRACE_PATH = os.path.join(HERE, "trace.log")
OUTPUT_PATH = os.path.join(HERE, "output.txt")
CLAUDE_BIN = os.path.expanduser("~/.npm-global/bin/claude")
MAX_STEPS = 10
LLM_TIMEOUT_S = 180

# `finish` is a control signal, not a tools.py tool. Its required args:
FINISH_ARGS = ("summary",)


class AgentError(Exception):
    """Stops the agent loudly with a clear reason."""


# ---------------------------------------------------------------------------
# Load the markdown brain AS TEXT. Every SKILL.md found is included, so adding
# a skill folder is enough to extend the agent; no code change needed.
# ---------------------------------------------------------------------------
def load_instructions():
    if not os.path.exists(AGENT_SPEC):
        raise AgentError(f"missing {AGENT_SPEC}")
    with open(AGENT_SPEC, encoding="utf-8") as f:
        agent_md = f.read()
    skill_paths = sorted(glob.glob(SKILLS_GLOB))
    if not skill_paths:
        raise AgentError(f"no skills found matching {SKILLS_GLOB}")
    skills = []
    for path in skill_paths:
        with open(path, encoding="utf-8") as f:
            skills.append((os.path.relpath(path, HERE), f.read()))
    return agent_md, skills


def build_prompt(agent_md, skills, history):
    skill_text = "\n\n".join(f"=== {path} ===\n{text}" for path, text in skills)
    hist = "\n".join(json.dumps(h) for h in history) or "(empty: this is the first step)"
    return (
        f"=== agent.md ===\n{agent_md}\n\n"
        f"SKILLS (follow these procedures):\n\n{skill_text}\n\n"
        f"HISTORY (your previous tool calls and their results, oldest first):\n{hist}\n\n"
        "Reply with ONLY one JSON object, no prose and no code fences:\n"
        '{"tool": "<tool name>", "args": {...}, "reason": "<why this step>"}'
    )


def prompt_sections(agent_md, skills, history):
    """Char counts of each prompt section, mirroring build_prompt exactly."""
    skill_blocks = [(path, f"=== {path} ===\n{text}") for path, text in skills]
    skill_text = "\n\n".join(block for _, block in skill_blocks)
    hist = "\n".join(json.dumps(h) for h in history) or "(empty: this is the first step)"
    footer = (
        "Reply with ONLY one JSON object, no prose and no code fences:\n"
        '{"tool": "<tool name>", "args": {...}, "reason": "<why this step>"}'
    )
    return {
        "agent_md": len(f"=== agent.md ===\n{agent_md}\n\n"),
        "skills": len(f"SKILLS (follow these procedures):\n\n{skill_text}\n\n"),
        "skills_each": [(path, len(block)) for path, block in skill_blocks],
        "history": len(
            f"HISTORY (your previous tool calls and their results, oldest first):\n{hist}\n\n"
        ),
        "footer": len(footer),
    }


# ---------------------------------------------------------------------------
# Trace log: human-readable record of every prompt, raw reply and step.
# Overwritten at the start of each run; flushed after every write.
# ---------------------------------------------------------------------------
class Trace:
    RULE = "=" * 78

    def __init__(self, path):
        self.f = open(path, "w", encoding="utf-8")

    def write(self, text=""):
        self.f.write(text + "\n")
        self.f.flush()

    def header(self, title):
        self.write(self.RULE)
        self.write(title)
        self.write(self.RULE)

    def close(self):
        self.f.close()


# ---------------------------------------------------------------------------
# LLM call.  >>> SWAP POINT <<<
# The ONLY function that talks to an LLM. Today it shells out to the Claude
# Code CLI (`claude -p`). To use a real API (Anthropic Messages API, OpenAI,
# ...), replace this body with an SDK/HTTP call that takes `prompt` and
# returns the reply text. Read API keys from env vars, never from files.
# ---------------------------------------------------------------------------
def ask_llm(prompt):
    if not os.path.exists(CLAUDE_BIN):
        raise AgentError(f"LLM CLI not found at {CLAUDE_BIN}")
    try:
        proc = subprocess.run(
            [CLAUDE_BIN, "-p", prompt],
            capture_output=True, text=True, timeout=LLM_TIMEOUT_S,
            stdin=subprocess.DEVNULL, cwd=HERE,
        )
    except subprocess.TimeoutExpired:
        raise AgentError(f"LLM call timed out after {LLM_TIMEOUT_S}s")
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[:500]
        raise AgentError(f"LLM CLI failed (exit {proc.returncode}): {detail}")
    reply = proc.stdout.strip()
    if not reply:
        raise AgentError("LLM returned an empty reply")
    return reply


def parse_tool_call(reply):
    # Take the outermost {...}; this also tolerates an accidental ```json fence.
    start, end = reply.find("{"), reply.rfind("}")
    if start == -1 or end == -1:
        raise AgentError(f"LLM reply is not JSON: {reply[:300]!r}")
    try:
        call = json.loads(reply[start:end + 1])
    except json.JSONDecodeError as e:
        raise AgentError(f"LLM reply is not valid JSON ({e}): {reply[:300]!r}")
    if not isinstance(call, dict):
        raise AgentError(f"tool call is not a JSON object: {call!r}")
    return call.get("tool"), call.get("args", {}), call.get("reason", "")


# ---------------------------------------------------------------------------
# Guardrail: known tools only, exact argument names.
# ---------------------------------------------------------------------------
def validate(name, args):
    known = {n: spec[1] for n, spec in tools.TOOLS.items()}
    known["finish"] = FINISH_ARGS
    if name not in known:
        raise AgentError(f"unknown tool {name!r}; allowed: {sorted(known)}")
    if not isinstance(args, dict):
        raise AgentError(f"args for {name} must be an object, got {args!r}")
    if set(args) != set(known[name]):
        raise AgentError(f"{name} expects args {sorted(known[name])}, got {sorted(args)}")


# ---------------------------------------------------------------------------
# Generic loop: no task-specific order here. The LLM decides, Python executes.
# ---------------------------------------------------------------------------
def run_agent():
    trace = Trace(TRACE_PATH)
    try:
        _run_agent(trace)
    except Exception as e:
        trace.write()
        trace.header("[agent stopped] ERROR")
        trace.write(f"{type(e).__name__}: {e}")
        raise
    finally:
        trace.write(f"\nend: {datetime.now().isoformat(timespec='seconds')}")
        trace.close()


def _run_agent(trace):
    trace.header("TRACE: tiny aggregate agent run")
    trace.write(f"start: {datetime.now().isoformat(timespec='seconds')}")
    agent_md, skills = load_instructions()
    print(f"[load] agent.md + skills: {', '.join(p for p, _ in skills)}")
    trace.write("\nfiles loaded:")
    trace.write(f"  {AGENT_SPEC}  ({len(agent_md)} chars)")
    for path, text in skills:
        trace.write(f"  {os.path.join(HERE, path)}  ({len(text)} chars)")
    trace.write()
    state = tools.new_state()
    history = []
    for step in range(1, MAX_STEPS + 1):
        prompt = build_prompt(agent_md, skills, history)  # Python: brain + skills + history
        sizes = prompt_sections(agent_md, skills, history)
        trace.header(f"STEP {step}")
        trace.write("Prompt breakdown (chars):")
        trace.write(f"  agent.md section : {sizes['agent_md']}")
        trace.write(f"  skills section   : {sizes['skills']}")
        for path, n in sizes["skills_each"]:
            trace.write(f"    - {path}: {n}")
        trace.write(f"  history section  : {sizes['history']}  ({len(history)} entries)")
        trace.write(f"  footer           : {sizes['footer']}")
        trace.write(f"  TOTAL prompt     : {len(prompt)}")
        trace.write()
        trace.write("--- PROMPT SENT TO LLM (exact) ---")
        trace.write(prompt)
        trace.write("--- END PROMPT ---")
        trace.write()
        reply = ask_llm(prompt)                           # LLM: ONE tool call
        trace.write("--- RAW LLM RESPONSE (exact) ---")
        trace.write(reply)
        trace.write("--- END RAW RESPONSE ---")
        trace.write()
        print(f"[trace] step {step} prompt/response logged to trace.log (prompt {len(prompt)} chars)")
        name, args, reason = parse_tool_call(reply)
        trace.write("Parsed tool call:")
        trace.write(f"  tool  : {name}")
        trace.write(f"  args  : {json.dumps(args)}")
        trace.write(f"  reason: {reason}")
        try:
            validate(name, args)                          # Python: guardrails
        except AgentError as e:
            trace.write(f"Validation: error: {e}")
            raise
        trace.write("Validation: ok")
        print(f"[step {step}] LLM -> {name} {json.dumps(args)}")
        if reason:
            print(f"          reason: {reason}")
        if name == "finish":
            if not state["written"]:
                raise AgentError("LLM called finish before a successful write_output")
            print(f"[done] {args['summary']}")
            trace.write(f"Finish summary: {args['summary']}")
            trace.write()
            trace.header("[done]")
            trace.write(f"{args['summary']}  (steps: {step})")
            if os.path.exists(OUTPUT_PATH):
                with open(OUTPUT_PATH, encoding="utf-8") as f:
                    trace.write(f"\n--- output.txt ---\n{f.read()}--- END output.txt ---")
            return
        result = tools.TOOLS[name][0](state, args)        # Python: execute tool
        print(f"          result: {json.dumps(result)}")
        trace.write(f"Tool result: {json.dumps(result)}")
        history.append({"step": step, "tool": name, "args": args, "result": result})
        trace.write(f"History after step {step} ({len(history)} entries):")
        for h in history:
            trace.write(f"  {json.dumps(h)}")
        trace.write()
    raise AgentError(f"max steps ({MAX_STEPS}) reached without finish")


def main():
    try:
        run_agent()
    except AgentError as e:
        print(f"[agent stopped] {e}")
        sys.exit(1)
