"""The cookbook runner and the fixture publications every implementation runs against (OCPCRT-1042)."""

from dataclasses import dataclass
from datetime import UTC, date, datetime

import pytest

from orgdata_contract.cookbook import (
    Answer,
    PythonForm,
    SnippetError,
    compare,
    compare_error,
    has_publication,
    load_fixture,
    publication_dir,
    run_python,
    select,
)
from orgdata_contract.descriptor import DESCRIPTOR_FILE as PACKAGE_DESCRIPTOR
from orgdata_contract.publication import (
    DESCRIPTOR_FILE,
    MANIFEST_FILE,
    DatasetHeader,
    Manifest,
    publication_digest,
    sha256,
)

SHARED_ORG = "shared-org"
VARIANTS = ("full", "pii_free")


@dataclass(frozen=True)
class Node:
    id: str
    name: str


class CodedError(Exception):
    code = "UNSUPPORTED_SOURCE"


def test_select_flattens_lists_and_reads_fields_and_attributes() -> None:
    data = {"org": {"team": {"roleHolders": {"edges": [{"node": {"id": "ldap:bob"}}, {"node": {"id": "ldap:dave"}}]}}}}
    assert select(data, "org.team.roleHolders.edges[].node.id") == ["ldap:bob", "ldap:dave"]
    assert select([Node("id:a", "A"), Node("id:b", "B")], "[].id") == ["id:a", "id:b"]
    assert select({"org": {"meta": {"variant": "full"}}}, "org.meta.variant") == "full"


def test_ids_compare_as_a_set_of_distinct_ids() -> None:
    answer = Answer(revision="a", ids=frozenset({"ldap:alice", "ldap:bob"}))
    assert compare(answer, ["ldap:bob", "ldap:alice"]) is None
    assert compare(answer, ["ldap:bob", "ldap:alice", "ldap:bob"]) == "ids repeat: ['ldap:bob']"
    assert compare(answer, ["ldap:alice"]) == "ids differ: missing ['ldap:bob'], unexpected []"


def test_rows_compare_the_keys_they_name_in_order() -> None:
    expected = {"name": "Handbook", "types": ["operating_model"], "source": {"id": "id:org"}}
    answer = Answer(revision="a", rows=(expected,))
    row = {"name": "Handbook", "types": ["operating_model"], "source": Node("id:org", "Org"), "url": "https://x"}
    assert compare(answer, [row]) is None
    assert compare(answer, [row, row]) is not None
    assert compare(answer, [{**row, "types": ["operating_model", "release_framework"]}]) is not None


@dataclass(frozen=True)
class CoverageRow:
    team: Node
    ended: bool
    review_state: str


def test_rows_name_fields_as_graphql_does() -> None:
    answer = Answer(revision="current", rows=({"team": {"id": "id:a"}, "ended": False, "reviewState": "due"},))
    assert compare(answer, [CoverageRow(Node("id:a", "A"), False, "due")]) is None
    assert compare(answer, [{"team": {"id": "id:a"}, "ended": False, "reviewState": "due"}]) is None
    assert compare(answer, [CoverageRow(Node("id:a", "A"), False, "overdue")]) is not None


def test_values_data_and_errors() -> None:
    assert compare(Answer(revision="a", value=3), 3) is None
    assert compare(Answer(revision="a", data={"x": [1]}), {"x": [1]}) is None
    assert compare(Answer(revision="a", data={"x": [1]}), {"x": [2]}) == "expected {'x': [1]}, got {'x': [2]}"
    assert compare(Answer(revision="a", error="UNSUPPORTED_SOURCE"), []) is not None
    error = SnippetError("UNSUPPORTED_SOURCE", "live is not served")
    assert compare_error(Answer(revision="a", error="UNSUPPORTED_SOURCE"), error) is None
    assert compare_error(Answer(revision="a", ids=frozenset()), error) is not None


def test_run_python_returns_the_last_expression_with_view_bound() -> None:
    form = PythonForm(code="names = [node.name for node in view]\nsorted(names)", select="[]")
    assert run_python(form, [Node("id:b", "B"), Node("id:a", "A")]) == ["A", "B"]
    at = datetime(2026, 7, 1, tzinfo=UTC)
    assert run_python(PythonForm(code="evaluation_time", select="[]"), None, at) == at


def test_run_python_turns_coded_errors_into_failures() -> None:
    def raise_coded() -> None:
        raise CodedError("live is not served")

    with pytest.raises(SnippetError) as error:
        run_python(PythonForm(code="view()", select="[]"), raise_coded)
    assert error.value.code == "UNSUPPORTED_SOURCE"
    with pytest.raises(ZeroDivisionError):
        run_python(PythonForm(code="1 / 0", select="[]"), None)
    with pytest.raises(ValueError, match="ends in an expression"):
        run_python(PythonForm(code="x = 1", select="[]"), None)


def test_answers_evaluate_at_midnight_utc() -> None:
    answer = Answer(revision="current", evaluated_at=date(2026, 6, 30), ids=frozenset())
    assert answer.evaluation_time == datetime(2026, 6, 30, tzinfo=UTC)
    assert Answer(revision="a", ids=frozenset()).evaluation_time is None


PUBLICATION_CASES = [
    pytest.param(revision, variant, id=f"{revision}-{variant}")
    for revision in load_fixture().publications[SHARED_ORG].revisions
    for variant in VARIANTS
]


@pytest.mark.parametrize(("revision", "variant"), PUBLICATION_CASES)
def test_every_shared_org_revision_has_a_verified_publication(revision: str, variant: str) -> None:
    assert has_publication(SHARED_ORG, revision, variant)
    directory = publication_dir(SHARED_ORG, revision, variant)
    manifest = Manifest.model_validate_json((directory / MANIFEST_FILE).read_bytes())
    assert (manifest.publication_id, manifest.variant) == (f"{SHARED_ORG}-{revision}", variant)
    assert manifest.publication_digest == publication_digest(manifest.artifacts)
    for entry in (manifest.descriptor, *manifest.artifacts):
        content = (directory / entry.path).read_bytes()
        assert (len(content), sha256(content)) == (entry.size, entry.sha256)
    for artifact in manifest.artifacts:
        # Records end at LF only. Canonical JSON keeps U+2028 unescaped, which splitlines() would split at.
        lines = [line.decode() for line in (directory / artifact.path).read_bytes().split(b"\n")[:-1]]
        header = DatasetHeader.model_validate_json(lines[0])
        assert (header.dataset, header.variant, len(lines) - 1) == (artifact.dataset, variant, artifact.records)
        assert sha256("\n".join(lines).encode()) == artifact.semantic_digest
    assert (directory / DESCRIPTOR_FILE).read_bytes() == PACKAGE_DESCRIPTOR.read_bytes()


@pytest.mark.parametrize("revision", load_fixture().publications[SHARED_ORG].revisions)
def test_pii_free_publications_carry_no_ldap_identity(revision: str) -> None:
    directory = publication_dir(SHARED_ORG, revision, "pii_free")
    assert all("ldap:" not in path.read_text() for path in directory.glob("*.jsonl"))
