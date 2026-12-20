#!/usr/bin/env python3
import argparse
import json
import re
import sys
from pathlib import Path

import show as show_mod
from create import select_tokenizer, create_task
from complete import complete_task
from deprecate import deprecate_task
from mark_as_hallucinated import mark_as_hallucinated
from record_failure import record_failure
from record_revision import record_revision
from start import start_task
from task import ExecutionMode, from_toml
from estimate_tokens import run_token_estimate, append_token_estimate


def _cmd_create(args: argparse.Namespace) -> None:
    import os
    cwd = args.cwd or os.getcwd()
    try:
        if args.input:
            task_fields = json.loads(Path(args.input).read_text())
        else:
            task_fields = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError) as error:
        print(f'[create] could not read task JSON: {error}', file=sys.stderr)
        sys.exit(1)

    tokenizer, tokenizer_source = select_tokenizer(args.local, args.hostname, args.backend, args.model)
    try:
        task_path = create_task(
            task_fields=task_fields,
            tokenizer=tokenizer,
            tokenizer_source=tokenizer_source,
            hostname=args.hostname,
            backend=args.backend,
            agent_name=args.agent,
            model=args.model,
            cwd=cwd,
        )
    except Exception as error:
        print(f'[create] {error}', file=sys.stderr)
        sys.exit(1)
    print(task_path)


def _cmd_complete(args: argparse.Namespace) -> None:
    task_path = Path(args.task).resolve()
    cwd = Path(args.cwd).resolve() if args.cwd else task_path.parent.parent.parent
    try:
        dest = complete_task(task_path, args.summary, args.tests, args.files_changed, cwd)
    except (ValueError, FileNotFoundError) as error:
        print(f'[complete] {error}', file=sys.stderr)
        sys.exit(1)
    task = from_toml(dest.read_text())
    if task.execution_mode == ExecutionMode.local_worktree and task.worktree_path:
        print(f'[complete] worktree not removed — clean up manually: git worktree remove {task.worktree_path}', file=sys.stderr)
    print(dest)


def _cmd_start(args: argparse.Namespace) -> None:
    task_path = Path(args.task).resolve()
    cwd = Path(args.cwd).resolve() if args.cwd else task_path.parent.parent.parent
    try:
        dest = start_task(task_path, ExecutionMode(args.mode), args.worktree_path, args.branch, cwd)
    except (ValueError, RuntimeError, FileNotFoundError) as error:
        print(f'[start] {error}', file=sys.stderr)
        sys.exit(1)
    print(dest)


def _cmd_deprecate(args: argparse.Namespace) -> None:
    task_path = Path(args.task).resolve()
    cwd = Path(args.cwd).resolve() if args.cwd else task_path.parent.parent.parent
    try:
        dest = deprecate_task(task_path, args.reason, args.deprecated_by, cwd)
    except (ValueError, FileNotFoundError) as error:
        print(f'[deprecate] {error}', file=sys.stderr)
        sys.exit(1)
    print(dest)


def _cmd_record_failure(args: argparse.Namespace) -> None:
    task_path = Path(args.task).resolve()
    cwd = Path(args.cwd).resolve() if args.cwd else task_path.parent.parent.parent
    try:
        dest = record_failure(
            task_path,
            args.agent,
            args.model,
            args.complexity,
            args.outcome,
            args.log,
            cwd,
        )
    except (ValueError, FileNotFoundError) as error:
        print(f'[record-failure] {error}', file=sys.stderr)
        sys.exit(1)
    print(dest)


def _cmd_record_revision(args: argparse.Namespace) -> None:
    task_path = Path(args.task).resolve()
    cwd = Path(args.cwd).resolve() if args.cwd else task_path.parent.parent.parent
    try:
        dest = record_revision(
            task_path,
            args.agent,
            args.complexity,
            args.instructions,
            cwd,
        )
    except (ValueError, FileNotFoundError) as error:
        print(f'[record-revision] {error}', file=sys.stderr)
        sys.exit(1)
    print(dest)


