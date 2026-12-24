"""The cookbook: verified questions about the contract, shared by every implementation (OCPCRT-1036).

Each entry asks one question, answers it with a GraphQL query and an equivalent Python snippet, and
states the expected answer on a fixture revision. The package also carries the fixture
publications the producer writes for those revisions, so a reader, the GraphQL service and the
producer all run against the same bytes (OCPCRT-1042).

    entry = load_entries()["team-managers"]
    for answer in entry.answers:
        view = open_view(publication_dir(entry.publication, answer.revision, answer.variant))
        assert compare(answer, select(run_python(entry.python, view), entry.python.select)) is None
"""

from __future__ import annotations

import ast
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

COOKBOOK_DIR = Path(__file__).resolve().parent
ENTRIES_DIR = COOKBOOK_DIR / "entries"
FIXTURE_FILE = COOKBOOK_DIR / "fixture.yaml"
PUBLICATIONS_DIR = COOKBOOK_DIR / "publications"

# The runner provides an answer's evaluation date under these names.
EVALUATION_TIME_VARIABLE = "evaluationTime"
EVALUATION_TIME_NAME = "evaluation_time"
FULL = "full"
ANSWER_KINDS = ("ids", "rows", "data", "value", "error")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
FLATTEN = "[]"


class Status(StrEnum):
    DRAFT = "draft"
    VERIFIED = "verified"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GraphQLForm(_Model):
    query: str
    variables: dict[str, Any] = Field(default_factory=dict)
    select: str


class PythonForm(_Model):
    code: str
    select: str


class Answer(_Model):
    """The expected result on one revision and variant, at one evaluation date when time matters.

    Exactly one kind is set.
    """

    revision: str
    variant: str = FULL
    evaluated_at: date | None = None
    ids: frozenset[str] | None = None
    rows: tuple[dict[str, Any], ...] | None = None
    data: Any = None
    value: bool | int | str | None = None
    error: str | None = None

    @model_validator(mode="after")
    def _exactly_one_kind(self) -> Answer:
        kinds = [kind for kind in ANSWER_KINDS if kind in self.model_fields_set]
        if len(kinds) != 1:
            raise ValueError(f"an answer sets exactly one of {', '.join(ANSWER_KINDS)}, not {kinds or 'none'}")
        return self

    @property
    def evaluation_time(self) -> datetime | None:
        """Midnight UTC at the start of the evaluation date, the instant the runner evaluates at."""
        return datetime.combine(self.evaluated_at, time(), tzinfo=UTC) if self.evaluated_at else None


class Entry(_Model):
    id: str
    question: str
    status: Status
    publication: str
    graphql: GraphQLForm
    python: PythonForm
    answers: tuple[Answer, ...] = Field(min_length=1)
    why: str
    mcp_tool: str | None = None


class FixtureEntity(_Model):
    type: str
    name: str
    path: str | None = None


class Activation(_Model):
    sequence: int
    at: datetime
    revision: str


class Publication(_Model):
    source: str
    revisions: tuple[str, ...]
    activations: tuple[Activation, ...] = ()
    entities: dict[str, FixtureEntity]
    principals: dict[str, str]

    def known_ids(self) -> frozenset[str]:
        return frozenset(self.entities) | frozenset(self.principals)


class Fixture(_Model):
    publications: dict[str, Publication]


class SnippetError(Exception):
    """A snippet raised an error that carries a stable code, which error answers match."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def load_fixture() -> Fixture:
    return Fixture.model_validate(yaml.safe_load(FIXTURE_FILE.read_text()))


def load_entries(entries_dir: Path = ENTRIES_DIR) -> dict[str, Entry]:
    """Every cookbook entry, keyed by its file name without the extension."""
    return {
        path.stem: Entry.model_validate(yaml.safe_load(path.read_text())) for path in sorted(entries_dir.glob("*.yaml"))
    }


def publication_dir(publication: str, revision: str, variant: str) -> Path:
    """Where the fixture publication of a revision keeps one variant's manifest, descriptor and datasets."""
    return PUBLICATIONS_DIR / f"{publication}-{revision}" / variant


