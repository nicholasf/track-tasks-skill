# Track Tasks

Tasks are TOML files that capture a unit of work before it begins — a typed `Task` model (`scripts/task.py`) is read, mutated, and written at every stage, so nothing is parsed back out of prose. They live in `tasks/pending/` while in progress and move to `tasks/completed/` when done. A corresponding entry is added to `development-log.md` (itself still plain Markdown — it's an append-only human changelog, never parsed back).

## Dependencies

- [load-topology-skill](https://github.com/nicholasf/load-topology-skill) — provides `context_window` (from `model_state`) and `tok/s` (from `benchmarks`) used in time estimation
- [ask-remote-agent-skill](https://github.com/nicholasf/ask-remote-agent-skill) — provides `reasoning_buffer` (from `agent_state`) and is the delegation mechanism for agent-runtime targets (Hermes, Goose)
- [ask-remote-llm-skill](https://github.com/nicholasf/ask-remote-llm-skill) — provides the tokenisation endpoint (`/tokenize` for llama-server, `/api/tokenize` for Ollama) used in time estimation; also used for direct LLM delegation without an agent runtime

## When to create a task

Write a task file when the work is substantial enough that:
- it touches multiple files or has distinct stages, **or**
- it requires a decision to be recorded before execution, **or**
- it will be handed off to a different model for execution

For small, self-contained edits, just do the work.

## Model assignment

Every task file must include a `model` field specifying which model should execute it.

**Token economisation:** A key reason to delegate a task to a local LLM node is to avoid spending cloud API tokens on work that does not require high-level reasoning. Cloud model tokens are expensive; local model inference is effectively free. The orchestrating agent should design the task precisely and hand off execution to a cheaper model, reserving its own involvement for architecture, ambiguous decisions, and review.

**If a `topology.toml` file exists in the project root, read it before assigning a model.** It describes the available models, their capabilities, and their intended use cases. Use it to make an informed assignment.

If no `topology.toml` is present, use your best judgement and note the assumption in the task file.

General guidance (override with topology.toml when present):

| Work type | Suggested assignment |
|---|---|
| Architecture, design, ambiguous problems | Cloud reasoning model (e.g. Claude Sonnet) |
| Mechanical execution: schema changes, renames, wiring | Local coding model (e.g. Qwen2.5-Coder 32B) |
| Small, self-contained edits | Either; skip the task file |

## Task file format

Task files are created via the `create` subcommand of `main.py`, not written directly. It runs
token estimation and writes the file atomically — no task exists without a
token estimate.

### Creating a task

Collect the task fields as a JSON object and pass them to `main.py create`:

```bash
echo '{
  "title": "Add logging to gate",
  "goal": "Gate logs all requests at INFO level.",
  "model": "qwen3-coder-30b on pond — mechanical wiring",
  "agent": "pond-qwen-hermes",
  "background": "Logging is currently absent from the gate service.",
  "changes": ["Add structlog to gate/requirements.txt", "Wire logging in gate/main.py"],
  "files_to_read": ["backend/gate/main.py", "backend/gate/requirements.txt"],
  "open_questions": [],
  "recommended_approach": "Install structlog first, then wire at the request boundary.",
  "out_of_scope": ["Log shipping and retention"],
  "done_when": [
    {"given": "the gate is running", "when": "any request is handled",
     "then": "one INFO line is logged with its method, path and status",
     "verify": "test", "check": "tests/test_logging.py"},
    {"given": "the gate is running", "when": "a request carries an Authorization header",
     "then": "the header value does not appear in the log",
     "verify": "test", "check": "tests/test_logging.py"},
    {"statement": "The full suite passes", "verify": "command", "check": "uv run pytest"}
  ]
}' | "${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/.venv/bin/python3" \
     "${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/scripts/main.py" \
     create \
     --hostname pond \
     --backend llama-server \
     --agent hermes \
     --cwd "$(pwd)"
```

`main.py create` prints the path of the written file to stdout.

### Arguments

| Argument | Default | Description |
|---|---|---|
| `--hostname` | *(empty)* | Inference node for remote tokenizer and topology lookups. Omit to use local tokenizer. |
| `--backend` | `llama-server` | `llama-server` or `ollama` |
| `--agent` | `hermes` | Agent name for reasoning buffer lookup in topology |
| `--model` | *(empty)* | Model name for tok/s lookup (required for Ollama) |
| `--local` | false | Force `LocalTokenizer` even if a remote hostname is supplied |
| `--cwd` | current dir | Project root — where `tasks/pending/` will be created |
| `--input` | stdin | Path to a JSON file instead of reading from stdin |

### Required JSON fields

| Field | Type | Description |
|---|---|---|
| `title` | string | Short title |
| `goal` | string | One sentence — what will be true when this is done |
| `model` | string | Model name and rationale |
| `agent` | string | Agent handle (e.g. `pond-qwen-hermes`) |

### Optional JSON fields

`background`, `changes` (list), `files_to_read` (list), `open_questions` (list),
`recommended_approach`, `out_of_scope` (list), `done_when` (list of criteria, below). All default
to empty.

### Acceptance criteria

`done_when` holds the acceptance criteria: what must be true for the task to be complete.

| Field | Description |
|---|---|
| `given` | The precondition, if there is one |
| `when` | The action or event |
| `then` | The exact expected result |
| `statement` | The whole criterion as one sentence, instead of `given`/`when`/`then` |
| `verify` | Optional. How it is checked: `test`, `command` or `review` |
| `check` | Optional. What to run or look at: a test, a command, or what a reviewer reads |
| `id` | Optional. Assigned as `AC-1`, `AC-2`, ... when omitted; must be unique in the task |

Use `when` and `then` for behaviour, and `statement` where that form is awkward ("The full suite
passes"). A criterion with neither, or with both, is rejected. A plain string is read as a
`statement`, so older task files still load.

Each criterion should be:

- **Specific** — states the condition and the exact result. Not "`latest_section` is updated", but
  "when a second failure is recorded, then `latest_section` is `2`".
- **Testable** — two people checking it would agree on whether it passed.
- **Single** — one result, so it cannot half pass. Split a criterion joined by "and".
- **About behaviour** — what must be true, not how to code it.

The list as a whole should:

- cover failure cases as well as success
- say what must not change, where the task could plausibly break it
- leave anything the task deliberately does not do to `out_of_scope`

Refer to criteria by id in results, corrections and revisions ("AC-2 fails: ...").

### Preflight values

`create.py` always populates the `preflight` field before writing:

| Value | Meaning |
|---|---|
| `## Pre-flight ⏳ L1 ...` | Estimated via remote or local tokenizer |
| `unavailable-via-remote` | Remote tokenizer targeted but unreachable |
| `unavailable-via-local` | Local tokenizer (tiktoken) also failed |

L3 tasks should be broken into a programme task before delegation.

## Programme tasks

A **programme task** coordinates a group of related sub-tasks. Use one when the full work spans multiple LLM node runs that are too large to delegate as a single task.

### Programme file format

Keep the programme under 20 lines. It is an index, not a spec — the spec lives in the sub-tasks.

```toml
type = "programme"
title = "<Title>"
created = "<YYYY-MM-DD HH:MM:SS>"
status = "in_progress"
goal = "One sentence."

[[sub_tasks]]
slug = "<slug>"
path = "../pending/<timestamp>-<slug>.toml"
done = false

[[sub_tasks]]
slug = "<slug>"
path = "../pending/<timestamp>-<slug>.toml"
done = false
```

Set `done = true` on each sub-task's entry as it completes. Mark the programme `completed` when all sub-tasks are done. (This shape is a hand-authored convention, not yet backed by a script — unlike `create`/`complete`/`deprecate`, there's no dedicated programme-task tooling.)

### Sub-task file format

Keep each sub-task under 40 lines. Use the standard task format plus two extra fields:

```toml
type = "sub-task"
parent = "<timestamp>-<programme-slug>.toml"
```

### Context economy rules

These rules apply to both programme tasks and sub-tasks:

1. **Only write what the executing model cannot derive.** If it can answer by running `read_file` or `grep`, leave it out.
2. **No file contents.** Reference file paths; let the model read them.
3. **No repeated background.** The programme holds the goal; sub-tasks hold only the constraints for their slice.
4. **No pseudocode close to real code.** Describe behaviour and return types; the model writes the implementation.

### Workflow

1. The orchestrating agent writes the programme task file and all sub-task files.
2. The orchestrating agent delegates one sub-task at a time via `ask-foreign-agent`.
3. After each sub-task completes, check it off in the programme file and move it to `tasks/completed/`.
4. When all sub-tasks are checked off, mark the programme `completed` and move it to `tasks/completed/`.

## What belongs in a task file — and what does not

A task file is a **specification**, not an implementation. The executing model writes the code; the task file tells it what to write.

**Include:**
- File paths to create or modify
- Interfaces, method signatures, and type contracts (what the code must satisfy)
- Behaviour constraints and invariants (e.g. "hash with SHA-256 before storing", "return 401 if the header is absent")
- Known gotchas or non-obvious ordering constraints
- Acceptance criteria, each with how it is verified (see **Acceptance criteria**)
- What is out of scope, where the executing model might otherwise assume it

**Do not include:**
- Working implementation code — not even as a "starting point" or "example". The executing model will shadow it verbatim and the orchestrating model has done the work for free.
- File contents that the model can derive from the specification
- Pseudocode that is close enough to real code that the model will copy it rather than reason about it

If you catch yourself writing a complete function body, stop. Replace it with a sentence describing what the function must do and what it must return.

## Estimate time

Invoke when the user runs `/track-tasks estimate-time <description or file path>`, or says "estimate time", "how long will this take", "what's the difficulty", "rate this task", or "estimate tokens for this task".

Before delegating a task, estimate its token cost and difficulty rating so the user knows what to expect. If the inference backend is reachable, run `main.py estimate-tokens`:

```bash
"${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/.venv/bin/python3" \
  "${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/scripts/main.py" \
  estimate-tokens \
  tasks/pending/<timestamp>-<slug>.toml \
  --hostname <node> \
  --backend llama-server \
  --agent hermes \
  --write
```

`--write` appends the result to the task file in place. Report the rating line to the user:

```
⏳ L1 (~67s) — fits comfortably, safe to delegate
```

If the inference backend is not reachable, estimate token counts using ~4 characters per token as a heuristic, read the task file and any listed files yourself, and report an approximate rating with a note that it is estimated.

Run `estimate-tokens` via `main.py`:

```bash
"${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/.venv/bin/python3" \
  "${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/scripts/main.py" \
  estimate-tokens \
  tasks/pending/<timestamp>-<slug>.toml \
  --hostname <node> \
  --backend llama-server \
  --agent hermes \
  --write
```

### How the estimate is built

```
estimated_total = spec_tokens + file_tokens + reasoning_buffer
```

| Term | Source | How |
|---|---|---|
| `spec_tokens` | inference backend | tokenise the task file via `/tokenize` (llama-server) or `/api/tokenize` (Ollama) — provided by **ask-remote-llm-skill** |
| `file_tokens` | inference backend | tokenise each path listed in `files_to_read`; sum the counts |
| `reasoning_buffer` | topology.toml `agent_state` | written by **ask-remote-agent-skill** `topology` subcommand; preserved across `load-topology discover` runs |
| `context_window` | topology.toml `model_state` | probed by **load-topology-skill** `discover` from llama-server `/props` or Ollama `/api/show` |
| `tok/s` | topology.toml `benchmarks` | measured by **load-topology-skill** `benchmark` subcommand |

### Difficulty rating

Thresholds are relative to the `context_window` of the target node, read from `topology.toml`. If topology is not available, fallback thresholds of 25K (L1) and 40K (L2) apply.

| Rating | Level | Estimated tokens | Meaning |
|---|---|---|---|
| ⏳ | L1 | < 40% of context window | Quick — fits easily, safe to delegate |
| ⏳⏳ | L2 | 40–60% of context window | Moderate — snug, watch for overflow |
| ⏳⏳⏳ | L3 | > 60% of context window | Long — split into sub-tasks before sending |

L3 tasks should be broken into a programme task with sub-tasks before delegation.

### Example output

```
## Pre-flight ⏳ L1 (~67s)

- Spec: 713 tokens
- Files: schema.sql (1,240), 000003.up.sql (180), README.md (320) → 1,740 total
- Reasoning buffer: 12,000 (estimated)
- Estimated total: ~14,453 tokens
- Complexity: L1 — fits comfortably in a 65K window
- Context window: 65,536 — fits
- Time estimate: ~67s at 215 t/s
```

---

## Starting a task

Before delegating, run `start` to transition the task to `in_progress` and record how it's
being executed — this is what `show`'s `Mode` column reflects, so it's how you tell what's
running where when several agents are working at once.

```bash
"${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/.venv/bin/python3" \
  "${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/scripts/main.py" \
  start tasks/pending/<timestamp>-<slug>.toml \
  --mode {ask_llm|ask_agent|local|local_worktree} \
  [--worktree-path <path> --branch <name>] \
  --cwd "$(pwd)"
```

`--worktree-path`/`--branch` are only required for `--mode local_worktree`; `start` runs
`git worktree add <path> -b <branch>` and records both on the task. It only creates the
worktree — it does not launch an agent inside it. When orchestrating from Claude Code, that
means using the `Agent` tool with worktree isolation pointed at the same path afterward; other
hosts use whatever their own equivalent is. `complete`/`deprecate` do not remove the worktree
automatically — `complete` prints a `git worktree remove` reminder instead.

## Delegating to an LLM node

Use ask-foreign-agent in bridge mode. The remote agent has tools to read the local filesystem directly — pass the task file path in the message rather than embedding its contents.

```bash
"${SKILLS_HOME:-$HOME/.agents/skills}/ask-foreign-agent-skill/.venv/bin/python3" \
  "${SKILLS_HOME:-$HOME/.agents/skills}/ask-foreign-agent-skill/agent.py" \
  --cwd "$(pwd)" \
  "Execute the task at tasks/pending/<timestamp>-<slug>.toml in full. Read the file first, implement everything described, and fill in the `results` field when done."
```

Check the topology (load-topology-skill) to confirm the assigned model is running before delegating. Run pre-flight first for any task larger than a trivial edit.

## Executing a task

1. Read the task file fully before starting.
2. If `topology.toml` exists, confirm the assigned model matches what is currently available.
3. Work through the **Changes** section in the order given by **Recommended approach**.
4. Resolve any **Open questions** encountered during execution; note the decision in the file.
5. Verify every item in **Done when** before declaring the task complete.

## Reviewing a delegated task

When a task was executed by a delegated local model, the reviewing orchestrating agent must **not** read the full changed files — doing so consumes the API tokens that delegation was intended to save. Instead:

1. Read only the `results` field of the task file (filled in by the executing model).
2. Run or confirm the acceptance commands listed in **Done when** (test counts, typecheck). The test suite is the primary correctness signal.
3. Present a short summary to the user:
   - What changed (file list and counts, not contents)
   - Test results (suite count, pass/fail)
   - Any decisions made during execution
4. Wait for the user to confirm before marking the task complete. The user reviews the code directly if they wish.

## Correcting a delegated task

When the output has concrete errors, do not fix them directly — send the task back with a correction spec appended to the task file. This keeps the full review/correction history in one place.

1. Append a `[[corrections]]` entry to the task file — `round` (int, incrementing) and `items` (list of strings). Be specific: state what was wrong and exactly what the correct behaviour is. Do not leave room for interpretation. (Hand-authored convention, like programme tasks — no dedicated script edits this.)
2. Re-delegate using the same ask-foreign-agent command.
3. Repeat until the output is correct, incrementing the round number each time.
4. Apply any trivial mechanical fixes yourself (e.g. missing timeout values, a single renamed field) rather than burning another round — note what you changed in the `results` field.

## Show subcommand

Invoke when the user runs `/track-tasks show`, "show tasks", "list tasks", "show completed tasks", "show deprecated tasks", or "show hallucinated tasks".

Run:

```bash
"${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/.venv/bin/python3" \
  "${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/scripts/main.py" \
  show \
  [pending|completed|deprecated|hallucinated] \
  [--page N] \
  [--per-page N] \
  --cwd "$(pwd)"
```

- Default state is `pending`. Accept `completed`, `deprecated`, or `hallucinated` as the first positional argument.
- Default page size is 20. Pass `--per-page` to override.
- Pass `--page N` to navigate multi-page results.

Print the table output directly to the user. If the directory does not exist, report it clearly.

## Completing a task

When all **Done when** items are verified, run `main.py complete`. It validates the FSM transition,
fills the `results` field, moves the file to `tasks/completed/`, and appends to
`development-log.md`.

```bash
"${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/.venv/bin/python3" \
  "${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/scripts/main.py" \
  complete \
  tasks/pending/<timestamp>-<slug>.toml \
  --summary "What was done" \
  --tests "5 pass, 0 fail" \
  --files-changed "foo.py (+40), bar.py (-12)" \
  --cwd "$(pwd)"
```

Prints the path of the moved file to stdout. Exits non-zero if the task is already `completed` or `deprecated`.

| Argument | Required | Description |
|---|---|---|
| `task` | yes | Path to the task file |
| `--summary` | yes | What was done |
| `--tests` | yes | Test outcome (e.g. "all pass", "5 pass 0 fail") |
| `--files-changed` | yes | Files changed with counts |
| `--cwd` | no | Project root (default: inferred from task path) |

## Deprecating a task

When a task is superseded before completion, run `main.py deprecate`. It validates the FSM transition,
sets `deprecated_by`, moves the file to `tasks/deprecated/`, and appends to
`development-log.md`.

```bash
"${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/.venv/bin/python3" \
  "${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/scripts/main.py" \
  deprecate \
  tasks/pending/<timestamp>-<slug>.toml \
  --reason "Superseded by programme task" \
  --deprecated-by "<timestamp>-<new-slug>.toml" \
  --cwd "$(pwd)"
```

`--deprecated-by` is optional — omit it if there is no direct replacement.

Prints the path of the moved file to stdout. Exits non-zero if the task is already `completed` or `deprecated`.

## Marking a task as hallucinated

When a delegated agent claims to have completed a task but produced no real output, run
`main.py mark-as-hallucinated`. It validates the FSM transition, records the claimed solution
and the judgement metadata, moves the file to `tasks/hallucinated/`, and appends to
`development-log.md`.

```bash
"${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/.venv/bin/python3" \
  "${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/scripts/main.py" \
  mark-as-hallucinated \
  tasks/pending/<timestamp>-<slug>.toml \
  --solution "The agent reported it had refactored auth.py but no files changed." \
  --hallucinating-agent-handle "pond-qwen-hermes" \
  --reporter "local-claude" \
  --reason "git diff was empty after the agent reported completion" \
  --cwd "$(pwd)"
```

Prints the path of the moved file to stdout. Exits non-zero if the task is already in a final state.

| Argument | Required | Description |
|---|---|---|
| `task` | yes | Path to the task file |
| `--solution` | yes | The full solution the LLM claimed to have produced |
| `--hallucinating-agent-handle` | no | Agent handle that produced the hallucination |
| `--reporter` | no | Agent handle that judged this a hallucination |
| `--reason` | no | Why it was judged as a hallucination |
| `--cwd` | no | Project root (default: inferred from task path) |

## Recording a failure

When a delegated agent ran but did not finish the task — for example it ran out of
context — run `main.py record-failure`. It validates the FSM transition and records
the failure as a numbered section on the same task file; no new task is created.
The task file does NOT move — a failed task stays in `tasks/pending/` because it is
still wanted.

```bash
"${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/.venv/bin/python3" \
  "${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/scripts/main.py" \
  record-failure \
  tasks/pending/<timestamp>-<slug>.toml \
  --agent "pond-qwen" \
  --model "qwen3.8-27b:latest" \
  --complexity "L1 ~14,000 predicted" \
  --outcome "Reached 32,283 tokens and stopped cleanly without editing; not truncated" \
  --log "17 tool calls: 7 bash, 6 read_file, 3 grep, 1 list_directory. No edit_file calls." \
  --cwd "$(pwd)"
```

| Argument | Required | Description |
|---|---|---|
| `task` | yes | Path to the task file |
| `--agent` | yes | Agent handle that ran the task |
| `--model` | yes | Model that ran the task |
| `--complexity` | yes | Predicted complexity (e.g. "L1 ~14,000 predicted") |
| `--outcome` | yes | What happened — where the run stopped and why |
| `--log` | yes | Tool-call summary and any other diagnostic detail |
| `--cwd` | no | Project root (default: inferred from task path) |

### Failed versus hallucinated

Use `record-failure` when the agent ran and did not finish — for example it ran out
of context. Use `mark-as-hallucinated` when the agent reported work it never did.
Check whether anything actually changed before choosing: a real run that stopped
short is a failure, a claimed completion with no real output is a hallucination.

### What happens next

From `failed` a judgement is required: retry by returning the task to `pending`, or
deprecate to abandon it. Staying `failed` is a valid resting state while undecided.

A failure's `outcome` and `log` are never rendered to an executing model, so they can
be as detailed as needed — tool-call counts, token progressions, whatever diagnoses it.

## Recording a revision

A failure calls for a judgement: examine what happened, then either abandon the task or
correct it and run it again. `record-failure` captures the first half; `record-revision`
captures the second — the correction itself, written as instructions the next attempt
will read. It returns the task from `failed` to `pending`.

**The task's own text is not edited.** The correction lives in the revision.

```bash
"${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/.venv/bin/python3" \
  "${SKILLS_HOME:-$HOME/.agents/skills}/track-tasks-skill/scripts/main.py" \
  record-revision \
  tasks/pending/<timestamp>-<slug>.toml \
  --agent "claude" \
  --complexity "L1 re-estimated after the correction" \
  --instructions "Edit command.md, not SKILL.md. SKILL.md is a 19-line stub." \
  --cwd "$(pwd)"
```

| Argument | Required | Description |
|---|---|---|
| `task` | yes | Path to the task file |
| `--agent` | yes | Who made the revision |
| `--complexity` | yes | Re-estimate after the correction |
| `--instructions` | yes | The correction — the only section content ever rendered |
| `--cwd` | no | Project root (default: inferred from task path) |

### Only the latest revision is rendered

`render` gives the executing model the task's own text plus the `instructions` of the
**latest** revision. Earlier revisions are not shown.

**So a second revision must restate anything from the first that still applies**, or it
is lost. This is easy to get wrong and hard to notice.

Keep a revision small. It is *added* to what the model already reads rather than
replacing it, so every revision makes the next attempt's input larger. That is the
opposite pressure from a failure's log, which is excluded and can be verbose.

### Section types

| Type | Records | Rendered? |
|---|---|---|
| `failure` | A run that was attempted and did not finish | No |
| `revision` | The correction made in response | Latest only |

Numbering is **one sequence across both types** — a failure at 1 and its revision at 2,
not two separate sequences. A third type needs only a new subclass and an entry in
`AnySection`; nothing branches on how many types exist.

A section may later be spilled to `tasks/<task-slug>.sections/<section>.md`; this is
currently manual.

### Header fields

`latest_section` sits at the top of a task file so a reader sees at a glance that a task
has failed and been revised. `completed_by_section` records which section a completed
task was finally completed under. Neither is rendered.

## Programme tasks

A programme is an ordinary task carrying `sub_tasks` — the tasks it coordinates, each a
`[[sub_tasks]]` row with `slug`, `path` and `done`. There is no separate programme type:
a task with `sub_tasks` populated is a programme, and one without is not.

`done` is the programme's index of itself, kept beside the path so the state of the whole
programme reads from one file. The sub-task's own `status` remains the authority; set
`done = true` on the entry as each one completes.

## Directory structure

```
tasks/
  pending/      # tasks not yet complete
  completed/    # finished tasks, kept for reference
  deprecated/   # tasks superseded before completion
  hallucinated/ # tasks where the executing LLM hallucinated a solution
development-log.md
```

Failed tasks have no directory of their own — a failed task stays in `pending/`
because it is still wanted.

Create these if they do not exist.
