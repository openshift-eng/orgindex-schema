"""The publication format that producers write and readers verify (OCPCRT-1042).

A publication holds one directory per variant, the unit an audience's bucket receives:
`manifest.json`, the `descriptor.json` the data was produced under, and one JSON Lines artifact
per dataset. An artifact starts with a header that gives every element of its dataset a status,
followed by one object per entity and one array per assignment:

    {"dataset":"people","primitive_version":1,"registry_version":"0.2.0","status":{...},"variant":"full"}
    {"attrs":{"display_name":"Alice"},"id":"ldap:alice","type":"employee"}
    ["role_holder","id:team-beta","ldap:bob",{"role":"manager"}]

Entities are sorted by ID and assignments by their canonical JSON, so equal content gives equal bytes.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, JsonValue

MANIFEST_FILE = "manifest.json"
DESCRIPTOR_FILE = "descriptor.json"
# Bumped whenever the canonical form or the digest inputs change, so equal digests always mean
# equal content under the same rules.
DIGEST_RULES = 1


class ElementStatus(StrEnum):
    """Whether a variant carries an element, and what its absence of a fact means.

    present: produced, and every data source it depends on was read completely, so a missing
    fact is a confirmed negative. incomplete: produced, but a data source it depends on was
    incomplete, so the facts present are true and a missing one proves nothing. redacted:
    withheld from this variant. not_produced: never computed by this producer.
    """

    PRESENT = "present"
    INCOMPLETE = "incomplete"
    REDACTED = "redacted"
    NOT_PRODUCED = "not_produced"


class Encoding(StrEnum):
    JSON_LINES = "jsonl"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SourceObservation(_Model):
    """One read of a data source.

    source is a code of the registry's data_source vocabulary, which grows. instance names the
    deployment read, such as the configuration repository or the directory host, and revision
    the state observed, such as a commit or a snapshot identifier.
    """

    source: str
    instance: str | None = None
    revision: str | None = None
    observed_at: datetime
    complete: bool


class FileEntry(_Model):
    path: str
    sha256: str
    size: int


class ArtifactEntry(FileEntry):
    dataset: str
    encoding: Encoding
    records: int
    semantic_digest: str


class Manifest(_Model):
    """One audience's view of a publication. Every variant's manifest carries the same publication ID."""

    publication_id: str
    created_at: datetime
    variant: str
    registry_version: str
    primitive_version: int
    producer_version: str
    digest_rules: int
    publication_digest: str
    descriptor: FileEntry
    sources: tuple[SourceObservation, ...]
    artifacts: tuple[ArtifactEntry, ...]


class DatasetHeader(_Model):
    """The first line of an artifact."""

    dataset: str
    variant: str
    registry_version: str
    primitive_version: int
    status: dict[str, ElementStatus]


def canonical_json(value: JsonValue) -> str:
    """The canonical form of a record: sorted keys, no whitespace, UTF-8 kept as is."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def publication_digest(artifacts: Iterable[ArtifactEntry]) -> str:
    """The digest of a variant's content: its datasets' semantic digests under the digest rules."""
    pairs = sorted((artifact.dataset, artifact.semantic_digest) for artifact in artifacts)
    lines = [f"rules {DIGEST_RULES}", *(f"{dataset} {digest}" for dataset, digest in pairs)]
    return sha256("\n".join(lines).encode())
