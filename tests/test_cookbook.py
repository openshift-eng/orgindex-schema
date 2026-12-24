"""Checks that every cookbook entry is well formed, and that the checks catch broken entries (OCPCRT-1036)."""

from datetime import date
from typing import Any

import pytest
from pydantic import ValidationError
from scripts.cookbook import Answer, Entry, entry_problems, load_entries, load_fixture

FIXTURE = load_fixture()
ENTRIES = load_entries()
VALID = ENTRIES["team-managers"]


def test_cookbook_starts_with_about_ten_entries() -> None:
    assert len(ENTRIES) >= 10


@pytest.mark.parametrize("name", sorted(ENTRIES))
def test_entry_is_well_formed(name: str) -> None:
    entry = ENTRIES[name]
    assert entry.id == name
    assert entry_problems(entry, FIXTURE) == []


def test_mcp_tool_names_are_unique() -> None:
    tools = [entry.mcp_tool for entry in ENTRIES.values() if entry.mcp_tool]
    assert len(tools) == len(set(tools))


def _graphql(**changes: Any) -> dict[str, Any]:
    return {"graphql": VALID.graphql.model_copy(update=changes)}


def _python(**changes: Any) -> dict[str, Any]:
    return {"python": VALID.python.model_copy(update=changes)}


BROKEN = [
    pytest.param({"id": "Team_Managers"}, "is not lowercase words joined by hyphens", id="entry-id"),
    pytest.param({"mcp_tool": "TeamManagers"}, "is not snake_case", id="tool-name"),
    pytest.param({"publication": "nowhere"}, "unknown publication", id="publication"),
    pytest.param(_graphql(query="query Broken { org {"), "GraphQL does not parse", id="graphql-syntax"),
    pytest.param(_graphql(query="query A { org { id } } query B { org { id } }"), "2 operations", id="two-operations"),
    pytest.param(_graphql(variables={}), "$team has no value", id="missing-variable"),
    pytest.param(
        _graphql(variables={"team": "id:team-alpha", "extra": 1}), "undeclared GraphQL variable $extra", id="extra"
    ),
    pytest.param(_graphql(select="org..team"), "graphql select path", id="graphql-select"),
    pytest.param(_python(code="view.related("), "Python does not parse", id="python-syntax"),
    pytest.param(_python(code="result = view.get('id:team-alpha')"), "does not end in an expression", id="python-end"),
    pytest.param(_python(select="[].id."), "python select path", id="python-select"),
    pytest.param(
        {"answers": (Answer(revision="b", ids=frozenset({"ldap:nobody"})),)}, "unknown ID ldap:nobody", id="id"
    ),
    pytest.param({"answers": (Answer(revision="z", ids=frozenset()),)}, "unknown revision 'z'", id="revision"),
    pytest.param(
        {"answers": (Answer(revision="a", variant="secret", ids=frozenset()),)},
        "unknown variant 'secret'",
        id="variant",
    ),
    pytest.param(
        {"answers": (Answer(revision="a", ids=frozenset()), Answer(revision="a", ids=frozenset()))},
        "two answers for the same revision",
        id="duplicate-answer",
    ),
]


def test_one_revision_can_have_an_answer_per_variant() -> None:
    answers = (Answer(revision="a", ids=frozenset()), Answer(revision="a", variant="pii_free", error="REDACTED"))
    assert entry_problems(VALID.model_copy(update={"answers": answers}), FIXTURE) == []


@pytest.mark.parametrize(("changes", "problem"), BROKEN)
def test_a_broken_entry_is_reported(changes: dict[str, Any], problem: str) -> None:
    broken = VALID.model_copy(update=changes)
    assert any(problem in message for message in entry_problems(broken, FIXTURE))


def test_runner_supplies_the_evaluation_time_variable_only_for_dated_answers() -> None:
    coverage = ENTRIES["coverage-over-time"]
    undated = coverage.model_copy(update={"answers": (Answer(revision="current", ids=frozenset()),)})
    assert entry_problems(coverage, FIXTURE) == []
    assert "GraphQL variable $evaluationTime has no value" in entry_problems(undated, FIXTURE)


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({}, id="no-kind"),
        pytest.param({"ids": [], "value": True}, id="two-kinds"),
    ],
)
def test_an_answer_sets_exactly_one_kind(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="exactly one of"):
        Answer.model_validate({"revision": "a", "evaluated_at": date(2026, 6, 30), **fields})


def test_an_entry_needs_at_least_one_answer() -> None:
    with pytest.raises(ValidationError):
        Entry.model_validate({**VALID.model_dump(mode="json"), "answers": []})


COVERAGE = ENTRIES["coverage-over-time"]
UNDATED_QUERY = """
query GatewayApiCoverage {
  org {
    findCoverage(text: "Gateway API") { team { id } ended reviewState }
  }
}
"""
UNUSED_QUERY = """
query GatewayApiCoverage($evaluationTime: DateTime) {
  org {
    findCoverage(text: "Gateway API") { team { id } ended reviewState }
  }
}
"""


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        pytest.param(
            {"graphql": COVERAGE.graphql.model_copy(update={"query": UNDATED_QUERY})},
            "dated answers need the GraphQL variable $evaluationTime",
            id="graphql-undeclared",
        ),
        pytest.param(
            {"graphql": COVERAGE.graphql.model_copy(update={"query": UNUSED_QUERY})},
            "GraphQL declares $evaluationTime but never uses it",
            id="graphql-unused",
        ),
        pytest.param(
            {"python": COVERAGE.python.model_copy(update={"code": 'view.find_coverage("Gateway API")'})},
            "dated answers need the Python name evaluation_time",
            id="python-unused",
        ),
    ],
)
def test_dated_answers_need_the_evaluation_time_in_both_forms(changes: dict[str, Any], problem: str) -> None:
    assert entry_problems(COVERAGE, FIXTURE) == []
    assert problem in entry_problems(COVERAGE.model_copy(update=changes), FIXTURE)
