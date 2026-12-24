"""The compiled registry descriptor that producers, readers and generators share (OCPCRT-1031).

`scripts/registry.py` compiles the YAML registry into `descriptor.json`. Every element of the
descriptor states the variants that may contain it, derived from its privacy class, so consumers
never derive visibility themselves.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

DESCRIPTOR_FILE = Path(__file__).with_name("descriptor.json")


class Stability(StrEnum):
    EXPERIMENTAL = "experimental"
    BETA = "beta"
    STABLE = "stable"
    DEPRECATED = "deprecated"


class Multiplicity(StrEnum):
    ONE = "one"
    MANY = "many"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Deprecation(_Model):
    replacement: str
    removal: str


class Lifecycle(_Model):
    summary: str
    description: str
    owner: str
    stability: Stability
    since: str
    deprecated: Deprecation | None = None


class PrivacyClass(_Model):
    description: str
    variants: tuple[str, ...]


class Described(_Model):
    description: str


class Attribute(_Model):
    """An attribute of an entity type or relation, or a field of a record.

    privacy is the attribute's effective class: its element's class unless it declares a stricter
    one. A record field without a class has privacy None and takes the visibility of the attribute
    that holds the record. A record field that declares a class narrows that visibility further.
    """

    type: str
    summary: str
    optional: bool
    privacy: str | None
    variants: tuple[str, ...]
    filterable: bool
    orderable: bool


class Primitive(StrEnum):
    STRING = "string"
    TEXT = "text"
    INTEGER = "integer"
    BOOLEAN = "boolean"
    DATE = "date"
    DATETIME = "datetime"
    URL = "url"
    ID = "id"


class TypeKind(StrEnum):
    PRIMITIVE = "primitive"
    CODE = "code"
    RECORD = "record"
    REF = "ref"
    LIST = "list"


_REFERENCE_KINDS = frozenset({TypeKind.CODE, TypeKind.RECORD, TypeKind.REF})
_LIST_TYPE = re.compile(r"^list\[(.+)\]$")


@dataclass(frozen=True)
class ValueType:
    """A parsed attribute type: a primitive, a vocabulary code, a record, an entity reference or a list.

    name is the primitive, the vocabulary, the record or the entity type. item is a list's element type.
    """

    kind: TypeKind
    name: str
    item: ValueType | None = None


def parse_type(type_name: str) -> ValueType:
    """Parse a registry type, such as text, code:role_type, record:context_item or list[ref:team].

    The compiler, the producer and the readers share this one grammar. Raises ValueError for any
    other spelling. Whether the named vocabulary, record or entity type exists is the caller's check.
    """
    if inner := _LIST_TYPE.match(type_name):
        return ValueType(TypeKind.LIST, type_name, parse_type(inner.group(1)))
    prefix, separator, target = type_name.partition(":")
    if separator:
        if prefix not in _REFERENCE_KINDS or not target:
            raise ValueError(f"unknown type {type_name!r}")
        return ValueType(TypeKind(prefix), target)
    if type_name not in Primitive.__members__.values():
        raise ValueError(f"unknown type {type_name!r}")
    return ValueType(TypeKind.PRIMITIVE, type_name)


class Vocabulary(Lifecycle):
    extensible: bool
    codes: dict[str, str]


class Record(Lifecycle):
    fields: dict[str, Attribute]


class EntityType(Lifecycle):
    privacy: str
    variants: tuple[str, ...]
    namespace: str
    names_unique: bool
    dataset: str
    depends_on: tuple[str, ...] = Field(description="Data sources the entities are resolved from")
    aliases: tuple[str, ...]
    attributes: dict[str, Attribute]


class Derivation(_Model):
    union: tuple[str, ...] | None = None
    closure: str | None = None


class Relation(Lifecycle):
    privacy: str
    variants: tuple[str, ...]
    sources: tuple[str, ...] = Field(description="Entity types a relation starts from")
    targets: tuple[str, ...] = Field(description="Entity types a relation points to")
    inverse: str
    multiplicity: Multiplicity
    instance_key: tuple[str, ...]
    validity: bool
    dataset: str | None
    depends_on: tuple[str, ...] = Field(
        description="Data sources the assignments are resolved from, the union of its inputs' for a derived relation"
    )
    derivation: Derivation | None
    attributes: dict[str, Attribute]


class Descriptor(_Model):
    registry_version: str
    primitive_version: int
    privacy_classes: dict[str, PrivacyClass]
    variants: dict[str, Described]
    namespaces: dict[str, Described]
    alias_types: dict[str, Described]
    datasets: dict[str, Described]
    vocabularies: dict[str, Vocabulary]
    records: dict[str, Record]
    entity_types: dict[str, EntityType]
    relations: dict[str, Relation]

    def to_json(self) -> str:
        """Deterministic JSON. The compiler sorts every mapping, fields keep model order."""
        return self.model_dump_json(indent=2) + "\n"


def load_descriptor(path: Path = DESCRIPTOR_FILE) -> Descriptor:
    return Descriptor.model_validate_json(path.read_bytes())
