# Skill: aggregation

Use when choosing the `group_by` and `operation` arguments for `aggregate`.

## Procedure

1. Inspect the data shape first. Call `aggregate` only after `read_input` has
   returned. Look at:
   - how many rows were parsed (`rows_parsed`) and how many were `skipped`;
   - which distinct categories appear and how often;
   - whether the second column is an amount (money, quantity) or an id.
2. Choose the operation from what the goal asks:
   - `sum`: the goal asks how much in total (e.g. "total spending per
     category"). This is the default for amounts.
   - `count`: the goal asks how many records or how often something happens.
   - `avg`: the goal asks for a typical or average value. Only meaningful
     when each group has several rows.
   - `min` / `max`: the goal asks for the smallest or largest single record.
3. Choose `group_by`:
   - `category` when the goal says "per category", "by category", "each", or
     when the data has more than one category and a breakdown is useful.
   - `all` when the goal asks for one overall number.
   - If unsure, prefer `category`; a breakdown is more useful than one total.
4. Keep it minimal. One aggregation that answers the goal is enough. Add a
   second one (e.g. `count` next to `sum`) only if it clearly adds meaning.
5. Explain the choice in the tool call's `reason`: name the data shape you
   saw (rows, categories) and why this operation and grouping answer the goal.
   Example: `"10 rows, 3 categories, amounts are money; the goal is spending
   per category, so sum by category."`
6. Never compute or adjust the numbers yourself. Use the `values` the tool
   returns as they are, and refer to them by `result_id`.
