"""Deterministic tools for the tiny aggregate agent.

Pure Python: no LLM calls, no prompt text, no goal text. The LLM picks which
tool to call and with which arguments; these functions do the actual work,
including ALL arithmetic. What the tools are *for* is documented in agent.md.

Every tool has the signature  tool_<name>(state, args) -> dict.
Return {"error": "..."} for a problem the LLM can fix on its next call.
"""

import os

HERE = os.path.dirname(os.path.abspath(__file__))
INPUT_FILE = os.path.join(HERE, "input.txt")
OUTPUT_FILE = os.path.join(HERE, "output.txt")

GROUP_BY = ("category", "all")
OPERATIONS = {
    "sum": sum,
    "count": len,
    "avg": lambda xs: sum(xs) / len(xs),
    "min": min,
    "max": max,
}


def new_state():
    """State lives in Python, never in the LLM."""
    return {
        "rows": None,     # [(category, amount)], set by read_input
        "results": {},    # result_id -> {"group_by", "operation", "values"}
        "written": False,  # True after a successful write_output
    }


def tool_read_input(state, args):
    if not os.path.exists(INPUT_FILE):
        return {"error": f"input file not found: {os.path.basename(INPUT_FILE)}"}
    with open(INPUT_FILE, encoding="utf-8") as f:
        raw = f.read().splitlines()
    rows, lines, skipped = [], [], []
    for n, line in enumerate(raw, 1):
        line = line.strip()
        if not line:
            skipped.append({"line": n, "reason": "blank line"})
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 2 or not parts[0]:
            skipped.append({"line": n, "text": line, "reason": "not `category,amount`"})
            continue
        try:
            amount = float(parts[1])
        except ValueError:
            skipped.append({"line": n, "text": line, "reason": "amount is not a number"})
            continue
        rows.append((parts[0], amount))
        lines.append(line)
    state["rows"] = rows
    return {"line_count": len(raw), "rows_parsed": len(rows),
            "lines": lines, "skipped": skipped}


def tool_aggregate(state, args):
    group_by, op = args["group_by"], args["operation"]
    if group_by not in GROUP_BY:
        return {"error": f"group_by must be one of {list(GROUP_BY)}"}
    if op not in OPERATIONS:
        return {"error": f"operation must be one of {list(OPERATIONS)}"}
    if state["rows"] is None:
        return {"error": "call read_input before aggregate"}
    if not state["rows"]:
        return {"error": "no usable rows in the input; nothing to aggregate"}
    groups = {}
    for category, amount in state["rows"]:
        key = category if group_by == "category" else "all"
        groups.setdefault(key, []).append(amount)
    values = {k: round(OPERATIONS[op](v), 2) for k, v in sorted(groups.items())}
    rid = len(state["results"]) + 1
    state["results"][rid] = {"group_by": group_by, "operation": op, "values": values}
    return {"result_id": rid, "group_by": group_by, "operation": op, "values": values}


def tool_write_output(state, args):
    # The LLM supplies only a title and result ids; Python renders the numbers,
    # so the file can only contain values aggregate actually computed.
    title, ids = args["title"], args["results"]
    if not isinstance(title, str) or not title.strip():
        return {"error": "title must be a non-empty string"}
    if not isinstance(ids, list) or not ids or not all(type(i) is int for i in ids):
        return {"error": "results must be a non-empty list of result_id ints"}
    missing = [i for i in ids if i not in state["results"]]
    if missing:
        return {"error": f"unknown result ids {missing}; known: {sorted(state['results'])}"}
    out = [title.strip(), ""]
    for rid in ids:
        r = state["results"][rid]
        out.append(f"{r['operation']} by {r['group_by']}:")
        for k, v in r["values"].items():
            shown = str(int(v)) if r["operation"] == "count" else f"{v:.2f}"
            out.append(f"  {k}: {shown}")
        out.append("")
    text = "\n".join(out).rstrip() + "\n"
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        f.write(text)
    state["written"] = True
    return {"written_to": os.path.basename(OUTPUT_FILE), "content": text}


# Registry: tool name -> (function, exact argument names).
# The runtime uses this to validate calls; agent.md documents the same tools.
# (`finish` is not a tool here: it is a control signal handled by runtime.py.)
TOOLS = {
    "read_input": (tool_read_input, ()),
    "aggregate": (tool_aggregate, ("group_by", "operation")),
    "write_output": (tool_write_output, ("title", "results")),
}
