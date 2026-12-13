import json
from pathlib import Path

import pytest

from orgindex_schema import ComprehensiveIndexModel, DelegatedCoverage, PersonCoverage, conformance_problems


@pytest.fixture
def coverage_data() -> dict:
    return json.loads((Path(__file__).parent / "data" / "coverage_index.json").read_text())


def test_coverage_fixture_roundtrips(coverage_data: dict) -> None:
    data = coverage_data
    assert conformance_problems(data) == []
    index = ComprehensiveIndexModel.model_validate(data)
    assert index.model_dump(exclude_unset=True) == data
    assert index.indexes.coverage is not None
    parent, child = index.indexes.coverage.teams
    route, assignment = parent.entries[0], child.entries[0]
    assert isinstance(route, DelegatedCoverage) and route.team == child.path
    assert isinstance(assignment, PersonCoverage) and assignment.backup == "example-backup"
    employees = index.lookups.employees
    assert employees[assignment.owner].rhat_geo == "EMEA"
    assert employees[assignment.backup].timezone == "Asia/Tokyo"


def test_older_index_has_no_coverage(sample_data: dict) -> None:
    index = ComprehensiveIndexModel.model_validate(sample_data)
    assert index.indexes.coverage is None
    assert "coverage" not in index.indexes.model_dump(exclude_unset=True)


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"owner": "primary", "team": "c/child.yaml"},
        {"team": "c/child.yaml", "backup": "backup"},
        {"owner": "primary", "ends_on": "2026-02-30"},
        {"owner": "primary", "type": "undefined"},
    ],
)
def test_invalid_coverage_entry_fails_conformance(fields: dict, coverage_data: dict) -> None:
    data = coverage_data
    data["indexes"]["coverage"]["teams"][0]["entries"] = [{"area": "Gateway", "type": "technology", **fields}]
    assert conformance_problems(data)


def test_pii_free_producer_must_omit_coverage(coverage_data: dict) -> None:
    coverage_data["metadata"]["pii_free"] = True
    coverage_data["lookups"]["employees"] = {}
    assert any("indexes.coverage" in problem for problem in conformance_problems(coverage_data))
    del coverage_data["indexes"]["coverage"]
    assert conformance_problems(coverage_data) == []
