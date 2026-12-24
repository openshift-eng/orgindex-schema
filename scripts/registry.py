"""Compile the YAML registry into the descriptor every publication carries (OCPCRT-1031).

The registry holds one YAML file per element under registry/. `compile_registry` validates every
element, checks every reference between elements and derives each element's variants from its
privacy class. It raises RegistryError with one message per problem, naming the file and the field.

    python -m scripts.registry          write src/orgdata_contract/descriptor.json
    python -m scripts.registry --check  fail if the committed descriptor is stale
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, TypeVar

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from orgdata_contract.descriptor import (
    DESCRIPTOR_FILE,
    Attribute,
    Deprecation,
    Derivation,
    Described,
    Descriptor,
    EntityType,
    Multiplicity,
    PrivacyClass,
    Record,
    Relation,
    Stability,
    TypeKind,
    Vocabulary,
    parse_type,
)

REGISTRY_DIR = Path(__file__).resolve().parent.parent / "registry"
ELEMENT_KINDS = ("vocabularies", "records", "entities", "relations")
SNAKE_CASE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")

ModelT = TypeVar("ModelT", bound=BaseModel)


class RegistryError(Exception):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


class _Source(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class LifecycleSource(_Source):
    summary: str
    description: str
    owner: str
    stability: Stability
    since: str
    deprecated: Deprecation | None = None


class AttributeSource(_Source):
    type: str
    summary: str
    optional: bool = False
    privacy: str | None = None
    filterable: bool = False
    orderable: bool = False


class VocabularySource(LifecycleSource):
    extensible: bool
    codes: dict[str, str]


class RecordSource(LifecycleSource):
    fields: dict[str, AttributeSource]


class EntityTypeSource(LifecycleSource):
    privacy: str
    namespace: str
    names_unique: bool
    dataset: str
    depends_on: tuple[str, ...]
    aliases: tuple[str, ...] = ()
    attributes: dict[str, AttributeSource] = Field(default_factory=dict)


class RelationSource(LifecycleSource):
    privacy: str
    sources: tuple[str, ...] = Field(alias="from")
    targets: tuple[str, ...] = Field(alias="to")
    inverse: str
    multiplicity: Multiplicity
    instance_key: tuple[str, ...] = ()
    validity: bool = False
    dataset: str | None = None
    depends_on: tuple[str, ...] = ()
    derivation: Derivation | None = None
    attributes: dict[str, AttributeSource] = Field(default_factory=dict)


class HeaderSource(_Source):
    version: str
    primitive_version: int
    privacy_classes: dict[str, PrivacyClass]
    variants: dict[str, Described]
    namespaces: dict[str, Described]
    alias_types: dict[str, Described]
    datasets: dict[str, Described]


ELEMENT_SOURCES: dict[str, type[LifecycleSource]] = {
    "vocabularies": VocabularySource,
    "records": RecordSource,
    "entities": EntityTypeSource,
    "relations": RelationSource,
}


def compile_registry(root: Path = REGISTRY_DIR) -> Descriptor:
    """Validate the registry under root and compile it into a descriptor."""
    problems: list[str] = []
    header = _parse(root / "registry.yaml", HeaderSource, _read(root / "registry.yaml", problems), root, problems)
    elements: dict[str, dict[str, Any]] = {kind: {} for kind in ELEMENT_KINDS}
    for kind in ELEMENT_KINDS:
        for path in sorted((root / kind).glob("*.yaml")):
            element = _read_element(path, ELEMENT_SOURCES[kind], root, problems)
            if element is not None:
                elements[kind][path.stem] = element
    if header is None:
        raise RegistryError(problems)

    checker = _Checker(root, header, elements, problems)
    descriptor = checker.compile()
    if problems:
        raise RegistryError(problems)
    return descriptor


class _DuplicateKeyError(yaml.YAMLError):
    def __init__(self, key: object, line: int) -> None:
        super().__init__(f"line {line}: duplicate key {key!r}")


class _UniqueKeyLoader(yaml.SafeLoader):
    """A YAML loader that refuses a repeated key in any mapping, block or inline, at any depth.

    The default loader keeps the last value, so a second privacy key could silently loosen a class.
    """

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        self.flatten_mapping(node)
        seen: set[object] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise _DuplicateKeyError(key, key_node.start_mark.line + 1)
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def _read(path: Path, problems: list[str]) -> Any:
    try:
        # _UniqueKeyLoader extends SafeLoader, so it constructs plain data only.
        return yaml.load(path.read_text(), Loader=_UniqueKeyLoader)
    except _DuplicateKeyError as error:
        problems.append(f"{path.name}: {error}")
        return None
    except (OSError, yaml.YAMLError) as error:
        problems.append(f"{path.name}: cannot be read: {error}")
        return None


def _parse(path: Path, model: type[ModelT], content: Any, root: Path, problems: list[str]) -> ModelT | None:
    try:
        return model.model_validate(content)
    except ValidationError as error:
        for detail in error.errors():
            location = ".".join(str(part) for part in detail["loc"]) or "(top level)"
            problems.append(f"{path.relative_to(root)}: {location}: {detail['msg']}")
        return None


def _read_element(path: Path, model: type[ModelT], root: Path, problems: list[str]) -> ModelT | None:
    content = _read(path, problems)
    if not isinstance(content, dict) or list(content) != [path.stem]:
        problems.append(f"{path.relative_to(root)}: holds one element named after the file, {path.stem!r}")
        return None
    if not SNAKE_CASE.match(path.stem):
        problems.append(f"{path.relative_to(root)}: element name {path.stem!r} is not snake_case")
    return _parse(path, model, content[path.stem], root, problems)


class _Checker:
    """Checks references between elements and builds the compiled descriptor."""

    def __init__(
        self, root: Path, header: HeaderSource, elements: dict[str, dict[str, Any]], problems: list[str]
    ) -> None:
        self.root = root
        self.header = header
        self.vocabularies: dict[str, VocabularySource] = elements["vocabularies"]
        self.records: dict[str, RecordSource] = elements["records"]
        self.entities: dict[str, EntityTypeSource] = elements["entities"]
        self.relations: dict[str, RelationSource] = elements["relations"]
        self.problems = problems

    def compile(self) -> Descriptor:
        self._check_header()
        return Descriptor(
            registry_version=self.header.version,
            primitive_version=self.header.primitive_version,
            privacy_classes=_sorted(self.header.privacy_classes),
            variants=_sorted(self.header.variants),
            namespaces=_sorted(self.header.namespaces),
            alias_types=_sorted(self.header.alias_types),
            datasets=_sorted(self.header.datasets),
            vocabularies={name: self._vocabulary(name, source) for name, source in self.vocabularies.items()},
            records={name: self._record(name, source) for name, source in self.records.items()},
            entity_types={name: self._entity(name, source) for name, source in self.entities.items()},
            relations={name: self._relation(name, source) for name, source in self.relations.items()},
        )

    def _report(self, kind: str, name: str, field: str, message: str) -> None:
        self.problems.append(f"{kind}/{name}.yaml: {field}: {message}")

    def _check_header(self) -> None:
        if not SEMVER.match(self.header.version):
            self.problems.append(f"registry.yaml: version: {self.header.version!r} is not MAJOR.MINOR.PATCH")
        for name, privacy_class in self.header.privacy_classes.items():
            for variant in sorted(set(privacy_class.variants) - set(self.header.variants)):
                self.problems.append(f"registry.yaml: privacy_classes.{name}.variants: unknown variant {variant!r}")

    def _check_lifecycle(self, kind: str, name: str, source: LifecycleSource) -> None:
        since = SEMVER.match(source.since)
        if since is None:
            self._report(kind, name, "since", f"{source.since!r} is not MAJOR.MINOR.PATCH")
        elif _version(source.since) > _version(self.header.version):
            self._report(kind, name, "since", f"{source.since} is newer than the registry version")
        if (source.stability is Stability.DEPRECATED) != (source.deprecated is not None):
            self._report(kind, name, "deprecated", "a deprecated element names its replacement and removal date")

    def _variants(self, kind: str, name: str, field: str, privacy: str) -> tuple[str, ...]:
        privacy_class = self.header.privacy_classes.get(privacy)
        if privacy_class is None:
            self._report(kind, name, field, f"unknown privacy class {privacy!r}")
            return ()
        return tuple(sorted(privacy_class.variants))

    def _type(self, kind: str, name: str, field: str, type_name: str) -> None:
        try:
            value_type = parse_type(type_name)
        except ValueError:
            self._report(kind, name, field, f"unknown type {type_name!r}")
            return
        while value_type.item is not None:
            value_type = value_type.item
        references: dict[TypeKind, Mapping[str, object]] = {
            TypeKind.CODE: self.vocabularies,
            TypeKind.RECORD: self.records,
            TypeKind.REF: self.entities,
        }
        known = references.get(value_type.kind)
        if known is not None and value_type.name not in known:
            self._report(kind, name, field, f"unknown type {type_name!r}")

    def _attributes(
        self,
        kind: str,
        name: str,
        attributes: Mapping[str, AttributeSource],
        owner_privacy: str | None,
        owner_variants: tuple[str, ...],
    ) -> dict[str, Attribute]:
        compiled: dict[str, Attribute] = {}
        for attribute_name, attribute in sorted(attributes.items()):
            field = f"attributes.{attribute_name}"
            if not SNAKE_CASE.match(attribute_name):
                self._report(kind, name, field, "is not snake_case")
            self._type(kind, name, f"{field}.type", attribute.type)
            variants = owner_variants
            privacy = attribute.privacy
            if privacy is not None:
                variants = self._variants(kind, name, f"{field}.privacy", privacy)
                if not set(variants) <= set(owner_variants):
                    self._report(kind, name, f"{field}.privacy", "is less strict than the element's privacy class")
            compiled[attribute_name] = Attribute(
                type=attribute.type,
                summary=attribute.summary,
                optional=attribute.optional,
                privacy=privacy or owner_privacy,
                variants=tuple(sorted(variants)),
                filterable=attribute.filterable,
                orderable=attribute.orderable,
            )
        return compiled

    def _vocabulary(self, name: str, source: VocabularySource) -> Vocabulary:
        self._check_lifecycle("vocabularies", name, source)
        for code in source.codes:
            if not SNAKE_CASE.match(code):
                self._report("vocabularies", name, f"codes.{code}", "is not snake_case")
        return Vocabulary(**_lifecycle(source), extensible=source.extensible, codes=_sorted(source.codes))

    def _record(self, name: str, source: RecordSource) -> Record:
        self._check_lifecycle("records", name, source)
        all_variants = tuple(sorted(self.header.variants))
        fields = self._attributes("records", name, source.fields, None, all_variants)
        return Record(**_lifecycle(source), fields=fields)

    def _entity(self, name: str, source: EntityTypeSource) -> EntityType:
        self._check_lifecycle("entities", name, source)
        variants = self._variants("entities", name, "privacy", source.privacy)
        self._known("entities", name, "namespace", [source.namespace], self.header.namespaces, "namespace")
        self._known("entities", name, "dataset", [source.dataset], self.header.datasets, "dataset")
        self._known("entities", name, "aliases", source.aliases, self.header.alias_types, "alias type")
        self._check_data_sources("entities", name, source.depends_on)
        return EntityType(
            **_lifecycle(source),
            privacy=source.privacy,
            variants=variants,
            namespace=source.namespace,
            names_unique=source.names_unique,
            dataset=source.dataset,
            depends_on=tuple(sorted(set(source.depends_on))),
            aliases=source.aliases,
            attributes=self._attributes("entities", name, source.attributes, source.privacy, variants),
        )

    def _relation(self, name: str, source: RelationSource) -> Relation:
        kind = "relations"
        self._check_lifecycle(kind, name, source)
        variants = self._variants(kind, name, "privacy", source.privacy)
        self._known(kind, name, "from", source.sources, self.entities, "entity type")
        self._known(kind, name, "to", source.targets, self.entities, "entity type")
        if not SNAKE_CASE.match(source.inverse):
            self._report(kind, name, "inverse", "is not snake_case")
        clashes = [
            other
            for other, relation in self.relations.items()
            if other != name and source.inverse in (other, relation.inverse)
        ]
        if source.inverse in self.relations or clashes:
            self._report(kind, name, "inverse", f"{source.inverse!r} is already a relation or another inverse")
        for key in source.instance_key:
            if key not in source.attributes:
                self._report(kind, name, "instance_key", f"{key!r} is not an attribute of the relation")
        if source.multiplicity is Multiplicity.ONE and source.instance_key:
            self._report(kind, name, "instance_key", "a relation with multiplicity one has no instance key")
        self._check_derivation(name, source)
        return Relation(
            **_lifecycle(source),
            privacy=source.privacy,
            variants=variants,
            sources=source.sources,
            targets=source.targets,
            inverse=source.inverse,
            multiplicity=source.multiplicity,
            instance_key=source.instance_key,
            validity=source.validity,
            dataset=source.dataset,
            depends_on=self._relation_data_sources(name, source),
            derivation=source.derivation,
            attributes=self._attributes(kind, name, source.attributes, source.privacy, variants),
        )

    def _check_data_sources(self, kind: str, name: str, codes: Iterable[str]) -> None:
        codes = list(codes)
        if not codes:
            self._report(kind, name, "depends_on", "names at least one data source")
        known = self.vocabularies.get("data_source")
        for code in codes:
            if known is None or code not in known.codes:
                self._report(kind, name, "depends_on", f"unknown data source {code!r}")

    def _relation_data_sources(self, name: str, source: RelationSource) -> tuple[str, ...]:
        """A stored relation declares its data sources. A derived one takes them from its inputs."""
        derivation = source.derivation
        if derivation is None:
            self._check_data_sources("relations", name, source.depends_on)
            return tuple(sorted(set(source.depends_on)))
        if source.depends_on:
            self._report(
                "relations", name, "depends_on", "a derived relation takes its data sources from what it derives from"
            )
        inputs = [*(derivation.union or ()), *filter(None, [derivation.closure])]
        found = {code for member in inputs if member in self.relations for code in self.relations[member].depends_on}
        return tuple(sorted(found))

    def _check_derivation(self, name: str, source: RelationSource) -> None:
        kind = "relations"
        derivation = source.derivation
        if derivation is None:
            if source.dataset is None:
                self._report(kind, name, "dataset", "a stored relation names its dataset")
            else:
                self._known(kind, name, "dataset", [source.dataset], self.header.datasets, "dataset")
            return
        if source.dataset is not None:
            self._report(kind, name, "dataset", "a derived relation is computed by readers and has no dataset")
        if (derivation.union is None) == (derivation.closure is None):
            self._report(kind, name, "derivation", "sets exactly one of union and closure")
            return
        if derivation.union is not None and not derivation.union:
            self._report(kind, name, "derivation.union", "names at least one relation")
        for member in derivation.union or ():
            relation = self.relations.get(member)
            if relation is None or relation.derivation is not None:
                self._report(kind, name, "derivation.union", f"{member!r} is not a stored relation")
            elif not (set(relation.sources) <= set(source.sources) and set(relation.targets) <= set(source.targets)):
                self._report(kind, name, "derivation.union", f"{member!r} connects entity types outside the union")
        if derivation.closure is not None:
            relation = self.relations.get(derivation.closure)
            if relation is None or relation.derivation is not None:
                self._report(kind, name, "derivation.closure", f"{derivation.closure!r} is not a stored relation")
            elif not (set(source.sources) <= set(relation.sources) and set(source.targets) <= set(relation.targets)):
                # A closure only ever reaches the targets of the relation it walks.
                message = f"{derivation.closure!r} does not connect the declared entity types"
                self._report(kind, name, "derivation.closure", message)
        self._check_derived_privacy(name, source, [*(derivation.union or ()), *filter(None, [derivation.closure])])

    def _check_derived_privacy(self, name: str, source: RelationSource, inputs: Iterable[str]) -> None:
        """A derived relation cannot be visible where a relation it derives from is not."""
        derived = self.header.privacy_classes.get(source.privacy)
        for member in inputs:
            relation = self.relations.get(member)
            member_class = self.header.privacy_classes.get(relation.privacy) if relation else None
            if derived and member_class and not set(derived.variants) <= set(member_class.variants):
                self._report("relations", name, "privacy", f"is less strict than {member!r}, which it derives from")

    def _known(
        self, kind: str, name: str, field: str, values: Iterable[str], known: Mapping[str, object], noun: str
    ) -> None:
        for value in values:
            if value not in known:
                self._report(kind, name, field, f"unknown {noun} {value!r}")


def _version(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _lifecycle(source: LifecycleSource) -> dict[str, Any]:
    return {field: getattr(source, field) for field in LifecycleSource.model_fields}


def _sorted(mapping: Mapping[str, Any]) -> dict[str, Any]:
    return {key: mapping[key] for key in sorted(mapping)}


def main(argv: list[str]) -> int:
    try:
        compiled = compile_registry().to_json()
    except RegistryError as error:
        print("\n".join(error.problems), file=sys.stderr)
        return 1
    if "--check" in argv:
        if DESCRIPTOR_FILE.read_text() != compiled:
            print(f"{DESCRIPTOR_FILE.name} is stale: run 'make registry'", file=sys.stderr)
            return 1
        print(f"{DESCRIPTOR_FILE.name} is up to date")
        return 0
    DESCRIPTOR_FILE.write_text(compiled)
    print(f"wrote {DESCRIPTOR_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
