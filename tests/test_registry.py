"""Checks the registry compiles into the committed descriptor, and that the checks catch mistakes (OCPCRT-1031)."""

import ast
import shutil
from pathlib import Path

import pytest
from scripts.registry import REGISTRY_DIR, RegistryError, compile_registry

from orgdata_contract.cookbook import load_entries
from orgdata_contract.descriptor import DESCRIPTOR_FILE, TypeKind, ValueType, load_descriptor, parse_type

DESCRIPTOR = compile_registry()


def test_committed_descriptor_matches_the_registry() -> None:
    assert DESCRIPTOR_FILE.read_text() == DESCRIPTOR.to_json()


def test_compiling_twice_gives_identical_bytes() -> None:
    assert compile_registry().to_json() == DESCRIPTOR.to_json()


def test_the_loader_reads_the_committed_descriptor() -> None:
    assert load_descriptor() == DESCRIPTOR


def test_variants_follow_privacy_classes() -> None:
    pii_free_entities = {name for name, entity in DESCRIPTOR.entity_types.items() if "pii_free" in entity.variants}
    pii_free_relations = {name for name, relation in DESCRIPTOR.relations.items() if "pii_free" in relation.variants}
    assert pii_free_entities == {
        "bot",
        "component",
        "jira_component",
        "jira_project",
        "org",
        "pillar",
        "team",
        "team_group",
    }
    assert pii_free_relations == {"ancestor", "jira_mapping", "owns", "parent", "related_component"}


def test_attributes_inherit_their_element_privacy_class() -> None:
    assert DESCRIPTOR.entity_types["employee"].attributes["display_name"].privacy == "personal"
    assert DESCRIPTOR.entity_types["employee"].attributes["display_name"].variants == ("full",)


def test_role_holder_is_keyed_by_role() -> None:
    assert DESCRIPTOR.relations["role_holder"].instance_key == ("role",)