def has_publication(publication: str, revision: str, variant: str) -> bool:
    return (publication_dir(publication, revision, variant) / "manifest.json").is_file()


def run_python(form: PythonForm, view: object, evaluation_time: datetime | None = None) -> object:
    """Run a snippet with view bound and return the value of its last expression.

    An exception with a code attribute becomes a SnippetError, so error answers can match its code.
    """
    module = ast.parse(form.code)
    *statements, last = module.body
    if not isinstance(last, ast.Expr):
        raise ValueError("a snippet ends in an expression that gives the result")
    namespace: dict[str, object] = {"view": view, EVALUATION_TIME_NAME: evaluation_time}
    try:
        exec(compile(ast.Module(body=statements, type_ignores=[]), "<cookbook>", "exec"), namespace)
        return eval(compile(ast.Expression(body=last.value), "<cookbook>", "eval"), namespace)
    except Exception as error:
        code = getattr(error, "code", None)
        if isinstance(code, str):
            raise SnippetError(code, str(error)) from error
        raise


def field(value: object, name: str) -> object:
    """A field of a GraphQL response mapping or of a reader result object.

    Answers name fields as GraphQL does, so a Python result may carry reviewState as review_state.
    """
    snake = _CAMEL_BOUNDARY.sub("_", name).lower()
    if isinstance(value, Mapping):
        return value[name] if name in value else value[snake]
    return getattr(value, name) if hasattr(value, name) else getattr(value, snake)


def select(value: object, path: str) -> object:
    """Follow a select path. Each [] flattens a list, and then the result is a list."""
    values: list[object] = [value]
    flattened = False
    for step in path.split("."):
        name, _, suffix = step.partition("[")
        if name:
            values = [field(item, name) for item in values]
        if suffix or step == FLATTEN:
            values = [element for item in values for element in _sequence(item)]
            flattened = True
    return values if flattened else values[0]


def compare(answer: Answer, result: object) -> str | None:
    """None when the selected result matches the answer, otherwise what differs."""
    if answer.ids is not None:
        items = _sequence(result)
        actual = frozenset(items)
        if len(actual) != len(items):
            duplicated = sorted({str(item) for item in items if items.count(item) > 1})
            return f"ids repeat: {duplicated}"
        if actual == answer.ids:
            return None
        return f"ids differ: missing {sorted(answer.ids - actual)}, unexpected {sorted(map(str, actual - answer.ids))}"
    if answer.rows is not None:
        rows = _sequence(result)
        projected = [_project(row, expected) for row, expected in zip(rows, answer.rows, strict=False)]
        if len(rows) == len(answer.rows) and projected == list(answer.rows):
            return None
        return f"rows differ: expected {list(answer.rows)}, got {projected} of {len(rows)} rows"
    if answer.error is not None:
        return f"expected error {answer.error}, got a result {result!r}"
    expected = answer.data if "data" in answer.model_fields_set else answer.value
    return None if result == expected else f"expected {expected!r}, got {result!r}"


def compare_error(answer: Answer, error: SnippetError) -> str | None:
    """None when an error answer names the error's code, otherwise what differs."""
    if answer.error == error.code:
        return None
    return f"unexpected error {error}"


def _sequence(value: object) -> Sequence[object]:
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return value
    raise TypeError(f"expected a list, got {value!r}")


def _project(actual: object, expected: object) -> object:
    """The actual value restricted to the keys the expected row names, so rows compare what they state."""
    if isinstance(expected, Mapping):
        return {key: _project(field(actual, key), value) for key, value in expected.items()}
    if isinstance(expected, list):
        items = list(_sequence(actual))
        return [_project(item, expected[index]) if index < len(expected) else item for index, item in enumerate(items)]
    return actual
