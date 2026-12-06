# Tiny aggregate agent

A small, standalone learning example of an extensible agent. It reads
`input.txt`, aggregates the data, and writes `output.txt`.

- **Instructions live in markdown**: `agent.md` (the agent's brain) and
  `skills/*/SKILL.md` (procedures).
- **Deterministic work lives in Python tools**: `tools.py`.
- **A thin runtime** (`runtime.py`) loads the markdown as text into every LLM
  prompt, so the skills actually drive the work, and enforces the guardrails.

## Structure

```
tiny-aggregate-agent/
├── agent.py                  entry point: imports runtime.main and calls it
├── agent.md                  brain: role, mission, I/O, tools, loop, guardrails, how to extend
├── skills/
│   ├── aggregation/SKILL.md  SOP: inspect data, sum vs count vs avg, group_by, explain choice
│   └── file-io/SKILL.md      SOP: input format and bad lines, output format
├── runtime.py                loads markdown, loop, validation, ask_llm() SWAP POINT
├── tools.py                  read_input, aggregate, write_output (pure Python, no LLM)
├── input.txt                 sample data, `category,amount` per line
├── output.txt                written by a run
└── run.log                   captured stdout of a run
```

```
          agent.md + skills/*/SKILL.md   (loaded as text by runtime.py)
                          │
                          ▼
   ┌──────────── prompt = brain + skills + history ◄──────────┐
   │                                                          │
   ▼                                                          │
 ask_llm()  ──►  ONE JSON tool call  ──►  validate()  ──►  tools.py
  (LLM)      {"tool","args","reason"}     (runtime.py)    (Python)
                                                              │
                         repeat until "finish" ◄── result appended to history
```

## How to run

```sh
python3 agent.py              # prints the log to stdout
python3 agent.py > run.log    # same, captured to run.log
```

Requirements: Python 3 (stdlib only) and the Claude Code CLI at
`~/.npm-global/bin/claude`, used as the LLM via `claude -p <prompt>`. The code
holds no API keys. If the CLI fails or times out, or the LLM breaks a
guardrail, the agent stops with `[agent stopped] <reason>` and exit code 1.

## Who decides what

| Decision | Who | Based on |
|---|---|---|
| Which tool to call next | LLM | `agent.md`, the skills, history so far |
| How to aggregate (`group_by`, `operation`) | LLM | `skills/aggregation/SKILL.md` + the data `read_input` returned |
| Report title and which results to include | LLM | `skills/file-io/SKILL.md` + earlier `aggregate` results |
| When to stop | LLM (`finish`) | whether the mission in `agent.md` is done |
| Parsing input, skipping bad lines | Python (`tools.py`) | `input.txt` |
| All arithmetic | Python (`tools.py`) | parsed rows only; the LLM never supplies numbers |
| Rendering `output.txt` | Python (`tools.py`) | only values `aggregate` computed |
| Guardrails | Python (`runtime.py`) | max 10 steps, known tools only, exact argument names, no `finish` before a successful `write_output` |

`run_agent()` in `runtime.py` is generic: it has no fixed step order. Each
turn it builds the prompt, asks the LLM, parses one JSON call, validates it,
runs it, and appends the result to history.

## Tools

| Tool | Arguments | Returns |
|---|---|---|
| `read_input` | none | parsed lines, plus `skipped` (blank or bad lines, with reasons) |
| `aggregate` | `group_by`: `category`/`all`; `operation`: `sum`/`count`/`avg`/`min`/`max` | `result_id` and `{group: value}` |
| `write_output` | `title`, `results` (list of `result_id`s) | the exact text written to `output.txt` |
| `finish` | `summary` | stops the agent (handled by `runtime.py`) |

## How to extend

**Add a skill** (instructions only, no code):

1. Create `skills/<name>/SKILL.md` with a heading, a "Use when ..." line, and
   numbered steps.
2. Run `python3 agent.py`. `load_instructions()` in `runtime.py` loads every
   `skills/*/SKILL.md` into every prompt automatically.

**Add a tool** (new deterministic capability):

1. Write `def tool_<name>(state, args) -> dict` in `tools.py`. No LLM calls,
   no prompt text. Return `{"error": ...}` for recoverable problems.
2. Register it in `tools.TOOLS` as `"<name>": (tool_<name>, ("arg1", ...))`.
   The runtime then accepts it and checks its argument names.
3. Document it in the Tools table in `agent.md` so the LLM knows it exists.
4. Add or extend a skill that says when and how to use it.

## Swapping in a real LLM API

All LLM access goes through one function, `ask_llm(prompt) -> str`, in
`runtime.py`, marked `SWAP POINT`. Replace its body with an Anthropic/OpenAI
SDK or HTTP call and read the API key from an environment variable.

## Sample input (`input.txt`)

```
food,12.50
travel,120.00
books,18.99
food,8.25
travel,45.00
books,7.50
food,22.10
travel,300.00
food,5.75
books,32.00
```

## Sample output (`output.txt`)

The LLM picks the aggregation and the title, so the exact file can differ
between runs. With `sum` by `category`:

```
Total spending per category

sum by category:
  books: 58.49
  food: 48.60
  travel: 465.00
```
