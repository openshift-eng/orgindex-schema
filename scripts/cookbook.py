"""Checks that cookbook entries are well formed (OCPCRT-1036).

The entries, their models and the runner live in `orgdata_contract.cookbook`, so every
implementation runs the same questions. These checks validate the entries themselves and need the
dev dependencies, such as graphql-core.
"""

from __future__ import annotations

import ast
import json
import re

from graphql import GraphQLSyntaxError, OperationDefinitionNode, VariableNode, Visitor, parse, visit

from orgdata_contract.cookbook import (
    EVALUATION_TIME_NAME,
    EVALUATION_TIME_VARIABLE,
    Answer,
    Entry,
    Fixture,
    GraphQLForm,
    PythonForm,
    load_entries,
    load_fixture,
)
from orgdata_contract.descriptor import load_descriptor

__all__ = ["Answer", "Entry", "entry_problems", "load_entries", "load_fixture", "referenced_ids"]

ENTRY_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
TOOL_NAME = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
# Dotted field names, where [] flattens a list, for example org.team.roleHolders.edges[].node.id
SELECT_PATH = re.compile(r"^(?:\[\]|[A-Za-z_]\w*(?:\[\])?)(?:\.[A-Za-z_]\w*(?:\[\])?)*$")
NAMESPACED_ID = re.compile(r"\b(?:id|ldap|gh|jira):[A-Za-z0-9][\w./-]*")
VARIANTS = frozenset(load_descriptor().variants)


def referenced_ids(entry: Entry) -> frozenset[str]:
    """Namespaced IDs an entry mentions in its query, variables, snippet or answers."""
    texts = [entry.graphql.query, json.dumps(entry.graphql.variables), entry.python.code]
    texts.extend(json.dumps(answer.model_dump(mode="json")) for answer in entry.answers)
    return frozenset(match for text in texts for match in NAMESPACED_ID.findall(text))


def entry_problems(entry: Entry, fixture: Fixture) -> list[str]:
    """What is wrong with an entry, as readable messages. An empty list means it is well formed."""
    problems: list[str] = []
    if not ENTRY_ID.match(entry.id):
        problems.append(f"entry ID {entry.id!r} is not lowercase words joined by hyphens")
    if entry.mcp_tool is not None and not TOOL_NAME.match(entry.mcp_tool):
        problems.append(f"MCP tool name {entry.mcp_tool!r} is not snake_case")
    publication = fixture.publications.get(entry.publication)
    if publication is None:
        return [*problems, f"unknown publication {entry.publication!r}"]

    dated = any(answer.evaluated_at for answer in entry.answers)
    runner_variables = {EVALUATION_TIME_VARIABLE} if dated else set()
    problems.extend(_graphql_problems(entry.graphql, runner_variables))
    problems.extend(_python_problems(entry.python))
    if dated:
        problems.extend(_evaluation_time_problems(entry))
    for form, path in (("graphql", entry.graphql.select), ("python", entry.python.select)):
        if not SELECT_PATH.match(path):
            problems.append(f"{form} select path {path!r} is not dotted field names with optional []")

    problems.extend(f"unknown ID {unknown}" for unknown in sorted(referenced_ids(entry) - publication.known_ids()))
    for answer in entry.answers:
        if answer.revision not in publication.revisions:
            problems.append(f"answer for unknown revision {answer.revision!r}")
        if answer.variant not in VARIANTS:
            problems.append(f"answer for unknown variant {answer.variant!r}")
    occasions = [(answer.revision, answer.variant, answer.evaluated_at) for answer in entry.answers]
    if len(occasions) != len(set(occasions)):
        problems.append("two answers for the same revision, variant and evaluation date")
    return problems


def _graphql_problems(form: GraphQLForm, runner_variables: set[str]) -> list[str]:
    try:
        document = parse(form.query)
    except GraphQLSyntaxError as error:
        return [f"GraphQL does not parse: {error.message}"]
    operations = [node for node in document.definitions if isinstance(node, OperationDefinitionNode)]
    if len(operations) != 1:
        return [f"GraphQL defines {len(operations)} operations instead of one"]
    declared = {definition.variable.name.value for definition in operations[0].variable_definitions or ()}
    problems = [
        f"GraphQL variable ${name} has no value" for name in sorted(declared - set(form.variables) - runner_variables)
    ]
    problems.extend(f"value for undeclared GraphQL variable ${name}" for name in sorted(set(form.variables) - declared))
    return problems


def _python_problems(form: PythonForm) -> list[str]:
    try:
        module = ast.parse(form.code)
    except SyntaxError as error:
        return [f"Python does not parse: {error.msg}"]
    if not module.body or not isinstance(module.body[-1], ast.Expr):
        return ["Python snippet does not end in an expression that gives the result"]
    return []


def _evaluation_time_problems(entry: Entry) -> list[str]:
    """A dated answer only means something if both forms pass its evaluation time on."""
    problems: list[str] = []
    try:
        document = parse(entry.graphql.query)
    except GraphQLSyntaxError:
        return problems
    operations = [node for node in document.definitions if isinstance(node, OperationDefinitionNode)]
    declared = {d.variable.name.value for op in operations for d in op.variable_definitions or ()}
    used: set[str] = set()

    class _Uses(Visitor):
        def enter_variable(self, node: VariableNode, *_: object) -> None:
            used.add(node.name.value)

    for operation in operations:
        visit(operation.selection_set, _Uses())
    if EVALUATION_TIME_VARIABLE not in declared:
        problems.append(f"dated answers need the GraphQL variable ${EVALUATION_TIME_VARIABLE}")
    elif EVALUATION_TIME_VARIABLE not in used:
        problems.append(f"GraphQL declares ${EVALUATION_TIME_VARIABLE} but never uses it")
    try:
        names = {node.id for node in ast.walk(ast.parse(entry.python.code)) if isinstance(node, ast.Name)}
    except SyntaxError:
        return problems
    if EVALUATION_TIME_NAME not in names:
        problems.append(f"dated answers need the Python name {EVALUATION_TIME_NAME}")
    return problems
