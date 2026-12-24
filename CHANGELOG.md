# Changelog

All notable changes to orgdata-contract are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). The package version and the
registry version share a compatibility prefix, see [COMPATIBILITY.md](COMPATIBILITY.md).

The orgindex-schema changelog continues on the `release-0.1` branch.

## [Unreleased]

### Added
- The `orgdata-contract` package, published from this repository in place of
  `orgindex-schema`, whose 0.1.x line continues on the `release-0.1` branch.
- `orgdata_contract.legacy`, which re-exports the orgindex-schema 0.x index models, so
  both import paths give the same classes.
- The first registry of the new contract (`registry/`), compiled by `make registry` into
  `src/orgdata_contract/descriptor.json` and checked for drift by `make registry-check`.
  It covers the entity types, relations, vocabularies and records the shared
  organizational fixture uses.
- `orgdata_contract.publication`, the publication format producers write and readers verify:
  the manifest, the dataset header, element statuses, the canonical form and the digests.
- Data sources as an extensible vocabulary. Each entity type and stored relation declares the
  sources it depends on, each source observation records its instance, revision, time and
  completeness, and the `incomplete` element status marks what an incomplete read affects.
- `orgdata_contract.cookbook`, which ships the cookbook with the package: its entries, with
  answers per revision and variant, the fixture publications the producer writes for each
  revision, and the runner that evaluates Python snippets, select paths and answers. Readers
  install `orgdata-contract[cookbook]` to run it.
- A cookbook of questions about the organizational data contract, each
  with a GraphQL query, an equivalent Python snippet and the expected answer on a
  fixture revision. CI checks the draft entries' shape until the reader can run them.
