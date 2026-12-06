# Skill: file-io

Use when reading the input file or writing the output file.

## Reading `input.txt`

1. Call `read_input` once, as the first step. It takes no arguments.
2. Expected format: one record per line, `category,amount`, for example
   `food,12.50`. The category is text; the amount is a decimal number.
3. Python skips lines it cannot use and lists them in `skipped`, with a line
   number and reason:
   - blank lines;
   - lines that do not have exactly two comma-separated fields;
   - lines whose amount is not a number.
4. If `skipped` is not empty, note it in the next `reason` (how many lines
   and why) and carry on with the parsed rows. Never repair or guess a
   skipped value.
5. If `rows_parsed` is 0 there is nothing to aggregate: `aggregate` will
   return an error and the run cannot succeed. Do not invent data.

## Writing `output.txt`

1. Call `write_output` only after at least one successful `aggregate`.
2. Arguments:
   - `title`: a short, plain title line describing the report, e.g.
     `"Total spending per category"`. No numbers in the title.
   - `results`: the list of `result_id`s to include, in the order to show.
3. Python renders the file; you never supply numbers. The format is:

   ```
   <title>

   <operation> by <group_by>:
     <group>: <value>
     <group>: <value>
   ```

   - a title line, then a blank line;
   - one block per result, headed like `sum by category:`;
   - groups sorted alphabetically, indented two spaces;
   - values with two decimals (`48.60`), except `count`, which is a whole
     number;
   - a blank line between blocks.
4. Check the `content` returned by `write_output`. If it looks right, call
   `finish` with a one-sentence summary quoting the values from `content`.
