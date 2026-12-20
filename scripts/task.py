import tomllib
from enum import StrEnum
from itertools import count
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

import toml_writer
from workflow import TaskState


class ExecutionMode(StrEnum):
    ask_llm = 'ask_llm'
    ask_agent = 'ask_agent'
    local = 'local'
    local_worktree = 'local_worktree'


class Section(BaseModel):
    """Base for the numbered records kept on a task.

    Holds only what is universal to every section type: what it is, and when.
    Everything about who acted and how big the work was belongs to the specific
    type, since those mean different things per type.

    Adding a third section type requires only a new subclass and an entry in
    AnySection — nothing else may branch on how many types exist.
    """
    type: str = ''
    at_utc: str = ''
    at_local: str = ''


class Failure(Section):
    """A run that was attempted and did not finish.

    Its outcome and log are never rendered, so they can be as detailed as
    needed — render is the model-facing view, and failure history accumulating
    in it would inflate the very context budget a retry needs.
    """
    type: Literal['failure'] = 'failure'
    agent: str = ''
    model: str = ''
    complexity: str = ''
    outcome: str = ''
    log: str = ''


class Revision(Section):
    """The correction made in response to a failure.

    Unlike a failure, a revision's instructions ARE rendered — they carry what
    the next attempt needs. Only the latest revision is rendered, so a second
    revision must restate anything from the first that still applies.
    """
    type: Literal['revision'] = 'revision'
    agent: str = ''
    complexity: str = ''
    instructions: str = ''


# Discriminated on `type` so from_toml restores the concrete subclass. Without
# the discriminator every section parses back as a bare Section and silently
# loses its subclass fields — a round-trip that loses data rather than failing.
AnySection = Annotated[Failure | Revision, Field(discriminator='type')]


class VerifyMethod(StrEnum):
    """How a criterion is checked."""
    test = 'test'
    command = 'command'
    review = 'review'


class Criterion(BaseModel):
    """One acceptance criterion: a single result that can be checked.

    Written either as behaviour (`when` and `then`, with `given` for any
    precondition) or, where that form is awkward, as a plain `statement`.
    Unset fields are None rather than empty so they are left out of the TOML.
    Unknown fields are rejected: a misspelt `then` would otherwise vanish.
    """
    model_config = ConfigDict(extra='forbid')

    # Assigned by Task when not given, so a test, result or revision can refer
    # to the criterion without quoting it.
    id: str = ''
    statement: str | None = None
    given: str | None = None
    when: str | None = None
    then: str | None = None
    verify: VerifyMethod | None = None
    # What to run or look at: a test name, a command, or what a reviewer reads.
    check: str | None = None

    @model_validator(mode='after')
    def _has_one_complete_form(self) -> 'Criterion':
        """Require a statement or a when/then pair, and never both."""
        behaviour = [self.given, self.when, self.then]
        if self.statement and any(behaviour):
            raise ValueError('a criterion takes a statement or given/when/then, not both')
        if not self.statement and not (self.when and self.then):
            raise ValueError('a criterion needs a statement, or both when and then')
        return self

    def text(self) -> str:
        """The criterion as one sentence, without its id."""
        if self.statement:
            return self.statement
        condition = f'Given {self.given}, when {self.when}' if self.given else f'When {self.when}'
        return f'{condition}, then {self.then}'


class SubTask(BaseModel):
    """One task a programme coordinates.

    `done` is the programme's view of that task, kept beside the path so a
    reader sees the whole programme's state in one file rather than opening
    each sub-task to find out. It duplicates the sub-task's own status
    deliberately: the sub-task stays the authority, and this is the index.
    """
    slug: str = ''
    path: str = ''
    done: bool = False


class Task(BaseModel):
    title: str
    goal: str
    model: str
    agent: str
    status: TaskState = TaskState.pending
    created: str = ''
    # A short, purely-numeric identifier for referring to this task in
    # conversation — the creation instant (UTC) as YYYYMMDDHHMMSS, with no
    # separators. Unique to the same second-level resolution the filename
    # timestamp already relies on; nothing stronger is claimed or needed.
    short_code: str = ''
    background: str = ''
    changes: list[str] = []
    files_to_read: list[str] = []
    open_questions: list[str] = []
    recommended_approach: str = ''
    # What this task deliberately leaves alone, so it is not done by assumption.
    out_of_scope: list[str] = []
    # The acceptance criteria. A plain string is accepted as a statement, which
    # is how every task file written before criteria had fields still loads.
    done_when: list[Criterion] = []
    preflight: str = ''
    results: dict[str, str] = {}
    # Numbered records keyed by section number as a string, so they serialize
    # as [sections.1], [sections.2], ... A failure is never rendered; the
    # latest revision's instructions are.
    sections: dict[str, AnySection] = {}
    # The highest-numbered section, and the section a completed task was
    # completed under. Both for a person reading the file; neither is rendered.
    latest_section: str = ''
    completed_by_section: str = ''
    # The tasks this one coordinates, as [[sub_tasks]] rows. A programme is
    # simply a task with these populated; an ordinary task leaves them empty.
    # Not rendered.
    sub_tasks: list[SubTask] = []
    deprecated_by: str = ''
    hallucinating_agent: str = ''
    hallucination_reporter: str = ''
    hallucination_reason: str = ''
    execution_mode: ExecutionMode = ExecutionMode.local
    # For local_worktree mode, `start` has already run `git worktree add` at
    # this path — it exists. For any other mode, this and `branch` below are
    # just an instruction: where the executing agent should put its worktree,
    # if it makes one at all. The path may not exist yet in that case, and
    # nothing here creates or enforces it.
    worktree_path: str = ''
    worktree_branch: str = ''
    # The branch the executing agent should create or check out for this
    # task's work, regardless of execution_mode. Whether that agent isolates
    # it in a worktree of its own — at worktree_path above or elsewhere — is
    # its own call, not something this field decides.
    branch: str = ''

    @field_validator('done_when', mode='before')
    @classmethod
    def _accept_plain_strings(cls, value: Any) -> Any:
        """Read a bare string as a criterion with only a statement."""
        if not isinstance(value, list):
            return value
        return [{'statement': v} if isinstance(v, str) else v for v in value]

    @field_validator('done_when')
    @classmethod
    def _identify_criteria(cls, criteria: list[Criterion]) -> list[Criterion]:
        """Give each criterion without an id the next free AC-n, and reject repeats."""
        given = [c.id for c in criteria if c.id]
        repeated = sorted({i for i in given if given.count(i) > 1})
        if repeated:
            raise ValueError(f'repeated criterion id: {", ".join(repeated)}')
        free = (f'AC-{n}' for n in count(1) if f'AC-{n}' not in given)
        return [c if c.id else c.model_copy(update={'id': next(free)}) for c in criteria]


