# Registry

The source of truth for the organizational data contract (OCPCRT-1031). It declares every entity type, relation, vocabulary and record that publications may contain, with the metadata people and assistants need to use them. `make registry` compiles it into `src/orgdata_contract/descriptor.json`, the descriptor that every publication carries, and `make registry-check` fails CI when the committed descriptor is stale.

This first version covers what the shared organizational fixture and the cookbook use. Coverage assignments, escalation contacts and the remaining stanzas join later.

## Layout

- `registry.yaml` holds the registry version, the privacy classes and the variants each one allows, the identity namespaces, the alias types and the datasets.
- `vocabularies/`, `records/`, `entities/` and `relations/` hold one element per file, named after the element.

## Rules the compiler enforces

- Every element has a summary, a description, an owner, a stability level and the version that introduced it. A deprecated element names its replacement and removal date.
- Entity types and relations declare one privacy class and never a variant list. The compiled descriptor records the variants that follow from the class. An attribute may declare a stricter class than its element, never a looser one.
- Every reference resolves: entity types, namespaces, datasets, alias types, vocabularies in `code:` types, records in `record:` types and entity types in `ref:` types.
- A relation that allows several instances per pair declares an instance key made of its own attributes, never a list position or a source location.
- A stored relation names its dataset. A derived relation, a union of stored relations or the closure of one, has no dataset, because readers compute it.
- Every entity type and stored relation lists the data sources it depends on, from the `data_source` vocabulary. A derived relation takes the union of its inputs' sources. Publications mark an element `incomplete` when one of its sources was not read completely, so readers know which answers an outage affects and which stay usable.
- Inverse names are unique across relations and their inverses.
- Every problem is reported with the file and the field it concerns.

## Choices for review

- `bot` is `organizational`, because an automation account is not a person. `employee` and `external` are `personal`.
- Free text is `personal` until descriptions pass a public-text review, because it can name people: the `description` of organizations, pillars, team groups, teams and components, and of context items. The PII-free variant leaves it out.
- Every variant's descriptor lists every element with the variants that carry it, so a consumer can see what exists and what a stronger grant would add. Element names and descriptions are public text and are reviewed as such. An element whose existence is itself sensitive needs another mechanism, which the registry does not offer.
- Vocabularies whose values grow, such as role types and component kinds, are extensible and publish string codes. `inheritance_mode` is closed.
- The `context_type` codes and descriptions are copied from orglib's `ContextType`, so both start identical.