def test_every_relation_the_cookbook_names_exists() -> None:
    for name, entry in load_entries().items():
        for node in ast.walk(ast.parse(entry.python.code)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "related":
                relation = node.args[1]
                assert isinstance(relation, ast.Constant), name
                assert relation.value in DESCRIPTOR.relations, f"{name}: {relation.value}"


@pytest.fixture
def registry(tmp_path: Path) -> Path:
    root = tmp_path / "registry"
    shutil.copytree(REGISTRY_DIR, root)
    return root


def _edit(root: Path, relative: str, old: str, new: str) -> None:
    path = root / relative
    text = path.read_text()
    assert old in text, f"{old!r} not in {relative}"
    path.write_text(text.replace(old, new, 1))


MISTAKES = [
    pytest.param(
        "relations/owns.yaml", "to: [component]", "to: [widget]", "to: unknown entity type 'widget'", id="type"
    ),
    pytest.param(
        "entities/team.yaml", "  privacy: organizational\n", "", "team.yaml: privacy: Field required", id="class"
    ),
    pytest.param(
        "entities/team.yaml",
        "  privacy: organizational\n",
        "  privacy: organizational\n  variants: [full]\n",
        "team.yaml: variants: Extra inputs are not permitted",
        id="per-element-variants",
    ),
    pytest.param(
        "entities/team.yaml", "privacy: organizational", "privacy: secret", "privacy class 'secret'", id="secret"
    ),
    pytest.param(
        "entities/team.yaml",
        "  summary: A team of people that works together.\n",
        "",
        "team.yaml: summary: Field required",
        id="metadata",
    ),
    pytest.param(
        "relations/role_holder.yaml",
        "instance_key: [role]",
        "instance_key: [declaration]",
        "'declaration' is not an attribute",
        id="instance-key",
    ),
    pytest.param(
        "entities/component.yaml", "code:component_kind", "code:flavor", "unknown type 'code:flavor'", id="vocabulary"
    ),
    pytest.param(
        "entities/employee.yaml",
        "display_name: {type: string,",
        "display_name: {type: string, privacy: organizational,",
        "less strict than the element's privacy class",
        id="looser-attribute",
    ),
    pytest.param(
        "relations/effective_member.yaml",
        "union: [people_member, role_holder]",
        "union: [people_member, owns]",
        "'owns' connects entity types outside the union",
        id="union",
    ),
    pytest.param(
        "relations/owns.yaml",
        "inverse: owned_by",
        "inverse: children",
        "'children' is already a relation or another inverse",
        id="inverse",
    ),
    pytest.param(
        "relations/parent.yaml", "since: 0.2.0", "since: 9.0.0", "newer than the registry version", id="since"
    ),
    pytest.param("entities/team.yaml", "team:\n", "squad:\n", "holds one element named after the file", id="file-name"),
    pytest.param(
        "relations/ancestor.yaml",
        "  privacy: organizational\n",
        "  privacy: organizational\n  dataset: core\n",
        "a derived relation is computed by readers and has no dataset",
        id="derived-dataset",
    ),
    pytest.param(
        "records/context_item.yaml",
        "privacy: personal, summary: What the document covers.",
        "privacy: personal, privacy: organizational, summary: What the document covers.",
        "context_item.yaml: line 12: duplicate key 'privacy'",
        id="duplicate-inline-key",
    ),
    pytest.param(
        "entities/team.yaml",
        "  privacy: organizational\n",
        "  privacy: organizational\n  privacy: personal\n",
        "team.yaml: line 9: duplicate key 'privacy'",
        id="duplicate-block-key",
    ),
    pytest.param(
        "relations/effective_member.yaml",
        "union: [people_member, role_holder]",
        "union: []",
        "derivation.union: names at least one relation",
        id="empty-union",
    ),
    pytest.param(
        "relations/ancestor.yaml",
        "closure: parent",
        "closure: owns",
        "'owns' does not connect the declared entity types",
        id="closure-endpoints",
    ),
    pytest.param(
        "relations/effective_member.yaml",
        "  privacy: personal\n",
        "  privacy: organizational\n",
        "is less strict than 'people_member', which it derives from",
        id="derived-privacy",
    ),
    pytest.param(
        "entities/team.yaml", "depends_on: [git]", "depends_on: [svn]", "unknown data source 'svn'", id="data-source"
    ),
    pytest.param("entities/team.yaml", "  depends_on: [git]\n", "", "depends_on: Field required", id="no-data-source"),
    pytest.param(
        "relations/ancestor.yaml",
        "  privacy: organizational\n",
        "  privacy: organizational\n  depends_on: [git]\n",
        "a derived relation takes its data sources from what it derives from",
        id="derived-data-source",
    ),
]


@pytest.mark.parametrize(("relative", "old", "new", "message"), MISTAKES)
def test_a_registry_mistake_is_reported(registry: Path, relative: str, old: str, new: str, message: str) -> None:
    _edit(registry, relative, old, new)
    with pytest.raises(RegistryError) as raised:
        compile_registry(registry)
    assert any(message in problem for problem in raised.value.problems), raised.value.problems


def test_free_text_stays_personal() -> None:
    """Descriptions can name people, so they stay out of the PII-free variant until a deliberate policy change."""
    for entity_type in ("org", "pillar", "team_group", "team", "component"):
        assert DESCRIPTOR.entity_types[entity_type].attributes["description"].variants == ("full",), entity_type
    assert DESCRIPTOR.records["context_item"].fields["description"].variants == ("full",)


def test_jira_component_names_repeat_across_projects() -> None:
    assert DESCRIPTOR.entity_types["jira_component"].names_unique is False


@pytest.mark.parametrize(
    ("type_name", "expected"),
    [
        ("text", ValueType(TypeKind.PRIMITIVE, "text")),
        ("code:role_type", ValueType(TypeKind.CODE, "role_type")),
        ("ref:team", ValueType(TypeKind.REF, "team")),
        (
            "list[record:context_item]",
            ValueType(TypeKind.LIST, "list[record:context_item]", ValueType(TypeKind.RECORD, "context_item")),
        ),
    ],
)
def test_parse_type_reads_the_registry_grammar(type_name: str, expected: ValueType) -> None:
    assert parse_type(type_name) == expected


@pytest.mark.parametrize("type_name", ["widget", "code:", "list:text", "primitive:text", "list[]", "ref"])
def test_parse_type_refuses_anything_else(type_name: str) -> None:
    with pytest.raises(ValueError, match="unknown type"):
        parse_type(type_name)


def test_every_registered_type_parses() -> None:
    attributes = [a for t in DESCRIPTOR.entity_types.values() for a in t.attributes.values()]
    attributes += [a for r in DESCRIPTOR.relations.values() for a in r.attributes.values()]
    attributes += [f for r in DESCRIPTOR.records.values() for f in r.fields.values()]
    for attribute in attributes:
        parse_type(attribute.type)


def test_derived_relations_depend_on_their_inputs_data_sources() -> None:
    relations = DESCRIPTOR.relations
    assert relations["effective_member"].depends_on == ("git", "github", "ldap")
    assert relations["ancestor"].depends_on == relations["parent"].depends_on == ("git",)
    assert DESCRIPTOR.entity_types["employee"].depends_on == ("ldap",)
