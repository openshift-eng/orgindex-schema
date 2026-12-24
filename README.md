# orgdata-contract

The organizational data contract for Cyborg: the registry that declares what organizational data exists, what it means and who may see it, the descriptor that every publication carries, and a cookbook of verified questions. Primarily for internal Red Hat / openshift-eng use.

This repository used to publish `orgindex-schema`. Its 0.1.x line continues on the `release-0.1` branch, and `orgdata_contract.legacy` re-exports it while consumers migrate (OCPCRT-1035).

## What it contains

- `registry/`: the source of truth, with entity types, relations, vocabularies and records, one YAML file per element. See [registry/README.md](registry/README.md).
- `src/orgdata_contract/descriptor.json`: the compiled descriptor, with its typed model in `orgdata_contract.descriptor`.
- `src/orgdata_contract/legacy.py`: the 0.x index models, re-exported from `orgindex-schema`.
- `src/orgdata_contract/cookbook/`: questions with GraphQL and Python answers on fixture revisions, the fixture publications they run against, and the runner in `orgdata_contract.cookbook`. Readers and the GraphQL service install `orgdata-contract[cookbook]` and answer the same questions. See [the cookbook README](src/orgdata_contract/cookbook/README.md).

## Installation

```bash
pip install orgdata-contract
```

## Usage

```python
from orgdata_contract.descriptor import load_descriptor

descriptor = load_descriptor()
team = descriptor.entity_types["team"]
print(team.summary, team.variants)

# The 0.x index document, the same class orgindex_schema exports.
from orgdata_contract.legacy import ComprehensiveIndexModel
```

## Development

```bash
uv run --extra dev pytest   # run anything through uv
make registry               # recompile the descriptor after editing the registry
make all                    # the full gate CI runs
```

See [CONTRIBUTING.md](CONTRIBUTING.md), [COMPATIBILITY.md](COMPATIBILITY.md) and [RELEASING.md](RELEASING.md).