def to_toml(task: Task) -> str:
    """Serialize a Task to TOML — the on-disk storage format for task files."""
    return toml_writer.dumps(task)


def from_toml(text: str) -> Task:
    """Parse a Task from its TOML storage format."""
    return Task.model_validate(tomllib.loads(text))


def render(task: Task) -> str:
    parts: list[str] = [f'# {task.title}', '']
    parts += [
        f'**Created:** {task.created}',
        f'**Short code:** {task.short_code}',
        f'**Model:** {task.model}',
        f'**Agent:** `{task.agent}`',
        f'**Status:** {task.status}',
        '',
    ]

    if task.branch:
        parts += [f'**Branch:** `{task.branch}`', '']

    _section(parts, 'Goal', task.goal)

    if task.background:
        _section(parts, 'Background', task.background)

    if task.changes:
        parts += ['## Changes', '']
        parts += [f'- {c}' for c in task.changes]
        parts.append('')

    if task.out_of_scope:
        parts += ['## Out of scope', '']
        parts += [f'- {o}' for o in task.out_of_scope]
        parts.append('')

    if task.files_to_read:
        parts += ['## Files to read before starting', '']
        parts += [f'- {f}' for f in task.files_to_read]
        parts.append('')

    if task.open_questions:
        parts += ['## Open questions', '']
        parts += [f'- {q}' for q in task.open_questions]
        parts.append('')

    if task.recommended_approach:
        _section(parts, 'Recommended approach', task.recommended_approach)

    if task.done_when:
        parts += ['## Done when', '']
        parts += [_criterion_line(c) for c in task.done_when]
        parts.append('')

    _render_preflight(parts, task.preflight)

    parts += [
        '## Results',
        '<!-- Filled in by the executing model after completion -->',
        '**Tests:**',
        '**Files changed:**',
        '**Summary:**',
        '',
    ]

    revision = latest_revision(task)
    if revision is not None and revision.instructions:
        parts += ['## Revision', '', revision.instructions, '']

    return '\n'.join(parts)


def next_section_number(task: Task) -> str:
    """The key for the next section — one sequence shared across all types."""
    return str(max((int(k) for k in task.sections), default=0) + 1)


def latest_section_number(task: Task) -> str:
    """The highest-numbered section, or empty if there are none.

    Compared numerically, not lexically — otherwise '10' sorts before '9'.
    """
    numbers = [int(k) for k in task.sections]
    return str(max(numbers)) if numbers else ''


def latest_revision(task: Task) -> Revision | None:
    """The most recent Revision, or None.

    Filters by type rather than branching on how many types exist, so a third
    section type needs no change here.
    """
    revisions = [(int(k), v) for k, v in task.sections.items() if isinstance(v, Revision)]
    if not revisions:
        return None
    return max(revisions, key=lambda pair: pair[0])[1]


def _section(parts: list[str], heading: str, content: str) -> None:
    parts += [f'## {heading}', '', content, '']


def _criterion_line(criterion: Criterion) -> str:
    """One checkbox line: the id, the criterion, and how it is verified."""
    line = f'- [ ] **{criterion.id}:** {criterion.text()}'
    how = ': '.join(filter(None, [criterion.verify, criterion.check]))
    return f'{line} (verify by {how})' if how else line


def _render_preflight(parts: list[str], preflight: str) -> None:
    if preflight == 'unavailable-via-remote':
        parts += ['## Pre-flight', '', '*Preflight unavailable — remote tokenizer could not be reached.*', '']
    elif preflight == 'unavailable-via-local':
        parts += ['## Pre-flight', '', '*Preflight unavailable — local tokenizer failed.*', '']
    elif preflight:
        # The string from build_preflight_section already starts with '## Pre-flight ...'
        parts += [preflight, '']
    else:
        parts += ['## Pre-flight', '', '<!-- not yet computed -->', '']
