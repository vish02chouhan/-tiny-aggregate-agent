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

import tools

HERE = os.path.dirname(os.path.abspath(__file__))
AGENT_SPEC = os.path.join(HERE, "agent.md")
SKILLS_GLOB = os.path.join(HERE, "skills", "*", "SKILL.md")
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
    agent_md, skills = load_instructions()
    print(f"[load] agent.md + skills: {', '.join(p for p, _ in skills)}")
    state = tools.new_state()
    history = []
    for step in range(1, MAX_STEPS + 1):
        prompt = build_prompt(agent_md, skills, history)  # Python: brain + skills + history
        name, args, reason = parse_tool_call(ask_llm(prompt))  # LLM: ONE tool call
        validate(name, args)                              # Python: guardrails
        print(f"[step {step}] LLM -> {name} {json.dumps(args)}")
        if reason:
            print(f"          reason: {reason}")
        if name == "finish":
            if not state["written"]:
                raise AgentError("LLM called finish before a successful write_output")
            print(f"[done] {args['summary']}")
            return
        result = tools.TOOLS[name][0](state, args)        # Python: execute tool
        print(f"          result: {json.dumps(result)}")
        history.append({"step": step, "tool": name, "args": args, "result": result})
    raise AgentError(f"max steps ({MAX_STEPS}) reached without finish")


def main():
    try:
        run_agent()
    except AgentError as e:
        print(f"[agent stopped] {e}")
        sys.exit(1)