def _cmd_mark_as_hallucinated(args: argparse.Namespace) -> None:
    task_path = Path(args.task).resolve()
    cwd = Path(args.cwd).resolve() if args.cwd else task_path.parent.parent.parent
    try:
        dest = mark_as_hallucinated(
            task_path,
            args.solution,
            args.hallucinating_agent_handle,
            args.reporter,
            args.reason,
            cwd,
        )
    except (ValueError, FileNotFoundError) as error:
        print(f'[mark-as-hallucinated] {error}', file=sys.stderr)
        sys.exit(1)
    print(dest)


def _cmd_show(args: argparse.Namespace) -> None:
    import sys as _sys
    root = Path(args.cwd) if args.cwd else Path.cwd()
    task_dir = root / 'tasks' / args.state

    if not task_dir.exists():
        print(f'Directory not found: {task_dir}', file=_sys.stderr)
        _sys.exit(1)

    files = sorted(task_dir.glob('*.toml'))
    total = len(files)
    start = (args.page - 1) * args.per_page
    page_files = files[start: start + args.per_page]

    if not page_files and args.page > 1:
        total_pages = max(1, (total + args.per_page - 1) // args.per_page)
        print(f'Page {args.page} out of range (total pages: {total_pages}).', file=_sys.stderr)
        _sys.exit(1)

    tasks = [t for f in page_files if (t := show_mod.parse_task(f))]
    summary = show_mod.closed_summary(root)
    show_mod.print_table(tasks, args.state, args.page, args.per_page, total, summary)


def _cmd_validate(args: argparse.Namespace) -> None:
    task_path = Path(args.task).resolve()
    try:
        content = task_path.read_text()
    except FileNotFoundError:
        print(f'[validate] task file not found: {task_path}', file=sys.stderr)
        sys.exit(1)

    if '<!-- not yet computed -->' in content:
        print('[validate] FAIL — pre-flight has not been computed. Run estimate-tokens first.', file=sys.stderr)
        sys.exit(1)

    if 'unavailable-via-' in content or 'Preflight unavailable' in content:
        print('[validate] FAIL — pre-flight is unavailable (tokenizer failed). Run estimate-tokens with --hostname.', file=sys.stderr)
        sys.exit(1)

    if not re.search(r'^## Pre-flight.*\(remote\)', content, re.MULTILINE):
        print('[validate] FAIL — pre-flight was computed with the local tokenizer. Re-run estimate-tokens with --hostname to get a remote estimate.', file=sys.stderr)
        sys.exit(1)

    print(f'[validate] OK — pre-flight computed via remote tokenizer: {task_path.name}')


def _cmd_estimate_tokens(args: argparse.Namespace) -> None:
    try:
        estimate = run_token_estimate(
            task_path=args.task,
            hostname=args.hostname,
            backend=args.backend,
            agent_name=args.agent,
            model=args.model,
            cwd=args.cwd,
        )
    except Exception as error:
        print(f'[estimate-tokens] {error}', file=sys.stderr)
        sys.exit(1)
    print(estimate)
    if args.write:
        append_token_estimate(args.task, estimate)
        print(f'Token estimate written to {args.task}', file=sys.stderr)


def _cmd_hook(args: argparse.Namespace) -> None:
    import hooks
    hooks.main(args.event, args.format, args.cwd)


def _cmd_hooks(args: argparse.Namespace) -> None:
    import hooks_install
    hooks_install.main(args.action, args.target, args.scope)


def _cmd_notation(args: argparse.Namespace) -> None:
    import resolve_notation
    resolve_notation.main([args.action], Path(args.cwd) if args.cwd else Path.cwd())


def main() -> None:
    parser = argparse.ArgumentParser(
        prog='main.py',
        description='Task tracking CLI — create, complete, deprecate, and inspect tasks.',
    )
    sub = parser.add_subparsers(dest='subcommand', metavar='subcommand')
    sub.required = True

    # ── create ────────────────────────────────────────────────────────────────
    p = sub.add_parser('create', help='Create a new task file with token estimation')
    p.add_argument('--input', help='JSON file path (default: read from stdin)')
    p.add_argument('--hostname', default='', help='Inference node hostname')
    p.add_argument('--backend', default='llama-server', choices=['llama-server', 'ollama'])
    p.add_argument('--agent', default='hermes', help='Agent name for reasoning buffer lookup')
    p.add_argument('--model', default='', help='Model name for tok/s lookup')
    p.add_argument('--local', action='store_true', help='Force local tokenizer')
    p.add_argument('--cwd', default=None, help='Project root directory')
    p.set_defaults(func=_cmd_create)

    # ── complete ──────────────────────────────────────────────────────────────
    p = sub.add_parser('complete', help='Mark a task as completed')
    p.add_argument('task', help='Path to the task file')
    p.add_argument('--summary', required=True, help='What was done')
    p.add_argument('--tests', required=True, help='Test outcome')
    p.add_argument('--files-changed', required=True, dest='files_changed', help='Files changed')
    p.add_argument('--cwd', default=None, help='Project root')
    p.set_defaults(func=_cmd_complete)

    # ── start ─────────────────────────────────────────────────────────────────
    p = sub.add_parser('start', help='Transition a task to in_progress and record how it is being executed')
    p.add_argument('task', help='Path to the task file')
    p.add_argument('--mode', required=True, choices=[m.value for m in ExecutionMode],
                   help='Execution mode: ask_llm, ask_agent, local, or local_worktree')
    p.add_argument('--worktree-path', default='', dest='worktree_path',
                   help='Path for the new git worktree (required for --mode local_worktree)')
    p.add_argument('--branch', default='',
                   help='Branch name. Required alongside --worktree-path for --mode local_worktree, where it '
                        'names the new git worktree\'s branch; for any other mode it is recorded on the task '
                        'as an instruction for the executing agent, with no local worktree created')
    p.add_argument('--cwd', default=None, help='Project root (git repo root for worktree creation)')
    p.set_defaults(func=_cmd_start)

    # ── deprecate ─────────────────────────────────────────────────────────────
    p = sub.add_parser('deprecate', help='Mark a task as deprecated')
    p.add_argument('task', help='Path to the task file')
    p.add_argument('--reason', required=True, help='Why this task is being deprecated')
    p.add_argument('--deprecated-by', default='', dest='deprecated_by',
                   help='Slug or path of the replacing task')
    p.add_argument('--cwd', default=None, help='Project root')
    p.set_defaults(func=_cmd_deprecate)

    # ── record-failure ────────────────────────────────────────────────────────
    p = sub.add_parser('record-failure', help='Record a failed attempt on a task (stays in pending)')
    p.add_argument('task', help='Path to the task file')
    p.add_argument('--agent', required=True, help='Agent handle that attempted the task')
    p.add_argument('--model', required=True, help='Model name used for the attempt')
    p.add_argument('--complexity', required=True, help='Complexity rating for the attempt')
    p.add_argument('--outcome', required=True, help='One-line outcome of the attempt')
    p.add_argument('--log', required=True, help='Log describing what happened')
    p.add_argument('--cwd', default=None, help='Project root')
    p.set_defaults(func=_cmd_record_failure)

    # ── record-revision ───────────────────────────────────────────────────────
    p = sub.add_parser('record-revision',
                       help='Record a correction to a failed task and return it to pending')
    p.add_argument('task', help='Path to the task file')
    p.add_argument('--agent', required=True, help='Who made the revision')
    p.add_argument('--complexity', required=True, help='Re-estimated complexity after the correction')
    p.add_argument('--instructions', required=True,
                   help='The correction. Rendered to the executing model; only the latest revision is shown')
    p.add_argument('--cwd', default=None, help='Project root')
    p.set_defaults(func=_cmd_record_revision)

    # ── mark-as-hallucinated ──────────────────────────────────────────────────
    p = sub.add_parser('mark-as-hallucinated', help='Mark a task as hallucinated by an LLM')
    p.add_argument('task', help='Path to the task file')
    p.add_argument('--solution', required=True, help='Full solution the LLM claimed to produce')
    p.add_argument('--hallucinating-agent-handle', default='',
                   dest='hallucinating_agent_handle',
                   help='Agent handle that produced the hallucination')
    p.add_argument('--reporter', default='', help='Agent handle that judged this a hallucination')
    p.add_argument('--reason', default='', help='Why this was judged as a hallucination')
    p.add_argument('--cwd', default=None, help='Project root')
    p.set_defaults(func=_cmd_mark_as_hallucinated)

    # ── show ──────────────────────────────────────────────────────────────────
    p = sub.add_parser('show', help='Show a summary table of task files')
    p.add_argument('state', nargs='?', default='pending',
                   choices=['pending', 'completed', 'deprecated', 'hallucinated'],
                   help='Task bucket to display (default: pending)')
    p.add_argument('--page', type=int, default=1, help='Page number (default: 1)')
    p.add_argument('--per-page', type=int, default=20, dest='per_page',
                   help='Tasks per page (default: 20)')
    p.add_argument('--cwd', default=None, help='Project root directory')
    p.set_defaults(func=_cmd_show)

    # ── validate ──────────────────────────────────────────────────────────────
    p = sub.add_parser('validate', help='Check that a task has a remote pre-flight estimate before delegation')
    p.add_argument('task', help='Path to the task file')
    p.set_defaults(func=_cmd_validate)

    # ── estimate-tokens ───────────────────────────────────────────────────────
    p = sub.add_parser('estimate-tokens', help='Estimate token cost and complexity for a task')
    p.add_argument('task', help='Path to the task file')
    p.add_argument('--hostname', required=True, help='Inference node hostname')
    p.add_argument('--backend', default='llama-server', choices=['llama-server', 'ollama'],
                   help='Inference backend (default: llama-server)')
    p.add_argument('--agent', default='hermes',
                   help='Agent name in topology Agent State (default: hermes)')
    p.add_argument('--model', default='', help='Model name (required for Ollama)')
    p.add_argument('--cwd', default=None, help='Base directory for resolving task file paths')
    p.add_argument('--write', action='store_true',
                   help='Write the token estimate back to the task file')
    p.set_defaults(func=_cmd_estimate_tokens)

    # ── hook ──────────────────────────────────────────────────────────────────
    p = sub.add_parser('hook', help='Agent harness hook: notation legend or expanded forms')
    p.add_argument('event', choices=['session-start', 'prompt'],
                   help='session-start prints the legend; prompt (on stdin) prints expanded forms')
    p.add_argument('--format', default='text', choices=['text', 'claude'],
                   help='claude reads and writes Claude Code hook JSON (default: text)')
    p.add_argument('--cwd', default=None, help='Project root (default: from the hook input, else cwd)')
    p.set_defaults(func=_cmd_hook)

    # ── hooks ─────────────────────────────────────────────────────────────────
    p = sub.add_parser('hooks', help='Install, remove or report the notation hooks')
    p.add_argument('action', choices=['install', 'uninstall', 'status'])
    p.add_argument('--target', default=None, choices=['claude', 'pi'], help='Agent harness')
    p.add_argument('--scope', default='user', choices=['user', 'project'],
                   help='User-wide or this project only (default: user)')
    p.set_defaults(func=_cmd_hooks)

    # ── notation ──────────────────────────────────────────────────────────────
    p = sub.add_parser('notation', help='Skill notation support (^task:...)')
    p.add_argument('action', choices=['complete'], help='complete prints handles as JSON for autocomplete')
    p.add_argument('--cwd', default=None, help='Project root directory')
    p.set_defaults(func=_cmd_notation)

    args = parser.parse_args()
    args.func(args)


if __name__ == '__main__':
    main()
