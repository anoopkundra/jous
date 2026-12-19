"""Operator-only, single-operation managed Development migration runner.

This module is not imported by the API. It never reads a dotenv file and
accepts no revision arguments: its sealed authority fixes 0009 -> 0018.
"""
import asyncio
import ast
import hashlib
import os
from pathlib import Path
import re
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

_SOURCE_ROOT = str(Path(__file__).resolve().parents[1] / "src")
if _SOURCE_ROOT not in sys.path:
    sys.path.insert(0, _SOURCE_ROOT)

from jous_api.config import load_controlled_development_migration_settings
from jous_api.development_migration_authority import (
    START_REVISION, TARGET_REVISION, DevelopmentMigrationRejected, _issue_for_operator_runner,
    validate_authority,
)
from jous_api import migration_transport


_VERSION_SQL = "SELECT version_num FROM public.alembic_version ORDER BY version_num"
_OPERATOR_ENTRY_ACTIVE = False
_SAFE_HOLD_CODES = frozenset((
    "0018_COLUMN_CONTRACT_REJECTED", "0018_COLUMN_DEFINITION_REJECTED",
    "0018_CONSTRAINT_DEFINITION_REJECTED", "0018_CONSTRAINT_IDENTITY_REJECTED",
    "0018_EXTRA_TABLE_CONSTRAINT_REJECTED", "0018_EXTRA_TABLE_INDEX_REJECTED",
    "0018_EXTRA_TABLE_TRIGGER_REJECTED", "0018_FUNCTION_DEFINITION_REJECTED",
    "0018_FUNCTION_IDENTITY_REJECTED", "0018_INDEX_DEFINITION_REJECTED",
    "0018_INDEX_IDENTITY_REJECTED", "0018_POLICY_DEFINITION_REJECTED",
    "0018_POLICY_IDENTITY_REJECTED", "0018_RLS_FORCE_CONTRACT_REJECTED",
    "0018_TRIGGER_DEFINITION_REJECTED", "0018_TRIGGER_IDENTITY_REJECTED",
    "ALEMBIC_TRANSACTION_OWNERSHIP_LOST", "ALEMBIC_VERSION_STATE_REJECTED",
    "CALLER_TRANSACTION_REQUIRED", "DEVELOPMENT_DATABASE_IDENTITY_REJECTED",
    "DEVELOPMENT_RLS_PRESTATE_REJECTED", "DEVELOPMENT_ROLE_STATE_REJECTED",
    "DEVELOPMENT_START_REVISION_REJECTED", "DEVELOPMENT_TARGET_IDENTITY_REJECTED",
    "ECONOMIC_PROCESSOR_ALLOWLIST_REJECTED", "MIGRATION_CERTIFICATION_REJECTED",
    "MIGRATION_CONNECTION_NOT_FRESH", "NEW_PRICE_TABLES_NOT_EMPTY",
    "POST_MIGRATION_REVISION_REJECTED", "PREEXISTING_COLUMN_REMOVED",
    "PREEXISTING_DATA_CHANGED", "PREEXISTING_GRANTS_CHANGED",
    "PREEXISTING_POLICIES_CHANGED", "PREEXISTING_RLS_CHANGED",
    "PREREQUISITE_ROLE_STATE_CHANGED", "PRICE_FUNCTION_SECURITY_REJECTED",
    "PRICE_INDEX_CONTRACT_REJECTED", "PRICE_POLICY_CONTRACT_REJECTED",
    "PRICE_TRIGGER_BINDING_REJECTED", "PUBLISHED_MIGRATION_CONTRACT_INCOMPLETE",
    "PUBLISHED_MIGRATION_CONTRACT_UNAVAILABLE", "ROUTE_DECISIONS_OWNER_REJECTED",
    "RUNTIME_CEPC_GRANT_REJECTED", "RUNTIME_PRICE_GRANTS_NOT_EXACT",
    "RUNTIME_PRICE_GRANT_BROADENED", "RUNTIME_PRICE_GRANT_REJECTED",
    "RUNTIME_PRICE_PRIVILEGE_BROADENED", "SECURITY_READER_PRICE_ACCESS_REJECTED",
    "UNEXPECTED_PRICE_ROLE_GRANT",
))
_SAFE_REJECTION_CODES = frozenset((
    "DEVELOPMENT_MIGRATION_AUTHORITY_CLOSED",
    "DEVELOPMENT_MIGRATION_ISSUER_CLOSED",
    "CONTROLLED_DEVELOPMENT_MIGRATION_REJECTED",
    "CONTROLLED_DEVELOPMENT_TARGET_REJECTED",
    "DEVELOPMENT_MIGRATION_ENVIRONMENT_REJECTED",
    "CONTROLLED_DEVELOPMENT_TRANSPORT_REJECTED",
    "CALLER_TRANSACTION_REQUIRED",
    "CALLER_TRANSACTION_OWNERSHIP_LOST",
))
_PRICE_TABLES = ("customer_commercial_price_versions", "customer_commercial_price_events")
_CHAIN_NEW_TABLES = frozenset((
    "supplier_economic_evidence", "economic_reconciliation_results",
    "provider_connections", "provider_connection_events",
    "provider_data_transmission_authorizations", *_PRICE_TABLES,
))
_CEPC_COLUMNS = ("customer_price_authority_id", "customer_price_authority_version",
                 "customer_price_authority_digest", "customer_effective_cost_usd")
_CONSTRAINTS = (
    "pk_customer_commercial_price_versions", "uq_customer_commercial_price_digest",
    "uq_customer_commercial_price_decision_binding", "fk_customer_commercial_price_organization",
    "fk_customer_commercial_price_project", "ck_customer_commercial_price_versions",
    "ck_customer_commercial_price_authority", "ck_customer_commercial_price_terms",
    "ck_customer_commercial_price_rates", "ck_customer_commercial_price_fee",
    "ck_customer_commercial_price_approval", "ck_customer_commercial_price_evidence_type",
    "ck_customer_commercial_price_interval", "ck_customer_commercial_price_evidence",
    "customer_commercial_price_events_pkey", "fk_customer_commercial_price_event_authority",
    "fk_customer_commercial_price_event_replacement", "ck_customer_commercial_price_event_kind",
    "ck_customer_commercial_price_event_shape", "ck_customer_commercial_price_event_evidence",
    "ck_route_decisions_customer_price_binding", "fk_route_decisions_customer_price",
)
_INDEXES = ("uq_customer_price_single_supersession", "uq_customer_price_single_revocation",
            "ix_customer_price_scope_lookup", "ix_customer_price_events_authority")
_FUNCTIONS = ("guard_customer_commercial_price_immutable", "validate_customer_price_event",
              "validate_route_decision_customer_price")
_TRIGGERS = ("customer_commercial_price_versions_immutable",
             "customer_commercial_price_events_immutable", "customer_commercial_price_event_guard",
             "route_decision_customer_price_guard")
_POLICIES = ("jous_customer_price_select", "jous_customer_price_events_select")
_VERSION_SELECT = (
    "authority_id", "authority_version", "authority_digest", "organization_id", "project_id",
    "logical_model_id", "logical_model_version", "supplier_id", "route_id", "route_version",
    "supply_authority", "authority_kind", "service_tier", "billing_basis", "currency",
    "input_rate_per_million", "cached_input_rate_per_million", "output_rate_per_million",
    "request_fee_applicable", "customer_request_fee_usd", "fee_basis_verified", "source_id",
    "source_version", "evidence_type", "evidence_reference", "evidence_digest", "approval_status",
    "approved_by", "approved_at", "effective_from", "valid_until", "created_at",
)
_EVENT_SELECT = (
    "authority_id", "authority_version", "authority_digest", "event_kind", "occurred_at",
    "replacement_authority_id", "replacement_authority_version", "replacement_authority_digest",
    "effective_boundary", "dispatch_honor_until", "evidence_reference", "evidence_digest",
)
_ECONOMIC_PROCESSOR_SELECT = frozenset((
    "usage_event_id", "organization_id", "project_id", "actor_user_id", "task_id",
    "dispatch_claim_id", "execution_id", "supplier_id", "input_tokens", "output_tokens",
    "route_decision_id", "usage_status", "evidence_sha256", "observed_at",
    "cached_input_tokens",
))
_PROTECTED_ROLE_ATTRIBUTES = {
    # role name: LOGIN, SUPERUSER, BYPASSRLS, CREATEDB, CREATEROLE,
    # REPLICATION, INHERIT. These are the published Jous role contracts.
    "jous_runtime": (True, False, False, False, False, False, False),
    "jous_security_reader": (False, False, False, False, False, False, False),
    "jous_economic_processor": (True, False, False, False, False, False, False),
}
_OBSERVED_ROLE_NAMES = frozenset((
    "jous_runtime", "jous_security_reader", "jous_economic_processor",
    "anon", "authenticated", "service_role",
))
_BOOTSTRAP_GRANTOR_OID = 10
_OPTIONAL_PLATFORM_MEMBERSHIP_OPTIONS = {
    ("postgres", "anon"): (True, True, True),
    ("postgres", "authenticated"): (True, True, True),
    ("postgres", "service_role"): (True, True, True),
    ("authenticator", "anon"): (False, False, True),
    ("authenticator", "authenticated"): (False, False, True),
    ("authenticator", "service_role"): (False, False, True),
    ("supabase_realtime_admin", "anon"): (False, False, True),
    ("supabase_realtime_admin", "authenticated"): (False, False, True),
    ("supabase_realtime_admin", "service_role"): (False, False, True),
}


def _normalize_catalog_sql(value):
    """Normalize harmless identifier quoting and whitespace, preserving literals."""
    if value is None:
        return None
    source, output, in_literal, pending_space = str(value), [], False, False
    index = 0
    while index < len(source):
        char = source[index]
        if char == "'":
            if pending_space and output and output[-1] != " ":
                output.append(" ")
            pending_space = False
            output.append(char)
            if in_literal and index + 1 < len(source) and source[index + 1] == "'":
                output.append("'")
                index += 1
            else:
                in_literal = not in_literal
        elif not in_literal and char == '"':
            pass
        elif not in_literal and char.isspace():
            pending_space = True
        else:
            if pending_space and output and output[-1] != " ":
                output.append(" ")
            pending_space = False
            output.append(char if in_literal else char.casefold())
        index += 1
    normalized = "".join(output).strip()
    normalized = re.sub(r"^check\s*\(", "check(", normalized, flags=re.I)
    normalized = re.sub(r"(?<![\w'])public\.", "", normalized)
    normalized = re.sub(r"operator\(pg_catalog\.~\)", "~", normalized)
    normalized = re.sub(r"::(?:character varying|text)\b", "", normalized)
    # Canonicalize the formatter's CAST(expr AS type) and expr::type spellings.
    normalized = _canonicalize_casts(normalized)
    if normalized.startswith("check(") and normalized.endswith(")"):
        inner = normalized[6:-1]
        while inner.startswith("(") and inner.endswith(")") and _outer_pair_wraps_all(inner):
            inner = inner[1:-1]
        inner = _strip_atomic_parentheses(inner)
        normalized = "check(" + inner + ")"
    # Constraint deparsing may reorder referential actions without changing meaning.
    actions = re.findall(r"on (delete|update) (restrict|cascade|set null|set default|no action)", normalized)
    if len(actions) == 2 and {action[0] for action in actions} == {"delete", "update"}:
        for event, behavior in actions:
            normalized = re.sub(rf"on {event} {re.escape(behavior)}", "", normalized)
        normalized += " on delete " + next(value for event, value in actions if event == "delete")
        normalized += " on update " + next(value for event, value in actions if event == "update")
    return "".join(normalized.split())


def _strip_atomic_parentheses(value):
    """Ignore deparser-added grouping around atomic comparison terms only."""
    while True:
        depth, quoted, pairs, stack = 0, False, [], []
        index = 0
        while index < len(value):
            char = value[index]
            if char == "'":
                if quoted and index + 1 < len(value) and value[index + 1] == "'":
                    index += 1
                else:
                    quoted = not quoted
            elif not quoted and char == "(":
                stack.append(index)
                depth += 1
            elif not quoted and char == ")" and stack:
                opening = stack.pop()
                depth -= 1
                pairs.append((opening, index, depth))
            index += 1
        changed = False
        for opening, closing, _parent_depth in sorted(pairs, key=lambda pair: pair[0], reverse=True):
            inner = value[opening + 1:closing]
            local_depth, in_string, has_compare, has_boolean = 0, False, False, False
            index = 0
            while index < len(inner):
                char = inner[index]
                if char == "'":
                    if in_string and index + 1 < len(inner) and inner[index + 1] == "'":
                        index += 1
                    else:
                        in_string = not in_string
                elif not in_string and char == "(":
                    local_depth += 1
                elif not in_string and char == ")":
                    local_depth -= 1
                elif not in_string and local_depth == 0:
                    if char in "=<>!":
                        has_compare = True
                    if inner[index:index + 3] in {"and", "AND", "or", "OR"}:
                        has_boolean = True
                index += 1
            if has_compare and not has_boolean:
                value = value[:opening] + inner + value[closing + 1:]
                changed = True
                break
        if not changed:
            return value


def _outer_pair_wraps_all(value):
    depth, quoted = 0, False
    for index, char in enumerate(value):
        if char == "'":
            if quoted and index + 1 < len(value) and value[index + 1] == "'":
                continue
            quoted = not quoted
        elif not quoted and char == "(":
            depth += 1
        elif not quoted and char == ")":
            depth -= 1
            if depth == 0 and index != len(value) - 1:
                return False
    return depth == 0


def _canonicalize_casts(value):
    """Rewrite SQL CAST(expr AS type) into PostgreSQL's equivalent :: form."""
    cursor = 0
    while True:
        match = re.search(r"\bcast\(", value[cursor:], re.I)
        if not match:
            return value
        start = cursor + match.start()
        open_pos = cursor + match.end() - 1
        depth, quoted, close = 1, False, None
        index = open_pos + 1
        while index < len(value):
            char = value[index]
            if char == "'":
                if quoted and index + 1 < len(value) and value[index + 1] == "'":
                    index += 1
                else:
                    quoted = not quoted
            elif not quoted and char == "(":
                depth += 1
            elif not quoted and char == ")":
                depth -= 1
                if depth == 0:
                    close = index
                    break
            index += 1
        if close is None:
            return value
        body = value[open_pos + 1:close]
        depth, quoted, as_pos = 0, False, None
        for pos in range(len(body)):
            char = body[pos]
            if char == "'":
                quoted = not quoted
            elif not quoted and char == "(":
                depth += 1
            elif not quoted and char == ")":
                depth -= 1
            elif not quoted and depth == 0 and body[pos:pos + 4].casefold() == " as ":
                as_pos = pos
                break
        if as_pos is None:
            cursor = close + 1
            continue
        expression, target_type = body[:as_pos].strip(), body[as_pos + 4:].strip()
        value = value[:start] + "(" + expression + ")::" + target_type + value[close + 1:]
        cursor = start + len(expression) + len(target_type) + 4


def _definition_map_matches(actual, expected):
    """Exact name-to-definition comparison used by catalog gates and fixture tests."""
    return ({name: _normalize_catalog_sql(definition) for name, definition in actual.items()} ==
            {name: _normalize_catalog_sql(definition) for name, definition in expected.items()})


# These are exact source/catalog pairs observed for PostgreSQL 17.11 by the
# A11D1 disposable-cluster reproduction. Keep this contract separate from the
# generic SQL normalizer: an unrecorded source or catalog form must HOLD.
_PG17_CHECK_DEFINITION_PAIRS = {
    "ck_customer_commercial_price_approval": (
        "CHECK(approval_status='APPROVED' AND\n"
        "        pg_catalog.isfinite(approved_at) AND pg_catalog.isfinite(created_at) AND\n"
        "        approved_at<=effective_from AND created_at>=approved_at)",
        "CHECK (approval_status::text = 'APPROVED'::text AND isfinite(approved_at) AND "
        "isfinite(created_at) AND approved_at <= effective_from AND created_at >= approved_at)",
    ),
    "ck_customer_commercial_price_authority": (
        "CHECK(supply_authority IN ('CUSTOMER_AUTHORIZED','JOUS_QUALIFIED') AND\n"
        "        ((supply_authority='CUSTOMER_AUTHORIZED' AND authority_kind='CUSTOMER_PROVIDER_TERMS') OR\n"
        "         (supply_authority='JOUS_QUALIFIED' AND authority_kind='JOUS_CUSTOMER_OFFER')))",
        "CHECK ((supply_authority::text = ANY (ARRAY['CUSTOMER_AUTHORIZED'::character varying, "
        "'JOUS_QUALIFIED'::character varying]::text[])) AND (supply_authority::text = "
        "'CUSTOMER_AUTHORIZED'::text AND authority_kind::text = 'CUSTOMER_PROVIDER_TERMS'::text "
        "OR supply_authority::text = 'JOUS_QUALIFIED'::text AND authority_kind::text = "
        "'JOUS_CUSTOMER_OFFER'::text))",
    ),
    "ck_customer_commercial_price_event_kind": (
        "CHECK(event_kind IN ('REVOKED','SUPERSEDED_FOR_NEW_SELECTION'))",
        "CHECK (event_kind::text = ANY (ARRAY['REVOKED'::character varying, "
        "'SUPERSEDED_FOR_NEW_SELECTION'::character varying]::text[]))",
    ),
    "ck_customer_commercial_price_event_shape": (
        "CHECK(\n"
        "        (event_kind='REVOKED' AND replacement_authority_id IS NULL AND "
        "replacement_authority_version IS NULL AND\n"
        "         replacement_authority_digest IS NULL AND effective_boundary IS NULL AND "
        "dispatch_honor_until IS NULL) OR\n"
        "        (event_kind='SUPERSEDED_FOR_NEW_SELECTION' AND replacement_authority_id IS NOT NULL AND\n"
        "         replacement_authority_version IS NOT NULL AND "
        "replacement_authority_version>authority_version AND\n"
        "         replacement_authority_digest IS NOT NULL AND\n"
        "         effective_boundary IS NOT NULL AND dispatch_honor_until IS NOT NULL AND\n"
        "         dispatch_honor_until>=effective_boundary AND occurred_at<=effective_boundary))",
        "CHECK (event_kind::text = 'REVOKED'::text AND replacement_authority_id IS NULL AND "
        "replacement_authority_version IS NULL AND replacement_authority_digest IS NULL AND "
        "effective_boundary IS NULL AND dispatch_honor_until IS NULL OR "
        "event_kind::text = 'SUPERSEDED_FOR_NEW_SELECTION'::text AND "
        "replacement_authority_id IS NOT NULL AND replacement_authority_version IS NOT NULL AND "
        "replacement_authority_version > authority_version AND replacement_authority_digest IS NOT NULL "
        "AND effective_boundary IS NOT NULL AND dispatch_honor_until IS NOT NULL AND "
        "dispatch_honor_until >= effective_boundary AND occurred_at <= effective_boundary)",
    ),
    "ck_customer_commercial_price_evidence_type": (
        "CHECK(\n"
        "        (authority_kind='CUSTOMER_PROVIDER_TERMS' AND evidence_type IN\n"
        "          ('CUSTOMER_ACCOUNT_TERMS','CUSTOMER_CONTRACT_SCHEDULE',"
        "'VERIFIED_PUBLIC_PRICE_APPLICABILITY')) OR\n"
        "        (authority_kind='JOUS_CUSTOMER_OFFER' AND evidence_type='JOUS_APPROVED_OFFER'))",
        "CHECK (authority_kind::text = 'CUSTOMER_PROVIDER_TERMS'::text AND "
        "(evidence_type::text = ANY (ARRAY['CUSTOMER_ACCOUNT_TERMS'::character varying, "
        "'CUSTOMER_CONTRACT_SCHEDULE'::character varying, "
        "'VERIFIED_PUBLIC_PRICE_APPLICABILITY'::character varying]::text[])) OR "
        "authority_kind::text = 'JOUS_CUSTOMER_OFFER'::text AND "
        "evidence_type::text = 'JOUS_APPROVED_OFFER'::text)",
    ),
    "ck_customer_commercial_price_fee": (
        "CHECK((request_fee_applicable AND customer_request_fee_usd IS NOT NULL AND\n"
        "        customer_request_fee_usd>=0 AND fee_basis_verified) OR "
        "(NOT request_fee_applicable AND customer_request_fee_usd IS NULL))",
        "CHECK (request_fee_applicable AND customer_request_fee_usd IS NOT NULL AND "
        "customer_request_fee_usd >= 0::numeric AND fee_basis_verified OR "
        "NOT request_fee_applicable AND customer_request_fee_usd IS NULL)",
    ),
    "ck_customer_commercial_price_interval": (
        "CHECK(pg_catalog.isfinite(effective_from) AND\n"
        "        (valid_until IS NULL OR (pg_catalog.isfinite(valid_until) AND "
        "valid_until>effective_from)))",
        "CHECK (isfinite(effective_from) AND (valid_until IS NULL OR isfinite(valid_until) "
        "AND valid_until > effective_from))",
    ),
    "ck_customer_commercial_price_rates": (
        "CHECK(input_rate_per_million>=0 AND output_rate_per_million>=0 AND\n"
        "        (cached_input_rate_per_million IS NULL OR cached_input_rate_per_million>=0))",
        "CHECK (input_rate_per_million >= 0::numeric AND output_rate_per_million >= 0::numeric "
        "AND (cached_input_rate_per_million IS NULL OR cached_input_rate_per_million >= 0::numeric))",
    ),
    "ck_route_decisions_customer_price_binding": (
        "CHECK ((customer_price_authority_id IS NULL AND customer_price_authority_version IS NULL "
        "AND customer_price_authority_digest IS NULL AND customer_effective_cost_usd IS NULL) OR "
        "(customer_price_authority_id IS NOT NULL AND customer_price_authority_version IS NOT NULL "
        "AND customer_price_authority_version>0 AND customer_price_authority_digest IS NOT NULL "
        "AND octet_length(customer_price_authority_digest)=32 AND "
        "customer_effective_cost_usd IS NOT NULL AND customer_effective_cost_usd>=0))",
        "CHECK (customer_price_authority_id IS NULL AND customer_price_authority_version IS NULL "
        "AND customer_price_authority_digest IS NULL AND customer_effective_cost_usd IS NULL OR "
        "customer_price_authority_id IS NOT NULL AND customer_price_authority_version IS NOT NULL "
        "AND customer_price_authority_version > 0 AND customer_price_authority_digest IS NOT NULL "
        "AND octet_length(customer_price_authority_digest) = 32 AND "
        "customer_effective_cost_usd IS NOT NULL AND customer_effective_cost_usd >= 0::numeric)",
    ),
}


def _constraint_definition_map_matches(actual, expected):
    """Match the nine frozen source/catalog pairs and retain FIX9 elsewhere."""
    if set(actual) != set(expected):
        return False
    for name, (authorized_source, authorized_catalog) in _PG17_CHECK_DEFINITION_PAIRS.items():
        if name in expected and (expected[name] != authorized_source or actual[name] != authorized_catalog):
            return False
    unaffected = set(expected) - set(_PG17_CHECK_DEFINITION_PAIRS)
    return _definition_map_matches(
        {name: actual[name] for name in unaffected},
        {name: expected[name] for name in unaffected},
    )


# Exact partial-index predicate pairs captured from pg_get_expr on PostgreSQL
# 17.11 by the FIX11-R1 disposable-cluster reproduction. These are deliberately
# bound to the parser's exact source predicate and the index's exact catalog
# rendering; no generic predicate normalization is added.
_PG17_PARTIAL_INDEX_PREDICATE_PAIRS = {
    "uq_customer_price_single_revocation": (
        "event_kind='REVOKED'",
        "((event_kind)::text = 'REVOKED'::text)",
    ),
    "uq_customer_price_single_supersession": (
        "event_kind='SUPERSEDED_FOR_NEW_SELECTION'",
        "((event_kind)::text = 'SUPERSEDED_FOR_NEW_SELECTION'::text)",
    ),
}

# FIX12-I2 binds these exact source strings by digest and the stored PG17
# expression trees by an OID-normalized digest. Rendered pg_get_expr text is
# diagnostic only: relation qualification varies with the observer's
# search_path and is not part of the acceptance contract.
_PG17_POLICY_SOURCE_SHA256 = {
    "jous_customer_price_events_select":
        "3f8791f585958deb856fd960bb76a0e213ffc95e1a7141f091473efceb55286e",
    "jous_customer_price_select":
        "e2c1f912df88c74fa1f0c82b5a12fe7ac98abb18fb052b94c3f50cb4bd74df70",
}
_PG17_TRIGGER_SOURCE_SHA256 = {
    "customer_commercial_price_event_guard": "62dfe68692dc40002c1dfef630bef876b122adfb66175e1449b01b9a2df53f98",
    "customer_commercial_price_events_immutable": "4d218522e33535be61dd979d45e9ea778c2fda7d8c628dd88c589a4216e56d19",
    "customer_commercial_price_versions_immutable": "f93d2917e2c72ad28af74f7bbdf1ce48722275eeaa41d330407d6791b7e02796",
    "route_decision_customer_price_guard": "c183c67380d7aa0747f0fcd14ebcfa4a095efab5d0a72dd8259eaa02e1753d7f",
}
_PG17_POLICY_TREE_SHA256 = {
    "jous_customer_price_events_select":
        "f32524e50cd581cc7d9d3e5675d8d9b88fca67e26fa40cd7c5a511c10e3f7993",
    "jous_customer_price_select":
        "662c0964f79c8e52482cfeb09c48079c3c8f55e07517a3a410df4ec996ae9922",
}
_PG17_POLICY_METADATA = {
    "jous_customer_price_events_select": (
        "customer_commercial_price_events", "permissive", "SELECT", ("jous_runtime",)),
    "jous_customer_price_select": (
        "customer_commercial_price_versions", "permissive", "SELECT", ("jous_runtime",)),
}
_PG17_POLICY_RELATIONS = {
    "jous_customer_price_events_select": {
        "customer_commercial_price_events": {
            "authority_id": "uuid", "authority_version": "integer",
        },
        "customer_commercial_price_versions": {
            "authority_id": "uuid", "authority_version": "integer",
            "organization_id": "uuid",
        },
    },
    "jous_customer_price_select": {
        "customer_commercial_price_versions": {
            "organization_id": "uuid", "approval_status": "character varying(16)",
        },
    },
}
_PG17_POLICY_DEPENDENCY_IDENTITIES = {
    "jous_customer_price_events_select": frozenset({
        ("public", "customer_commercial_price_events", None, None),
        ("public", "customer_commercial_price_events", "authority_id", "uuid"),
        ("public", "customer_commercial_price_events", "authority_version", "integer"),
        ("public", "customer_commercial_price_versions", "authority_id", "uuid"),
        ("public", "customer_commercial_price_versions", "authority_version", "integer"),
        ("public", "customer_commercial_price_versions", "organization_id", "uuid"),
    }),
    "jous_customer_price_select": frozenset({
        ("public", "customer_commercial_price_versions", None, None),
        ("public", "customer_commercial_price_versions", "organization_id", "uuid"),
        ("public", "customer_commercial_price_versions", "approval_status", "character varying(16)"),
    }),
}
_PG17_POLICY_TABLES = {
    "jous_customer_price_events_select": "customer_commercial_price_events",
    "jous_customer_price_select": "customer_commercial_price_versions",
}
_PG17_POLICY_TREE_OID_FIELDS = {
    "relation": ("relid",),
    "function": ("funcid", "opfuncid"),
    "operator": ("opno",),
    "type": ("vartype", "consttype", "opresulttype", "funcresulttype",
             "casetype", "resulttype"),
    "collation": ("varcollid", "constcollid", "opcollid", "inputcollid",
                  "funccollid", "casecollid", "resultcollid"),
}


def _policy_source_expressions():
    """Read raw USING source from 0018; do not normalize this source contract."""
    pattern = re.compile(
        r"CREATE POLICY\s+(\w+)\s+ON\s+public\.(\w+)\s+AS\s+(\w+)\s+"
        r"FOR\s+(\w+)\s+TO\s+(\w+)\s+USING\s*\((.*)\)\s*$", re.I | re.S)
    found = {}
    for statement in _migration_statements():
        match = pattern.match(statement)
        if match and match.group(1) in _PG17_POLICY_SOURCE_SHA256:
            name, table, mode, command_name, role, expression = match.groups()
            found[name] = (table, mode.casefold(), command_name.upper(), (role,), expression)
    return found


def _policy_tree_fingerprint(connection, tree):
    """Fingerprint a PG17 pg_node_tree after resolving catalog OIDs to identities."""
    if not isinstance(tree, str) or not tree:
        raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
    oid_fields = {field for fields in _PG17_POLICY_TREE_OID_FIELDS.values() for field in fields}
    values = {field: set(int(value) for value in re.findall(
        rf":{re.escape(field)}\s+(\d+)", tree)) for field in oid_fields}
    identities = {}
    queries = {
        "relation": ("SELECT c.oid,n.nspname,c.relname,c.relkind::text AS kind "
                     "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n "
                     "ON n.oid=c.relnamespace WHERE c.oid=ANY(CAST(:oids AS oid[]))",),
        "function": ("SELECT p.oid,n.nspname,p.proname,"
                     "pg_catalog.pg_get_function_identity_arguments(p.oid) AS args,"
                     "pg_catalog.pg_get_function_result(p.oid) AS result,p.provolatile::text AS volatility,"
                     "p.proisstrict,p.prosecdef FROM pg_catalog.pg_proc p "
                     "JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace "
                     "WHERE p.oid=ANY(CAST(:oids AS oid[]))",),
        "operator": ("SELECT o.oid,n.nspname,o.oprname,"
                     "pg_catalog.format_type(o.oprleft,NULL) AS left_type,"
                     "pg_catalog.format_type(o.oprright,NULL) AS right_type,"
                     "pg_catalog.format_type(o.oprresult,NULL) AS result_type "
                     "FROM pg_catalog.pg_operator o JOIN pg_catalog.pg_namespace n "
                     "ON n.oid=o.oprnamespace WHERE o.oid=ANY(CAST(:oids AS oid[]))",),
        "type": ("SELECT t.oid,n.nspname,t.typname,t.typtype::text AS type_kind "
                 "FROM pg_catalog.pg_type t JOIN pg_catalog.pg_namespace n "
                 "ON n.oid=t.typnamespace WHERE t.oid=ANY(CAST(:oids AS oid[]))",),
        "collation": ("SELECT c.oid,n.nspname,c.collname,c.collencoding "
                      "FROM pg_catalog.pg_collation c JOIN pg_catalog.pg_namespace n "
                      "ON n.oid=c.collnamespace WHERE c.oid=ANY(CAST(:oids AS oid[]))",),
    }
    for kind, fields in _PG17_POLICY_TREE_OID_FIELDS.items():
        oids = set().union(*(values[field] for field in fields))
        if 0 in oids:
            oids.remove(0)
        if not oids:
            identities[kind] = {}
            continue
        rows = connection.execute(text(queries[kind][0]), {"oids": sorted(oids)}).all()
        if len(rows) != len(oids):
            raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
        if kind == "relation":
            identities[kind] = {int(r[0]): f"{r[1]}.{r[2]}#relkind={r[3]}" for r in rows}
        elif kind == "function":
            identities[kind] = {int(r[0]):
                f"{r[1]}.{r[2]}({r[3]})->{r[4]}#vol={r[5]}#strict={str(bool(r[6])).lower()}"
                f"#definer={str(bool(r[7])).lower()}" for r in rows}
        elif kind == "operator":
            identities[kind] = {int(r[0]): f"{r[1]}.{r[2]}({r[3]},{r[4]})->{r[5]}" for r in rows}
        elif kind == "type":
            identities[kind] = {int(r[0]): f"{r[1]}.{r[2]}#kind={r[3]}" for r in rows}
        else:
            identities[kind] = {int(r[0]): f"{r[1]}.{r[2]}#encoding={r[3]}" for r in rows}

    normalized = tree
    for kind, fields in _PG17_POLICY_TREE_OID_FIELDS.items():
        for field in fields:
            def replace(match, _kind=kind):
                oid = int(match.group(2))
                if oid == 0:
                    identity = "INVALID"
                else:
                    identity = identities[_kind].get(oid)
                    if identity is None:
                        raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
                return f"{match.group(1)}<{_kind}:{identity}>"
            normalized = re.sub(rf"(:{re.escape(field)}\s+)(\d+)", replace, normalized)
    normalized = _normalize_policy_constant_values(normalized)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _normalize_policy_constant_values(tree):
    """Replace PG Datum byte dumps with typed semantic values, fail closed otherwise."""
    pattern = re.compile(
        r"\{CONST :consttype <type:(?P<type>[^>]+)> :consttypmod (?P<typmod>-?\d+) "
        r":constcollid <collation:[^>]+> :constlen (?P<len>-?\d+) "
        r":constbyval (?P<byval>true|false) :constisnull (?P<null>true|false) "
        r":location (?P<location>-?\d+) :constvalue (?P<value><>|(?P<size>\d+) "
        r"\[ (?P<bytes>[\d ]+) \])\}")
    matches = list(pattern.finditer(tree))
    if tree.count("{CONST ") != len(matches):
        raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")

    int_nodes = []
    for match in matches:
        if (match.group("type").startswith("pg_catalog.int4#") and
                match.group("null") == "false" and match.group("byval") == "true"):
            values = [int(value) for value in match.group("bytes").split()]
            if len(values) < 4:
                raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
            int_nodes.append(bytes(values[:4]))
    byte_orders = [order for order in ("little", "big") if int_nodes and all(
        int.from_bytes(raw, order, signed=True) in {1, 36} for raw in int_nodes)]
    if int_nodes and len(byte_orders) != 1:
        raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
    int_byte_order = byte_orders[0] if byte_orders else None

    def replace(match):
        type_name = match.group("type")
        if match.group("null") == "true":
            if match.group("value") != "<>" or match.group("byval") != "false":
                raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
            semantic_value = "NULL"
        else:
            if match.group("value") == "<>":
                raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
            values = [int(value) for value in match.group("bytes").split()]
            if type_name.startswith("pg_catalog.bool#") and match.group("byval") == "true":
                if not values or values[0] not in {0, 1} or any(values[1:]):
                    raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
                semantic_value = "TRUE" if values[0] else "FALSE"
            elif type_name.startswith("pg_catalog.int4#") and match.group("byval") == "true":
                semantic_value = str(int.from_bytes(bytes(values[:4]), int_byte_order, signed=True))
            elif (type_name.startswith(("pg_catalog.text#", "pg_catalog.varchar#")) and
                  match.group("byval") == "false" and match.group("len") == "-1"):
                raw = bytes(values)
                if len(raw) < 4:
                    raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
                orders = [order for order in ("little", "big") if
                          int.from_bytes(raw[:4], order) >> 2 == int(match.group("size")) and
                          len(raw) == int(match.group("size"))]
                if len(orders) != 1:
                    raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
                payload = raw[4:]
                try:
                    payload.decode("utf-8")
                except UnicodeDecodeError:
                    raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED") from None
                semantic_value = "UTF8_HEX:" + payload.hex()
            elif (type_name.startswith("pg_catalog.uuid#") and match.group("byval") == "false" and
                  match.group("len") == "16" and len(values) == 16):
                semantic_value = "UUID_HEX:" + bytes(values).hex()
            else:
                raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
        return (f"{{CONST :consttype <type:{type_name}> :consttypmod {match.group('typmod')} "
                f":constcollid {match.group(0).split(':constcollid ',1)[1].split(' :constlen',1)[0]} "
                f":constlen {match.group('len')} :constbyval {match.group('byval')} "
                f":constisnull {match.group('null')} :location {match.group('location')} "
                f":semanticvalue {semantic_value}}}")

    return pattern.sub(replace, tree)


def _policy_structural_catalog(connection):
    """Read strict policy identity, dependency sets and OID-normalized PG17 trees."""
    version_num = int(connection.execute(text(
        "SELECT pg_catalog.current_setting('server_version_num')::integer")).scalar_one())
    if not 170000 <= version_num < 180000:
        raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
    names = list(_PG17_POLICY_TREE_SHA256)
    policies = connection.execute(text("""SELECT p.oid,p.polname,p.polrelid,p.polcmd::text,
        p.polpermissive,ARRAY(SELECT r.rolname FROM pg_catalog.unnest(p.polroles) x(oid)
          JOIN pg_catalog.pg_roles r ON r.oid=x.oid ORDER BY r.rolname),
        p.polqual::text,p.polwithcheck::text,n.nspname,c.relname,c.relkind::text
        FROM pg_catalog.pg_policy p JOIN pg_catalog.pg_class c ON c.oid=p.polrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE p.polname=ANY(CAST(:names AS text[])) ORDER BY p.polname"""), {"names": names}).all()
    if len(policies) != len(names) or {r[1] for r in policies} != set(names):
        raise DevelopmentMigrationHold("0018_POLICY_IDENTITY_REJECTED")

    resolved = {}
    for table in {table for rels in _PG17_POLICY_RELATIONS.values() for table in rels}:
        rows = connection.execute(text("""SELECT c.oid,c.relkind::text FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relname=:table"""), {"table": table}).all()
        if len(rows) != 1 or rows[0][1] != "r":
            raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
        resolved[table] = int(rows[0][0])

    dependency_rows = connection.execute(text("""SELECT p.polname,d.refobjid,d.refobjsubid,
        n.nspname,c.relname,c.relkind::text,a.attname,
        CASE WHEN a.attnum IS NULL THEN NULL ELSE pg_catalog.format_type(a.atttypid,a.atttypmod) END
        FROM pg_catalog.pg_policy p JOIN pg_catalog.pg_depend d
          ON d.classid='pg_catalog.pg_policy'::pg_catalog.regclass AND d.objid=p.oid
         AND d.refclassid='pg_catalog.pg_class'::pg_catalog.regclass
        JOIN pg_catalog.pg_class c ON c.oid=d.refobjid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_catalog.pg_attribute a ON a.attrelid=d.refobjid
          AND a.attnum=d.refobjsubid AND NOT a.attisdropped
        WHERE p.polname=ANY(CAST(:names AS text[]))
        ORDER BY p.polname,d.refobjid,d.refobjsubid"""), {"names": names}).all()
    dependencies = {name: set() for name in names}
    for row in dependency_rows:
        dependencies[row[0]].add((int(row[1]), int(row[2]), row[3], row[4], row[5], row[6], row[7]))

    result = {}
    for row in policies:
        oid, name, polrelid, command_name, permissive, roles, tree, with_check, schema, table, relkind = row
        expected_table = _PG17_POLICY_TABLES[name]
        expected_rel_oid = resolved.get(expected_table)
        if expected_rel_oid is None or int(polrelid) != expected_rel_oid:
            raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
        expected_deps = {(expected_rel_oid, 0, "public", expected_table, "r", None, None)}
        for relname, columns in _PG17_POLICY_RELATIONS[name].items():
            rel_oid = resolved[relname]
            for column, expected_type in columns.items():
                col_rows = connection.execute(text("""SELECT a.attnum,
                    pg_catalog.format_type(a.atttypid,a.atttypmod) FROM pg_catalog.pg_attribute a
                    WHERE a.attrelid=:oid AND a.attname=:column AND a.attnum>0 AND NOT a.attisdropped"""),
                    {"oid": rel_oid, "column": column}).all()
                if len(col_rows) != 1 or col_rows[0][1] != expected_type:
                    raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
                expected_deps.add((rel_oid, int(col_rows[0][0]), "public", relname, "r", column, expected_type))
        if dependencies[name] != expected_deps:
            raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
        fingerprint = _policy_tree_fingerprint(connection, tree)
        result[name] = {
            "policy_oid": int(oid), "relation_oid": int(polrelid), "schema": schema,
            "table": table, "relkind": relkind, "command": command_name,
            "permissive": bool(permissive), "roles": tuple(roles),
            "with_check": with_check, "tree_sha256": fingerprint,
            "dependencies": frozenset((d[2], d[3], d[5], d[6]) for d in dependencies[name]),
            "dependency_contract_valid": True,
            "server_version_num": version_num,
        }
    return result


def _index_predicate_matches(name, actual_catalog_predicate, expected_source_predicate):
    """Keep the two observed PG17 partial-index renderings finite and bound."""
    authorized = _PG17_PARTIAL_INDEX_PREDICATE_PAIRS.get(name)
    if authorized is not None:
        expected_source, authorized_catalog = authorized
        return (expected_source_predicate == expected_source and
                actual_catalog_predicate == authorized_catalog)
    return _normalize_catalog_sql(actual_catalog_predicate) == expected_source_predicate


def _economic_acl_matches(select_columns, relation_privileges=(), other_column_privileges=()):
    return (set(select_columns) == _ECONOMIC_PROCESSOR_SELECT and
            not relation_privileges and not other_column_privileges)


def _role_state_matches(actual, expected):
    return actual == expected and _role_snapshot_security_valid(actual)


def _role_snapshot_security_valid(snapshot):
    """Validate Jous membership direction; unrelated platform grants are not Jous policy."""
    if not isinstance(snapshot, dict):
        return False
    roles = snapshot.get("roles", ())
    memberships = snapshot.get("memberships", ())
    if len(roles) != 6:
        return False
    by_name = {row[0]: tuple(row[1:]) for row in roles if len(row) == 8}
    if set(by_name) != _OBSERVED_ROLE_NAMES:
        return False
    if any(by_name.get(name) != attrs for name, attrs in _PROTECTED_ROLE_ATTRIBUTES.items()):
        return False

    # Snapshot row: granted_oid, member_oid, grantor_oid, granted_role,
    # member_role, grantor, grantor_is_superuser, admin, inherit, set.
    # The orientation is explicit: member_role -> granted_role.
    protected_memberships = {name: [] for name in _PROTECTED_ROLE_ATTRIBUTES}
    for row in memberships:
        if len(row) != 10:
            return False
        (_granted_oid, _member_oid, grantor_oid, granted_role, member_role,
         grantor, grantor_superuser, admin, inherit, set_option) = row
        if member_role in protected_memberships:
            # No protected Jous role may inherit or SET ROLE to another role.
            return False
        if granted_role not in protected_memberships:
            if granted_role in {"anon", "authenticated", "service_role"} or \
                    member_role in {"anon", "authenticated", "service_role"}:
                expected_options = _OPTIONAL_PLATFORM_MEMBERSHIP_OPTIONS.get(
                    (member_role, granted_role))
                if (expected_options is None or
                        tuple((admin, inherit, set_option)) != expected_options or
                        grantor != "supabase_admin" or grantor_superuser is not True):
                    return False
            continue
        protected_memberships[granted_role].append(row)
        if granted_role == "jous_economic_processor":
            # 0009/0010/0017 permit only postgres as member, with the three
            # source-constrained options. ADMIN is not constrained by those
            # migrations; it remains part of the captured continuity snapshot.
            # The source does not require this membership to exist.
            if (member_role != "postgres" or inherit is not False or
                    set_option is not False):
                return False
        elif granted_role in ("jous_runtime", "jous_security_reader"):
            # Step7's published baseline requires postgres as the sole member;
            # grantor OID 10 is the bootstrap superuser contract in that source.
            if (member_role != "postgres" or grantor_oid != _BOOTSTRAP_GRANTOR_OID or
                    grantor == "postgres" or grantor_superuser is not True or
                    admin is not True or inherit is not False or set_option is not False):
                return False
    if any(len(rows) > 1 for rows in protected_memberships.values()):
        return False
    if any(len(protected_memberships[name]) != 1
           for name in ("jous_runtime", "jous_security_reader")):
        return False
    return True


def _runtime_price_grants_match(column_grants, relation_grants):
    expected = {(table, column, "SELECT") for table, columns in (
        ("customer_commercial_price_versions", _VERSION_SELECT),
        ("customer_commercial_price_events", _EVENT_SELECT)) for column in columns}
    return set(column_grants) == expected and not relation_grants


def _security_reader_price_access_denied(relation_access, column_access):
    return not relation_access and not column_access


def _migration_statements():
    """Read the committed migration's literal SQL without importing/executing it."""
    migration = Path(__file__).resolve().parents[1] / "migrations" / "versions" / \
        "0018_customer_commercial_price_authority.py"
    module = ast.parse(migration.read_text(encoding="utf-8"), filename=str(migration))
    for node in module.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "UPGRADE_SQL"
                for target in node.targets):
            return ast.literal_eval(node.value)
    raise DevelopmentMigrationHold("PUBLISHED_MIGRATION_CONTRACT_UNAVAILABLE")


def _table_items(statement):
    """Split a CREATE TABLE body at top-level commas, respecting nested SQL."""
    start = statement.find("(")
    depth, quoted, items, item_start = 0, False, [], start + 1
    for index in range(start + 1, len(statement)):
        char = statement[index]
        if char == "'":
            if quoted and index + 1 < len(statement) and statement[index + 1] == "'":
                continue
            quoted = not quoted
        elif not quoted and char == "(":
            depth += 1
        elif not quoted and char == ")":
            if depth == 0:
                items.append(statement[item_start:index].strip())
                break
            depth -= 1
        elif not quoted and char == "," and depth == 0:
            items.append(statement[item_start:index].strip())
            item_start = index + 1
    return items


def _published_contract():
    """Build exact object definitions from the immutable 0018 UPGRADE_SQL."""
    statements = _migration_statements()
    columns, constraints, constraint_tables, indexes, constraint_indexes, policies, functions, triggers = {}, {}, {}, {}, {}, {}, {}, {}
    trigger_structures = {}
    for statement in statements:
        create_table = re.match(r"CREATE TABLE public\.(\w+)\s*\(", statement, re.I)
        if create_table:
            table = create_table.group(1)
            columns[table] = {}
            for item in _table_items(statement):
                named = re.match(r"CONSTRAINT\s+(\w+)\s+(.+)", item, re.I | re.S)
                if named:
                    constraints[named.group(1)] = named.group(2)
                    constraint_tables[named.group(1)] = table
                    unique_or_pk = re.match(r"(?:PRIMARY KEY|UNIQUE)\s*\(([^)]*)\)", named.group(2), re.I)
                    if unique_or_pk:
                        constraint_indexes[named.group(1)] = (
                            table, tuple(col.strip() for col in unique_or_pk.group(1).split(",")), True, None)
                    continue
                col = re.match(r"(\w+)\s+((?:varchar|numeric)\s*\([^)]*\)|[\w]+(?:\s+with\s+time\s+zone)?)(?:\s+(NOT NULL|NULL|PRIMARY KEY))?(?:\s+DEFAULT\s+(.+))?$", item, re.I)
                if col:
                    name, sql_type, nullability, default = col.groups()
                    sql_type = re.sub(r"^varchar", "character varying", sql_type, flags=re.I)
                    sql_type = re.sub(r"^timestamptz$", "timestamp with time zone", sql_type, flags=re.I)
                    columns[table][name] = (" ".join(sql_type.split()).casefold(),
                        (nullability or "").casefold() in {"not null", "primary key"}, default)
                    if (nullability or "").casefold() == "primary key":
                        constraints[f"{table}_pkey"] = f"PRIMARY KEY ({name})"
                        constraint_tables[f"{table}_pkey"] = table
                        constraint_indexes[f"{table}_pkey"] = (table, (name,), True, None)
        added_column = re.match(r"ALTER TABLE public\.route_decisions ADD COLUMN (\w+) ([\w]+(?:\([^)]*\))?) (NULL|NOT NULL)(?: DEFAULT (.+))?$", statement, re.I)
        if added_column:
            name, sql_type, nullability, default = added_column.groups()
            columns.setdefault("route_decisions", {})[name] = (
                " ".join(sql_type.split()).casefold(), nullability.casefold() == "not null", default)
        for match in re.finditer(r"ALTER TABLE public\.route_decisions ADD CONSTRAINT\s+(\w+)\s+(.+?)(?=\s*$)", statement, re.I | re.S):
            constraints[match.group(1)] = match.group(2).strip()
            constraint_tables[match.group(1)] = "route_decisions"
        index = re.match(r"CREATE\s+(UNIQUE\s+)?INDEX\s+(\w+)\s+ON\s+public\.(\w+)\s*\(([^)]*)\)(?:\s+WHERE\s+(.+))?$", statement, re.I | re.S)
        if index:
            unique, name, table, cols, predicate = index.groups()
            indexes[name] = (table, tuple(c.strip() for c in cols.split(",")),
                             bool(unique), _normalize_catalog_sql(predicate))
        policy = re.match(r"CREATE POLICY\s+(\w+)\s+ON\s+public\.(\w+)\s+AS\s+(\w+)\s+FOR\s+(\w+)\s+TO\s+(\w+)\s+USING\s*\((.*)\)\s*$", statement, re.I | re.S)
        if policy:
            name, table, permissive, command_name, role, qual = policy.groups()
            policies[name] = (table, permissive.casefold(), command_name.upper(),
                              (role,), _normalize_catalog_sql(qual), None)
        function = re.match(r"CREATE FUNCTION public\.(\w+)\s*\(\s*\)\s+RETURNS\s+(\w+).*?AS\s+\$function\$(.*?)\$function\$\s*$", statement, re.I | re.S)
        if function:
            name, returns, body = function.groups()
            functions[name] = (returns.casefold(), " ".join(body.split()))
        trigger = re.match(r"CREATE TRIGGER\s+(\w+)\s+(.+)$", statement, re.I | re.S)
        if trigger:
            trigger_digest = _PG17_TRIGGER_SOURCE_SHA256.get(trigger.group(1))
            if (trigger_digest is None or
                    hashlib.sha256(statement.encode("utf-8")).hexdigest() != trigger_digest):
                raise DevelopmentMigrationHold("PUBLISHED_MIGRATION_CONTRACT_INCOMPLETE")
            triggers[trigger.group(1)] = _normalize_catalog_sql(trigger.group(2))
            structural = re.fullmatch(
                r"CREATE TRIGGER\s+(\w+)\s+(BEFORE|AFTER|INSTEAD OF)\s+(.+?)\s+"
                r"ON\s+public\.(\w+)\s+FOR EACH\s+(ROW|STATEMENT)\s+"
                r"EXECUTE FUNCTION\s+public\.(\w+)\s*\(([^)]*)\)", statement, re.I | re.S)
            if not structural:
                raise DevelopmentMigrationHold("PUBLISHED_MIGRATION_CONTRACT_INCOMPLETE")
            name, timing, event_spec, table, orientation, function, arguments = structural.groups()
            event_bits = {"INSERT": 4, "DELETE": 8, "UPDATE": 16, "TRUNCATE": 32}
            bits = {"BEFORE": 2, "AFTER": 0, "INSTEAD OF": 64}[timing.upper()]
            if orientation.upper() == "ROW":
                bits |= 1
            update_columns = ()
            for event in re.split(r"\s+OR\s+", event_spec, flags=re.I):
                update = re.fullmatch(r"UPDATE\s+OF\s+([\w,\s]+)", event.strip(), re.I)
                if update:
                    bits |= event_bits["UPDATE"]
                    update_columns = tuple(col.strip() for col in update.group(1).split(","))
                    continue
                normalized_event = event.strip().upper()
                if normalized_event not in event_bits:
                    raise DevelopmentMigrationHold("PUBLISHED_MIGRATION_CONTRACT_INCOMPLETE")
                bits |= event_bits[normalized_event]
            if arguments.strip():
                raise DevelopmentMigrationHold("PUBLISHED_MIGRATION_CONTRACT_INCOMPLETE")
            trigger_structures[name] = {
                "schema": "public", "table": table, "function_schema": "public",
                "function": function, "function_arguments": "", "function_result": "trigger",
                "tgtype": bits, "update_columns": update_columns,
            }
    authorized_triggers = {
        "customer_commercial_price_event_guard", "customer_commercial_price_events_immutable",
        "customer_commercial_price_versions_immutable", "route_decision_customer_price_guard",
    }
    if (not all((columns, constraints, constraint_tables, indexes, constraint_indexes, policies, functions, triggers)) or
            set(triggers) != authorized_triggers or set(trigger_structures) != authorized_triggers):
        raise DevelopmentMigrationHold("PUBLISHED_MIGRATION_CONTRACT_INCOMPLETE")
    all_indexes = {**constraint_indexes, **indexes}
    return {"columns": columns, "constraints": constraints, "constraint_tables": constraint_tables,
            "indexes": all_indexes, "custom_indexes": indexes,
            "policies": policies, "functions": functions, "triggers": triggers,
            "trigger_structures": trigger_structures}


def _catalog_contract(connection):
    """Read canonical PostgreSQL definitions for every critical 0018 object."""
    contract = _published_contract()
    relevant_tables = list(contract["columns"])
    columns = connection.execute(text("""SELECT c.relname, a.attname,
        pg_catalog.format_type(a.atttypid,a.atttypmod), a.attnotnull,
        pg_catalog.pg_get_expr(ad.adbin,ad.adrelid)
        FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid=a.attrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_catalog.pg_attrdef ad ON ad.adrelid=c.oid AND ad.adnum=a.attnum
        WHERE n.nspname='public' AND c.relname=ANY(CAST(:tables AS text[]))
          AND a.attnum>0 AND NOT a.attisdropped
          AND (c.relname<>'route_decisions' OR a.attname=ANY(CAST(:route_columns AS text[])))
        ORDER BY c.relname,a.attnum"""),
        {"tables": relevant_tables, "route_columns": list(contract["columns"]["route_decisions"])}).all()
    constraints = connection.execute(text("""SELECT n.nspname, pc.conname, c.relname,
        pc.contype::text, pg_catalog.pg_get_constraintdef(pc.oid,true), pc.convalidated
        FROM pg_catalog.pg_constraint pc JOIN pg_catalog.pg_class c ON c.oid=pc.conrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND pc.conname=ANY(CAST(:names AS text[])) ORDER BY pc.conname"""),
        {"names": list(contract["constraints"])}).all()
    indexes = connection.execute(text("""SELECT ic.relname, tc.relname, i.indisunique,
        ARRAY(SELECT a.attname FROM unnest(i.indkey) WITH ORDINALITY k(attnum,ord)
          JOIN pg_catalog.pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=k.attnum
          WHERE k.ord<=i.indnkeyatts ORDER BY k.ord),
        pg_catalog.pg_get_expr(i.indpred,i.indrelid), i.indisvalid, i.indisready
        FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class ic ON ic.oid=i.indexrelid
        JOIN pg_catalog.pg_class tc ON tc.oid=i.indrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=tc.relnamespace
        WHERE n.nspname='public' AND ic.relname=ANY(CAST(:names AS text[])) ORDER BY ic.relname"""),
        {"names": list(contract["indexes"])}).all()
    policies = connection.execute(text("""SELECT policyname,tablename,permissive,cmd,roles,
        qual,with_check FROM pg_catalog.pg_policies WHERE schemaname='public'
          AND policyname=ANY(CAST(:names AS text[])) ORDER BY policyname"""),
        {"names": list(contract["policies"])}).all()
    functions = connection.execute(text("""SELECT p.proname, pg_catalog.pg_get_function_identity_arguments(p.oid),
        pg_catalog.pg_get_function_result(p.oid), l.lanname, p.prosecdef,
        pg_catalog.pg_get_userbyid(p.proowner), p.proconfig, p.prosrc,
        NOT EXISTS (SELECT 1 FROM pg_catalog.aclexplode(COALESCE(p.proacl,
          pg_catalog.acldefault('f',p.proowner))) x WHERE x.grantee<>p.proowner)
        FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
        JOIN pg_catalog.pg_language l ON l.oid=p.prolang
        WHERE n.nspname='public' AND p.proname=ANY(CAST(:names AS text[])) ORDER BY p.proname"""),
        {"names": list(contract["functions"])}).all()
    rls = connection.execute(text("""SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind='r' AND c.relname=ANY(CAST(:tables AS text[]))
        ORDER BY c.relname"""), {"tables": ["customer_commercial_price_versions",
                                                 "customer_commercial_price_events"]}).all()
    triggers = connection.execute(text("""SELECT t.tgname, tn.nspname, c.relname, c.relkind::text,
        t.tgisinternal, pn.nspname, p.proname,
        pg_catalog.pg_get_function_identity_arguments(p.oid),
        pg_catalog.pg_get_function_result(p.oid), t.tgtype,
        t.tgenabled::text, pg_catalog.octet_length(t.tgargs), t.tgqual IS NULL,
        t.tgconstraint=0, t.tgdeferrable, t.tginitdeferred,
        ARRAY(SELECT a.attname FROM pg_catalog.unnest(t.tgattr::smallint[]) WITH ORDINALITY x(attnum,ord)
          JOIN pg_catalog.pg_attribute a ON a.attrelid=t.tgrelid AND a.attnum=x.attnum
          WHERE a.attnum>0 AND NOT a.attisdropped ORDER BY x.ord),
        pg_catalog.pg_get_triggerdef(t.oid,true)
        FROM pg_catalog.pg_trigger t JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_catalog.pg_namespace tn ON tn.oid=c.relnamespace
        JOIN pg_catalog.pg_proc p ON p.oid=t.tgfoid
        JOIN pg_catalog.pg_namespace pn ON pn.oid=p.pronamespace
        WHERE t.tgname=ANY(CAST(:names AS text[])) ORDER BY tn.nspname,c.relname,t.tgname"""),
        {"names": list(contract["triggers"])}).all()
    return {"source": contract, "columns": [tuple(row) for row in columns],
            "constraints": [tuple(row) for row in constraints],
            "indexes": [tuple(row) for row in indexes], "policies": [tuple(row) for row in policies],
            "policy_structures": _policy_structural_catalog(connection),
            "functions": [tuple(row) for row in functions], "triggers": [tuple(row) for row in triggers],
            "rls": [tuple(row) for row in rls]}


def _verify_exact_catalog_contract(connection):
    """Compare live catalog structures, not object names, with published 0018 SQL."""
    actual = _catalog_contract(connection)
    source = actual["source"]
    if actual["rls"] != [("customer_commercial_price_events", True, True),
                          ("customer_commercial_price_versions", True, True)]:
        raise DevelopmentMigrationHold("0018_RLS_FORCE_CONTRACT_REJECTED")
    expected_columns = {
        (table, name): (sql_type, not_null, _normalize_catalog_sql(default))
        for table, table_columns in source["columns"].items()
        for name, (sql_type, not_null, default) in table_columns.items()
    }
    actual_columns = {(row[0], row[1]): (" ".join(row[2].split()).casefold(), bool(row[3]),
                                             _normalize_catalog_sql(row[4]))
                      for row in actual["columns"]}
    # PostgreSQL's format_type uses character varying and timestamp with time zone.
    if expected_columns != actual_columns:
        raise DevelopmentMigrationHold("0018_COLUMN_DEFINITION_REJECTED")
    if (set(row[1] for row in actual["constraints"]) != set(source["constraints"]) or
            any(row[0] != "public" for row in actual["constraints"])):
        raise DevelopmentMigrationHold("0018_CONSTRAINT_IDENTITY_REJECTED")
    expected_constraint_types = (("PRIMARY KEY", "p"), ("UNIQUE", "u"),
                                 ("FOREIGN KEY", "f"), ("CHECK", "c"))
    if any(row[2] != source["constraint_tables"][row[1]] or not row[5] or
           row[3] != next((code for prefix, code in expected_constraint_types
                           if source["constraints"][row[1]].strip().upper().startswith(prefix)), None)
           for row in actual["constraints"]):
        raise DevelopmentMigrationHold("0018_CONSTRAINT_IDENTITY_REJECTED")
    if not _constraint_definition_map_matches(
            {row[1]: row[4] for row in actual["constraints"]}, source["constraints"]):
        raise DevelopmentMigrationHold("0018_CONSTRAINT_DEFINITION_REJECTED")
    if set(row[0] for row in actual["indexes"]) != set(source["indexes"]):
        raise DevelopmentMigrationHold("0018_INDEX_IDENTITY_REJECTED")
    for row in actual["indexes"]:
        expected = source["indexes"][row[0]]
        if ((row[1], tuple(row[3]), bool(row[2]), bool(row[5]), bool(row[6])) !=
                (expected[0], expected[1], expected[2], True, True) or
                not _index_predicate_matches(row[0], row[4], expected[3])):
            raise DevelopmentMigrationHold("0018_INDEX_DEFINITION_REJECTED")
    if set(row[0] for row in actual["policies"]) != set(source["policies"]):
        raise DevelopmentMigrationHold("0018_POLICY_IDENTITY_REJECTED")
    raw_policy_sources = _policy_source_expressions()
    for name, source_digest in _PG17_POLICY_SOURCE_SHA256.items():
        expected = source["policies"].get(name)
        raw_source = raw_policy_sources.get(name)
        if (expected is None or raw_source is None or expected[:4] != _PG17_POLICY_METADATA[name] or
                expected[4] != _normalize_catalog_sql(raw_source[4]) or expected[5] is not None or
                raw_source[:4] != _PG17_POLICY_METADATA[name] or
                hashlib.sha256(raw_source[4].encode("utf-8")).hexdigest() != source_digest):
            raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
    structural_policies = actual.get("policy_structures")
    if not isinstance(structural_policies, dict) or set(structural_policies) != set(_PG17_POLICY_METADATA):
        raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
    for row in actual["policies"]:
        expected = source["policies"][row[0]]
        found_metadata = (row[1], row[2].casefold(), row[3].upper(), tuple(row[4]))
        structural = structural_policies.get(row[0])
        if (found_metadata != expected[:4] or row[6] is not None or structural is None or
                structural["schema"] != "public" or structural["table"] != expected[0] or
                structural["relkind"] != "r" or structural["command"] != "r" or
                not structural["permissive"] or structural["roles"] != ("jous_runtime",) or
                structural["with_check"] is not None or structural["server_version_num"] // 10000 != 17 or
                structural.get("dependency_contract_valid") is not True or
                structural["dependencies"] != _PG17_POLICY_DEPENDENCY_IDENTITIES[row[0]] or
                structural["tree_sha256"] != _PG17_POLICY_TREE_SHA256[row[0]]):
            raise DevelopmentMigrationHold("0018_POLICY_DEFINITION_REJECTED")
    if set(row[0] for row in actual["functions"]) != set(source["functions"]):
        raise DevelopmentMigrationHold("0018_FUNCTION_IDENTITY_REJECTED")
    for row in actual["functions"]:
        expected_return, expected_body = source["functions"][row[0]]
        if (row[1] != "" or row[2].casefold() != expected_return or row[3] != "plpgsql" or
                row[4] or row[5] != "postgres" or row[6] != ["search_path=pg_catalog"] or
                " ".join(row[7].split()) != expected_body or not row[8]):
            raise DevelopmentMigrationHold("0018_FUNCTION_DEFINITION_REJECTED")
    if (len(actual["triggers"]) != len(source["triggers"]) or
            set(row[0] for row in actual["triggers"]) != set(source["triggers"])):
        raise DevelopmentMigrationHold("0018_TRIGGER_IDENTITY_REJECTED")
    for row in actual["triggers"]:
        expected = source["trigger_structures"].get(row[0])
        if (expected is None or row[1] != "public" or row[2] != expected["table"] or
                row[3] != "r" or row[4] is not False or row[5] != expected["function_schema"] or
                row[6] != expected["function"] or row[7] != expected["function_arguments"] or
                row[8].casefold() != expected["function_result"]):
            raise DevelopmentMigrationHold("0018_TRIGGER_IDENTITY_REJECTED")
        actual_update_columns = tuple(row[16] or ())
        if (row[9] != expected["tgtype"] or row[10] != "O" or row[11] != 0 or
                row[12] is not True or row[13] is not True or row[14] is not False or
                row[15] is not False or
                set(actual_update_columns) != set(expected["update_columns"]) or
                len(set(actual_update_columns)) != len(actual_update_columns) or
                len(actual_update_columns) != len(expected["update_columns"])):
            raise DevelopmentMigrationHold("0018_TRIGGER_DEFINITION_REJECTED")


class DevelopmentMigrationHold(RuntimeError):
    """Safe hold; deliberately contains no database URL or row contents."""


def _scalar(connection, sql, params=None):
    return connection.execute(text(sql), params or {}).scalar_one()


def read_revision(connection):
    present = _scalar(connection,
        "SELECT pg_catalog.to_regclass('public.alembic_version') IS NOT NULL")
    if not present:
        return None
    revisions = list(connection.execute(text(_VERSION_SQL)).scalars())
    if len(revisions) != 1:
        raise DevelopmentMigrationHold("ALEMBIC_VERSION_STATE_REJECTED")
    return revisions[0]


def _data_snapshot(connection, expected_columns=None):
    """Return row counts and server-side hashes, never row values, for existing public tables."""
    tables = connection.execute(text("""
        SELECT c.relname FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind='r'
          AND c.relname NOT IN ('alembic_version') ORDER BY c.relname
    """)).scalars().all()
    result = {}
    preparer = connection.dialect.identifier_preparer
    for table in tables:
        name = preparer.quote(table)
        columns = connection.execute(text("""SELECT column_name FROM information_schema.columns
            WHERE table_schema='public' AND table_name=:table ORDER BY ordinal_position"""),
            {"table": table}).scalars().all()
        projected = list((expected_columns or {}).get(table, columns))
        if not set(projected).issubset(columns):
            raise DevelopmentMigrationHold("PREEXISTING_COLUMN_REMOVED")
        # Hash only the pre-migration columns. Additive nullable migration columns
        # therefore do not look like data mutation in the preservation check.
        pairs = []
        for column in projected:
            literal = "'" + column.replace("'", "''") + "'"
            pairs.extend((literal, f"to_jsonb(t.{preparer.quote(column)})"))
        row_json = "pg_catalog.jsonb_build_object(" + ",".join(pairs) + ")"
        row = connection.execute(text(
            f"SELECT count(*), pg_catalog.md5(COALESCE(pg_catalog.string_agg("
            f"pg_catalog.md5(({row_json})::text), '' ORDER BY pg_catalog.md5(({row_json})::text)), '')) "
            f"FROM public.{name} AS t"
        )).one()
        result[table] = {"columns": columns, "count": row[0], "digest": row[1]}
    return result


def _role_snapshot(connection):
    roles = connection.execute(text("""SELECT rolname,rolcanlogin,rolsuper,rolbypassrls,
        rolcreatedb,rolcreaterole,rolreplication,rolinherit FROM pg_catalog.pg_roles
        WHERE rolname=ANY(ARRAY['jous_runtime','jous_security_reader','jous_economic_processor',
          'anon','authenticated','service_role']) ORDER BY rolname""")).all()
    memberships = connection.execute(text("""SELECT granted.oid::bigint, member.oid::bigint,
        grantor.oid::bigint, granted.rolname, member.rolname, grantor.rolname,
        grantor.rolsuper, m.admin_option, m.inherit_option, m.set_option
        FROM pg_catalog.pg_auth_members m JOIN pg_catalog.pg_roles granted ON granted.oid=m.roleid
        JOIN pg_catalog.pg_roles member ON member.oid=m.member
        JOIN pg_catalog.pg_roles grantor ON grantor.oid=m.grantor
        WHERE granted.rolname=ANY(ARRAY['jous_runtime','jous_security_reader','jous_economic_processor',
          'anon','authenticated','service_role']) OR member.rolname=ANY(ARRAY['jous_runtime',
          'jous_security_reader','jous_economic_processor','anon','authenticated','service_role'])
        ORDER BY 4,5,6,1,2,3""")).all()
    return {"roles": [tuple(row) for row in roles],
            "memberships": [tuple(row) for row in memberships]}


def _security_snapshot(connection, tables=None):
    table_filter = "" if tables is None else " AND table_name=ANY(CAST(:tables AS text[]))"
    params = {} if tables is None else {"tables": list(tables)}
    relations = connection.execute(text(
        "SELECT grantee,table_schema,table_name,privilege_type,is_grantable "
        "FROM information_schema.role_table_grants WHERE table_schema='public' "
        "AND grantee=ANY(ARRAY['jous_runtime','jous_security_reader','jous_economic_processor'])" +
        table_filter + " ORDER BY 1,2,3,4,5"), params).all()
    columns = connection.execute(text(
        "SELECT grantee,table_schema,table_name,column_name,privilege_type,is_grantable "
        "FROM information_schema.column_privileges WHERE table_schema='public' "
        "AND grantee=ANY(ARRAY['jous_runtime','jous_security_reader','jous_economic_processor'])" +
        table_filter + " ORDER BY 1,2,3,4,5,6"), params).all()
    return {"relations": [tuple(row) for row in relations],
            "columns": [tuple(row) for row in columns]}


def _preexisting_grants_match(baseline, actual):
    """Compare the captured predecessor ACL with the exact published additions."""
    additions = {
        ("jous_economic_processor", "public", "tasks", column, "SELECT", "NO")
        for column in ("id", "organization_id", "project_id", "actor_user_id",
                       "dispatch_claim_id", "dispatch_deadline_at")
    }
    additions.update((role, "public", "route_pricing_versions", "cached_input_price_per_1m", "SELECT", "NO")
                     for role in ("jous_runtime", "jous_economic_processor"))
    additions.add(("jous_economic_processor", "public", "usage_events", "cached_input_tokens", "SELECT", "NO"))
    additions.update(("jous_runtime", "public", "route_decisions", column, privilege, "NO")
                     for column in _CEPC_COLUMNS for privilege in ("SELECT", "INSERT"))
    before = set(baseline["columns"])
    return (len(before) == len(baseline["columns"]) and not before.intersection(additions) and
            len(set(actual["columns"])) == len(actual["columns"]) and
            set(actual["columns"]) == before | additions and
            actual["relations"] == baseline["relations"])


def _rls_continuity_matches(baseline, actual):
    """Require exact captured RLS state plus the seven published new tables."""
    before = {row[0]: tuple(row[1:]) for row in baseline}
    after = {row[0]: tuple(row[1:]) for row in actual}
    return (len(before) == len(baseline) and len(after) == len(actual) and
            not set(before).intersection(_CHAIN_NEW_TABLES) and
            after == {**before, **{name: (True, True) for name in _CHAIN_NEW_TABLES}})


def _static_migration_sql(node, constants):
    """Resolve only inert string literals and known formatting in published migrations."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in constants:
        return constants[node.id]
    if isinstance(node, ast.JoinedStr):
        return "".join(_static_migration_sql(x.value, constants)
                       if isinstance(x, ast.FormattedValue)
                       else _static_migration_sql(x, constants) for x in node.values)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and
            node.func.attr == "replace" and len(node.args) == 2 and not node.keywords):
        return _static_migration_sql(node.func.value, constants).replace(
            *(_static_migration_sql(arg, constants) for arg in node.args))
    raise ValueError("unsupported static migration SQL")


def _policy_body(statement, keyword):
    match = re.search(r"\b" + keyword + r"\s*\(", statement, re.I)
    if match is None:
        return None
    start = match.end()
    depth, quoted, i = 1, False, start
    while i < len(statement):
        char = statement[i]
        if char == "'":
            if quoted and i + 1 < len(statement) and statement[i + 1] == "'":
                i += 1
            else:
                quoted = not quoted
        elif not quoted and char == "(":
            depth += 1
        elif not quoted and char == ")":
            depth -= 1
            if not depth:
                return statement[start:i]
        i += 1
    raise ValueError("unbalanced published policy")


def _policy_sql_tokens(value):
    """Tokenize without changing expression structure or literal contents."""
    if value is None:
        return None
    pattern = re.compile(r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|"
                         r"[A-Za-z_][A-Za-z0-9_$]*|\d+(?:\.\d+)?|"
                         r"::|->>|->|#>>|#>|<=|>=|<>|!=|\|\||:=|"
                         r"[~!@#%^&|`?+*/<>=-]+|[^\s]")
    raw = pattern.findall(value)
    if any(token in ("'", '"') for token in raw):
        raise ValueError("unterminated SQL quote")
    tokens = tuple(token if token.startswith(("'", '"')) else token.casefold()
                   for token in raw)
    if tokens.count("(") != tokens.count(")"):
        raise ValueError("unbalanced policy expression")
    depth = 0
    for token in tokens:
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
            if depth < 0:
                raise ValueError("unbalanced policy expression")
    # Remove balanced wrappers only when they enclose the complete expression.
    while len(tokens) >= 2 and tokens[0] == "(" and tokens[-1] == ")":
        depth = 0
        wraps_all = True
        for index, token in enumerate(tokens):
            if token == "(":
                depth += 1
            elif token == ")":
                depth -= 1
                if depth == 0 and index != len(tokens) - 1:
                    wraps_all = False
                    break
        if not wraps_all:
            break
        tokens = tokens[1:-1]
    return tokens


def _normalize_policy_sql(value):
    """Compatibility name for strict lexical policy comparison."""
    return _policy_sql_tokens(value)


_CHAIN_UUID_POLICY_FIELDS = frozenset({
    (("tasks", "jous_tasks_economic_processor_dispatch_claim_select"), "USING"),
    (("route_decisions", "jous_route_decisions_pre_dispatch_economic_select"), "USING"),
    (("provider_connections", "jous_provider_connections_select"), "USING"),
    (("provider_connections", "jous_provider_connections_insert"), "WITH_CHECK"),
    (("provider_connections", "jous_provider_connections_update"), "USING"),
    (("provider_connections", "jous_provider_connections_update"), "WITH_CHECK"),
    (("provider_connection_events", "jous_provider_connection_events_insert"), "WITH_CHECK"),
    (("provider_data_transmission_authorizations", "jous_provider_transmission_select"), "USING"),
    (("provider_data_transmission_authorizations", "jous_provider_transmission_insert"), "WITH_CHECK"),
    (("provider_data_transmission_authorizations", "jous_provider_transmission_revoke"), "USING"),
    (("provider_data_transmission_authorizations", "jous_provider_transmission_revoke"), "WITH_CHECK"),
    (("provider_connections", "jous_provider_connections_processor_select"), "USING"),
    (("provider_data_transmission_authorizations", "jous_provider_transmission_processor_select"), "USING"),
    (("customer_commercial_price_versions", "jous_customer_price_select"), "USING"),
    (("customer_commercial_price_events", "jous_customer_price_events_select"), "USING"),
})


def _policy_uuid_catalog_variants(policy_key, field, expression):
    """Return source plus finite UUID deparse variants for this exact field."""
    if not (isinstance(policy_key, tuple) and len(policy_key) == 2 and
            all(isinstance(part, str) and part for part in policy_key)):
        raise ValueError("invalid policy identity")
    source = _policy_sql_tokens(expression)
    if source is None:
        return frozenset((None,))
    variants = {source}
    if (policy_key, field) not in _CHAIN_UUID_POLICY_FIELDS:
        return frozenset(variants)

    # Variants are generated separately for each source-derived (table, name,
    # field) contract. Only the two UUID type spellings used by this chain are
    # accepted; no function, operator, identifier, or arbitrary schema is folded.
    casts = []
    index = 0
    while index < len(source):
        if source[index:index + 2] != ("cast", "("):
            index += 1
            continue
        depth, end, split = 1, index + 2, None
        while end < len(source) and depth:
            token = source[end]
            if token == "(":
                depth += 1
            elif token == ")":
                depth -= 1
            elif depth == 1 and token == "as" and split is None:
                split = end
            end += 1
        if depth or split is None:
            raise ValueError("invalid policy CAST expression")
        type_tokens = source[split + 1:end - 1]
        if type_tokens not in (("uuid",), ("pg_catalog", ".", "uuid")):
            index = end
            continue
        operand = source[index + 2:split]
        if not operand:
            raise ValueError("empty policy CAST expression")
        # The only published UUID cast operand in these contracts is one
        # complete pg_catalog.current_setting(...) call. Do not apply the
        # CAST/postfix spelling variant to arbitrary expression operands.
        if (len(operand) < 5 or operand[:4] != ("pg_catalog", ".", "current_setting", "(") or
                operand[-1] != ")"):
            index = end
            continue
        operand_depth = 0
        operand_wraps_call = True
        for operand_index, token in enumerate(operand[3:], start=3):
            if token == "(":
                operand_depth += 1
            elif token == ")":
                operand_depth -= 1
                if operand_depth == 0 and operand_index != len(operand) - 1:
                    operand_wraps_call = False
                    break
                if operand_depth < 0:
                    operand_wraps_call = False
                    break
        if not operand_wraps_call or operand_depth != 0:
            index = end
            continue
        casts.append((index, end, operand))
        index = end

    # All combinations are finite and local to the exact policy field. Include
    # both source CAST and the two explicitly permitted catalog spellings.
    variants_for_cast = []
    for start, end, operand in casts:
        variants_for_cast.append((source[start:end],
                                  operand + ("::", "uuid"),
                                  ("(",) + operand + (")", "::", "uuid")))

    def build_variants(index, cursor, prefix):
        if index == len(casts):
            variants.add(prefix + source[cursor:])
            return
        start, end, _ = casts[index]
        for replacement in variants_for_cast[index]:
            build_variants(index + 1, end, prefix + source[cursor:start] + replacement)

    build_variants(0, 0, ())
    return frozenset(variants)


def _chain_policy_contract():
    """Read exactly the published policy statements without executing migrations."""
    directory = Path(__file__).resolve().parents[1] / "migrations" / "versions"
    files = ("0010_reconciliation_evidence.py", "0011_pre_dispatch_economic_authority.py",
             "0012_provider_connections.py", "0015_openai_data_transmission.py",
             "0016_customer_direct_reference_pricing.py", "0018_customer_commercial_price_authority.py")
    statements = []
    for filename in files:
        module = ast.parse((directory / filename).read_text(encoding="utf-8"))
        constants = {}
        for node in module.body:
            if not isinstance(node, ast.Assign):
                continue
            names = [x.id for x in node.targets if isinstance(x, ast.Name)]
            if not names:
                continue
            if names[0] == "UPGRADE_SQL" and isinstance(node.value, ast.Tuple):
                for part in node.value.elts:
                    try:
                        value = _static_migration_sql(part, constants)
                    except ValueError:
                        # Every UPGRADE_SQL member in the published chain is
                        # required to be statically resolvable. Never skip a
                        # possibly security-relevant statement.
                        raise DevelopmentMigrationHold("PUBLISHED_MIGRATION_CONTRACT_INCOMPLETE")
                    if re.match(r"\s*CREATE\s+POLICY\b", value, re.I):
                        statements.append(value)
            else:
                try:
                    value = _static_migration_sql(node.value, constants)
                except ValueError:
                    continue
                constants[names[0]] = value
                if names[0] in ("_TASK_SELECT", "_DECISION_SELECT"):
                    statements.append(value)
    result = {}
    pattern = r"\s*CREATE\s+POLICY\s+(\w+)\s+ON\s+public\.(\w+)\s+AS\s+(\w+)\s+FOR\s+(\w+)\s+TO\s+(\w+)"
    for statement in statements:
        match = re.match(pattern, statement, re.I)
        if not match:
            raise DevelopmentMigrationHold("PUBLISHED_MIGRATION_CONTRACT_INCOMPLETE")
        name, table, permissive, operation, role = match.groups()
        key = (table, name)
        using = _policy_body(statement, "USING")
        check = _policy_body(statement, r"WITH\s+CHECK")
        # Validate tokenization now so malformed/unsupported source fails closed;
        # preserve the source expression itself for finite field-scoped variants.
        _policy_sql_tokens(using)
        _policy_sql_tokens(check)
        result[key] = (table, name, permissive.upper(), (role,), operation.upper(), using, check)
    if len(result) != 17:
        raise DevelopmentMigrationHold("PUBLISHED_MIGRATION_CONTRACT_INCOMPLETE")
    return result


def _chain_new_table_acl_contract():
    """Resolve the seven new tables' explicit table/column grants from source."""
    directory = Path(__file__).resolve().parents[1] / "migrations" / "versions"
    files = ("0010_reconciliation_evidence.py", "0012_provider_connections.py",
             "0015_openai_data_transmission.py", "0016_customer_direct_reference_pricing.py",
             "0018_customer_commercial_price_authority.py")
    result = set()
    for filename in files:
        module = ast.parse((directory / filename).read_text(encoding="utf-8"))
        for node in module.body:
            if not (isinstance(node, ast.Assign) and
                    any(isinstance(x, ast.Name) and x.id == "UPGRADE_SQL" for x in node.targets) and
                    isinstance(node.value, ast.Tuple)):
                continue
            for part in node.value.elts:
                if not (isinstance(part, ast.Constant) and isinstance(part.value, str)):
                    continue
                statement = part.value.strip()
                if not re.match(r"GRANT\s", statement, re.I):
                    continue
                match = re.fullmatch(
                    r"GRANT\s+(\w+)(?:\s*\(([^)]*)\))?\s+ON\s+(.+?)\s+TO\s+([\w,]+)",
                    statement, re.I | re.S)
                if not match:
                    raise DevelopmentMigrationHold("PUBLISHED_MIGRATION_CONTRACT_INCOMPLETE")
                privilege, columns, targets, grantees = match.groups()
                tables = [x.strip().removeprefix("public.") for x in targets.split(",")]
                for table in tables:
                    if table not in _CHAIN_NEW_TABLES:
                        continue
                    for grantee in grantees.split(","):
                        for column in ([x.strip() for x in columns.split(",")] if columns else [None]):
                            result.add((table, column, "postgres", grantee, privilege.upper(), False))
    if {row[0] for row in result} != _CHAIN_NEW_TABLES:
        raise DevelopmentMigrationHold("PUBLISHED_MIGRATION_CONTRACT_INCOMPLETE")
    return result


def _catalog_acl_snapshot(connection, tables):
    """Capture explicit non-owner table and column ACLs, including PUBLIC and all roles."""
    rows = connection.execute(text("""SELECT c.relname, NULL::text,
        pg_catalog.pg_get_userbyid(a.grantor),
        CASE WHEN a.grantee=0 THEN 'PUBLIC' ELSE pg_catalog.pg_get_userbyid(a.grantee) END,
        a.privilege_type, a.is_grantable
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        CROSS JOIN LATERAL pg_catalog.aclexplode(COALESCE(c.relacl,pg_catalog.acldefault('r',c.relowner))) a
        WHERE n.nspname='public' AND c.relname=ANY(CAST(:tables AS text[])) AND a.grantee<>c.relowner
        UNION ALL
        SELECT c.relname,att.attname,pg_catalog.pg_get_userbyid(a.grantor),
        CASE WHEN a.grantee=0 THEN 'PUBLIC' ELSE pg_catalog.pg_get_userbyid(a.grantee) END,
        a.privilege_type,a.is_grantable
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_catalog.pg_attribute att ON att.attrelid=c.oid AND att.attnum>0 AND NOT att.attisdropped
        CROSS JOIN LATERAL pg_catalog.aclexplode(att.attacl) a
        WHERE n.nspname='public' AND c.relname=ANY(CAST(:tables AS text[])) AND a.grantee<>c.relowner"""),
        {"tables": list(tables)}).all()
    return [tuple(row) for row in rows]


def _catalog_owner_acl_snapshot(connection, tables):
    """Capture owner ACL rows separately so predecessor ownership grants remain continuous."""
    rows = connection.execute(text("""SELECT c.relname,NULL::text,
        pg_catalog.pg_get_userbyid(a.grantor),pg_catalog.pg_get_userbyid(a.grantee),
        a.privilege_type,a.is_grantable
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        CROSS JOIN LATERAL pg_catalog.aclexplode(
          COALESCE(c.relacl,pg_catalog.acldefault('r',c.relowner))) a
        WHERE n.nspname='public' AND c.relname=ANY(CAST(:tables AS text[]))
          AND a.grantee=c.relowner
        UNION ALL
        SELECT c.relname,att.attname,pg_catalog.pg_get_userbyid(a.grantor),
        pg_catalog.pg_get_userbyid(a.grantee),a.privilege_type,a.is_grantable
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_catalog.pg_attribute att ON att.attrelid=c.oid AND att.attnum>0 AND NOT att.attisdropped
        CROSS JOIN LATERAL pg_catalog.aclexplode(
          att.attacl) a
        WHERE n.nspname='public' AND c.relname=ANY(CAST(:tables AS text[]))
          AND a.grantee=c.relowner"""), {"tables": list(tables)}).all()
    return [tuple(row) for row in rows]


def _owner_acl_continuity_matches(baseline, actual):
    before, after = set(baseline), set(actual)
    return len(before) == len(baseline) and len(after) == len(actual) and before == after


def _catalog_acl_continuity_matches(baseline, actual, new_acl):
    """Compare all non-owner ACLs against the exact published predecessor and new-table grants."""
    additions = {("tasks", col, "postgres", "jous_economic_processor", "SELECT", False)
                 for col in ("id", "organization_id", "project_id", "actor_user_id",
                             "dispatch_claim_id", "dispatch_deadline_at")}
    additions.update(("route_pricing_versions", "cached_input_price_per_1m", "postgres", role, "SELECT", False)
                     for role in ("jous_runtime", "jous_economic_processor"))
    additions.add(("usage_events", "cached_input_tokens", "postgres", "jous_economic_processor", "SELECT", False))
    additions.update(("route_decisions", col, "postgres", "jous_runtime", privilege, False)
                     for col in _CEPC_COLUMNS for privilege in ("SELECT", "INSERT"))
    before, after = set(baseline), set(actual)
    return (len(before) == len(baseline) and len(after) == len(actual) and
            not before.intersection(additions | new_acl) and
            after == before | additions | new_acl)


def _policy_continuity_matches(baseline, actual, expected_delta):
    def metadata(row):
        table, name, permissive, roles, operation, using, check = row
        return (table, name, permissive, tuple(roles), operation)

    def expression_pair(row):
        return (_policy_sql_tokens(row[5]), _policy_sql_tokens(row[6]))

    try:
        before = {tuple(row[:2]): row for row in baseline}
        after = {tuple(row[:2]): row for row in actual}
        if (len(before) != len(baseline) or len(after) != len(actual) or
                set(before).intersection(expected_delta) or
                set(after) != set(before) | set(expected_delta)):
            return False
        # Existing policies must remain lexically identical apart from
        # whitespace, unquoted case, and balanced whole-expression wrappers.
        for key, old in before.items():
            new = after[key]
            if metadata(old) != metadata(new) or expression_pair(old) != expression_pair(new):
                return False
        # New policies use only variants generated for their exact source key
        # and field. The comparison never shares a variant across policy rows.
        for key, expected in expected_delta.items():
            found = after[key]
            if metadata(expected) != metadata(found):
                return False
            for field, index in (("USING", 5), ("WITH_CHECK", 6)):
                allowed = _policy_uuid_catalog_variants(key, field, expected[index])
                if _policy_sql_tokens(found[index]) not in allowed:
                    return False
        return True
    except (TypeError, ValueError):
        return False


def _rls_policy_snapshot(connection):
    rls = connection.execute(text("""SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind='r' ORDER BY c.relname""")).all()
    policies = connection.execute(text("""SELECT tablename,policyname,permissive,roles,cmd,
        qual,with_check FROM pg_catalog.pg_policies WHERE schemaname='public'
        ORDER BY tablename,policyname""")).all()
    return {"rls": [tuple(row) for row in rls],
            "policies": [tuple(row) for row in policies]}


def capture_prestate(connection):
    identity = connection.execute(text(
        "SELECT current_database(), current_user, pg_catalog.current_setting('server_encoding')"
    )).one()
    if identity[0] != "postgres" or identity[1] != "postgres" or identity[2] != "UTF8":
        raise DevelopmentMigrationHold("DEVELOPMENT_DATABASE_IDENTITY_REJECTED")
    revision = read_revision(connection)
    if revision != START_REVISION:
        raise DevelopmentMigrationHold("DEVELOPMENT_START_REVISION_REJECTED")
    roles = _role_snapshot(connection)
    if not _role_snapshot_security_valid(roles):
        raise DevelopmentMigrationHold("DEVELOPMENT_ROLE_STATE_REJECTED")
    rls = _rls_policy_snapshot(connection)["rls"]
    application_rls = [row for row in rls if row[0] not in
                       ("jous_disposable_database_sentinel", "alembic_version")]
    if not application_rls or any(not row[1] or not row[2] for row in application_rls):
        raise DevelopmentMigrationHold("DEVELOPMENT_RLS_PRESTATE_REJECTED")
    data = _data_snapshot(connection)
    return {"revision": revision, "data": data,
            "roles": roles,
            "security": _security_snapshot(connection),
            "catalog_acl": _catalog_acl_snapshot(connection, data),
            "catalog_owner_acl": _catalog_owner_acl_snapshot(connection, data),
            "rls_policies": _rls_policy_snapshot(connection)}


def _require(connection, sql, params=None, code="MIGRATION_CERTIFICATION_REJECTED"):
    if _scalar(connection, sql, params) is not True:
        raise DevelopmentMigrationHold(code)


def certify_release(connection, *, baseline, independent=False):
    """Fail-closed 0018 commit/post-commit gate; returns only a small evidence map."""
    versions = list(connection.execute(text(_VERSION_SQL)).scalars())
    if versions != [TARGET_REVISION]:
        raise DevelopmentMigrationHold("POST_MIGRATION_REVISION_REJECTED")
    _require(connection, """SELECT current_database()='postgres' AND current_user='postgres'
        AND pg_catalog.current_setting('server_encoding')='UTF8'""", code="DEVELOPMENT_TARGET_IDENTITY_REJECTED")
    _require(connection, """SELECT pg_catalog.pg_get_userbyid(c.relowner)='postgres'
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname='route_decisions'""",
        code="ROUTE_DECISIONS_OWNER_REJECTED")
    _require(connection, """SELECT count(*)=2 FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind='r' AND c.relname=ANY(CAST(:names AS text[]))
          AND pg_catalog.pg_get_userbyid(c.relowner)='postgres'""",
        {"names": list(_PRICE_TABLES)})
    _require(connection, """SELECT count(*)=4 FROM pg_catalog.pg_attribute a
        JOIN pg_catalog.pg_class c ON c.oid=a.attrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname='route_decisions' AND a.attnum>0
          AND NOT a.attisdropped AND a.attname=ANY(CAST(:names AS text[]))""", {"names": list(_CEPC_COLUMNS)})
    _require(connection, """SELECT
        (SELECT count(*)=32 FROM information_schema.columns WHERE table_schema='public'
          AND table_name='customer_commercial_price_versions') AND
        (SELECT count(*)=13 FROM information_schema.columns WHERE table_schema='public'
          AND table_name='customer_commercial_price_events') AND
        (SELECT count(*)=4 FROM information_schema.columns WHERE table_schema='public'
          AND table_name='route_decisions' AND column_name=ANY(CAST(:cepc AS text[]))
          AND is_nullable='YES' AND column_default IS NULL
          AND ((column_name IN ('customer_price_authority_id','customer_price_authority_digest')
                AND data_type IN ('uuid','bytea')) OR
               (column_name='customer_price_authority_version' AND data_type='integer') OR
               (column_name='customer_effective_cost_usd' AND data_type='numeric')))""",
        {"cepc": list(_CEPC_COLUMNS)}, code="0018_COLUMN_CONTRACT_REJECTED")
    for names, rel in ((_CONSTRAINTS, None), (_INDEXES, None), (_FUNCTIONS, None),
                       (_TRIGGERS, None), (_POLICIES, None)):
        # The relation catalog is authoritative for the requested object class.
        if names is _CONSTRAINTS:
            sql = "SELECT count(*)=cardinality(CAST(:names AS text[])) FROM pg_catalog.pg_constraint WHERE conname=ANY(CAST(:names AS text[]))"
        elif names is _INDEXES:
            sql = "SELECT count(*)=cardinality(CAST(:names AS text[])) FROM pg_catalog.pg_class WHERE relkind='i' AND relname=ANY(CAST(:names AS text[]))"
        elif names is _FUNCTIONS:
            sql = "SELECT count(*)=cardinality(CAST(:names AS text[])) FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname=ANY(CAST(:names AS text[]))"
        elif names is _TRIGGERS:
            sql = "SELECT count(*)=cardinality(CAST(:names AS text[])) FROM pg_catalog.pg_trigger WHERE NOT tgisinternal AND tgname=ANY(CAST(:names AS text[]))"
        else:
            sql = "SELECT count(*)=cardinality(CAST(:names AS text[])) FROM pg_catalog.pg_policy WHERE polname=ANY(CAST(:names AS text[]))"
        _require(connection, sql, {"names": list(names)})
    _verify_exact_catalog_contract(connection)
    _require(connection, """SELECT count(*)=20 FROM pg_catalog.pg_constraint pc
        JOIN pg_catalog.pg_class c ON c.oid=pc.conrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname=ANY(CAST(:tables AS text[]))""",
        {"tables": list(_PRICE_TABLES)}, code="0018_EXTRA_TABLE_CONSTRAINT_REJECTED")
    _require(connection, """SELECT count(*)=8 FROM pg_catalog.pg_index i
        JOIN pg_catalog.pg_class t ON t.oid=i.indrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=t.relnamespace
        WHERE n.nspname='public' AND t.relname=ANY(CAST(:tables AS text[]))""",
        {"tables": list(_PRICE_TABLES)}, code="0018_EXTRA_TABLE_INDEX_REJECTED")
    _require(connection, """SELECT count(*)=3 FROM pg_catalog.pg_trigger t
        JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname=ANY(CAST(:tables AS text[]))
          AND NOT t.tgisinternal""",
        {"tables": list(_PRICE_TABLES)}, code="0018_EXTRA_TABLE_TRIGGER_REJECTED")
    _require(connection, """SELECT count(*)=4 AND pg_catalog.bool_and(i.indisvalid AND i.indisready)
        AND pg_catalog.bool_and((c.relname IN ('uq_customer_price_single_supersession',
             'uq_customer_price_single_revocation')) = i.indisunique)
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_index i ON i.indexrelid=c.oid
        WHERE c.relkind='i' AND c.relname=ANY(CAST(:names AS text[]))""",
        {"names": list(_INDEXES)}, code="PRICE_INDEX_CONTRACT_REJECTED")
    _require(connection, """SELECT count(*)=2 FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname=ANY(CAST(:names AS text[])) AND c.relrowsecurity AND c.relforcerowsecurity""",
        {"names": list(_PRICE_TABLES)})
    for table in _PRICE_TABLES:
        if _scalar(connection, f"SELECT count(*)=0 FROM public.{table}") is not True:
            raise DevelopmentMigrationHold("NEW_PRICE_TABLES_NOT_EMPTY")
    _require(connection, """SELECT NOT pg_catalog.has_table_privilege('jous_runtime',
        'public.customer_commercial_price_events','SELECT')
        AND NOT pg_catalog.has_table_privilege('jous_runtime',
        'public.customer_commercial_price_versions','SELECT')
        AND NOT pg_catalog.has_table_privilege('jous_runtime',
        'public.customer_commercial_price_events','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
        AND NOT pg_catalog.has_table_privilege('jous_runtime',
        'public.customer_commercial_price_versions','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
        AND NOT pg_catalog.has_column_privilege('jous_runtime',
        'public.customer_commercial_price_events','event_id','SELECT')
        AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c
          CROSS JOIN LATERAL pg_catalog.aclexplode(COALESCE(c.relacl,
            pg_catalog.acldefault('r',c.relowner))) acl
          WHERE c.relname=ANY(ARRAY['customer_commercial_price_versions',
            'customer_commercial_price_events']) AND acl.grantee=0)
        AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c
          JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
          CROSS JOIN LATERAL pg_catalog.aclexplode(a.attacl) acl
          WHERE c.relname=ANY(ARRAY['customer_commercial_price_versions',
            'customer_commercial_price_events']) AND a.attnum>0 AND NOT a.attisdropped
            AND acl.grantee=0)""")
    security_reader_relation_access = _scalar(connection, """SELECT
        pg_catalog.has_table_privilege('jous_security_reader',
          'public.customer_commercial_price_versions','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') OR
        pg_catalog.has_table_privilege('jous_security_reader',
          'public.customer_commercial_price_events','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')""")
    security_reader_column_access = _scalar(connection, """SELECT
        pg_catalog.has_any_column_privilege('jous_security_reader',
          'public.customer_commercial_price_versions','SELECT,INSERT,UPDATE,REFERENCES') OR
        pg_catalog.has_any_column_privilege('jous_security_reader',
          'public.customer_commercial_price_events','SELECT,INSERT,UPDATE,REFERENCES')""")
    if not _security_reader_price_access_denied(
            security_reader_relation_access, security_reader_column_access):
        raise DevelopmentMigrationHold("SECURITY_READER_PRICE_ACCESS_REJECTED")
    _require(connection, """SELECT NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        CROSS JOIN (VALUES ('anon'),('authenticated'),('service_role')) r(role_name)
        WHERE n.nspname='public' AND c.relname=ANY(CAST(:tables AS text[])) AND
          (pg_catalog.has_any_column_privilege(r.role_name,c.oid,'SELECT,INSERT,UPDATE,REFERENCES') OR
           pg_catalog.has_table_privilege(r.role_name,c.oid,'INSERT,DELETE,TRUNCATE,TRIGGER')))""",
        {"tables": list(_PRICE_TABLES)}, code="UNEXPECTED_PRICE_ROLE_GRANT")
    _require(connection, """SELECT pg_catalog.has_column_privilege('jous_economic_processor',
        'public.usage_events','cached_input_tokens','SELECT')
        AND NOT pg_catalog.has_table_privilege('jous_economic_processor',
        'public.usage_events','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
        AND (SELECT array_agg(column_name ORDER BY column_name)=CAST(:economic_columns AS text[])
          FROM information_schema.column_privileges
          WHERE table_schema='public' AND table_name='usage_events'
            AND grantee='jous_economic_processor' AND privilege_type='SELECT')
        AND NOT EXISTS (SELECT 1 FROM information_schema.column_privileges
          WHERE table_schema='public' AND table_name='usage_events'
            AND grantee='jous_economic_processor' AND privilege_type<>'SELECT')""",
        {"economic_columns": sorted(_ECONOMIC_PROCESSOR_SELECT)})
    observed_economic_columns = connection.execute(text("""SELECT column_name
        FROM information_schema.column_privileges WHERE table_schema='public'
          AND table_name='usage_events' AND grantee='jous_economic_processor'
          AND privilege_type='SELECT' ORDER BY column_name""")).scalars().all()
    observed_economic_relations = connection.execute(text("""SELECT privilege_type
        FROM information_schema.role_table_grants WHERE table_schema='public'
          AND table_name='usage_events' AND grantee='jous_economic_processor'""")).scalars().all()
    observed_economic_other_columns = connection.execute(text("""SELECT privilege_type
        FROM information_schema.column_privileges WHERE table_schema='public'
          AND table_name='usage_events' AND grantee='jous_economic_processor'
          AND privilege_type<>'SELECT'""")).scalars().all()
    if not _economic_acl_matches(observed_economic_columns, observed_economic_relations,
                                 observed_economic_other_columns):
        raise DevelopmentMigrationHold("ECONOMIC_PROCESSOR_ALLOWLIST_REJECTED")
    _require(connection, """SELECT count(*)=6 FROM pg_catalog.pg_roles
        WHERE rolname=ANY(ARRAY['jous_runtime','jous_security_reader','jous_economic_processor',
          'anon','authenticated','service_role'])""")
    for table, expected in (("customer_commercial_price_versions", _VERSION_SELECT),
                            ("customer_commercial_price_events", _EVENT_SELECT)):
        _require(connection, """SELECT count(*)=cardinality(CAST(:cols AS text[])) FROM information_schema.column_privileges
            WHERE table_schema='public' AND table_name=:table AND grantee='jous_runtime'
              AND privilege_type='SELECT' AND column_name=ANY(CAST(:cols AS text[]))""",
            {"cols": list(expected), "table": table}, code="RUNTIME_PRICE_GRANT_REJECTED")
        _require(connection, """SELECT count(*)=cardinality(CAST(:cols AS text[]))
            FROM information_schema.column_privileges WHERE table_schema='public'
              AND table_name=:table AND grantee='jous_runtime' AND privilege_type='SELECT'""",
            {"cols": list(expected), "table": table}, code="RUNTIME_PRICE_GRANT_BROADENED")
        _require(connection, """SELECT NOT EXISTS (SELECT 1 FROM information_schema.column_privileges
            WHERE table_schema='public' AND table_name=:table AND grantee='jous_runtime'
              AND privilege_type<>'SELECT')""", {"table": table},
            code="RUNTIME_PRICE_PRIVILEGE_BROADENED")
    _require(connection, """SELECT count(*)=8 FROM information_schema.column_privileges
        WHERE table_schema='public' AND table_name='route_decisions' AND grantee='jous_runtime'
          AND column_name=ANY(CAST(:cols AS text[])) AND privilege_type IN ('SELECT','INSERT')
          AND NOT EXISTS (SELECT 1 FROM information_schema.column_privileges x
            WHERE x.table_schema='public' AND x.table_name='route_decisions'
              AND x.grantee='jous_runtime' AND x.column_name=ANY(CAST(:cols AS text[]))
              AND x.privilege_type NOT IN ('SELECT','INSERT'))
          AND (SELECT count(*)=8 FROM information_schema.column_privileges
            WHERE table_schema='public' AND table_name='route_decisions' AND grantee='jous_runtime'
              AND column_name=ANY(CAST(:cols AS text[])) AND privilege_type IN ('SELECT','INSERT'))""",
        {"cols": list(_CEPC_COLUMNS)}, code="RUNTIME_CEPC_GRANT_REJECTED")
    runtime_price_columns = connection.execute(text("""SELECT table_name,column_name,privilege_type
        FROM information_schema.column_privileges WHERE table_schema='public'
          AND table_name=ANY(CAST(:tables AS text[])) AND grantee='jous_runtime'"""),
        {"tables": list(_PRICE_TABLES)}).all()
    runtime_price_relations = connection.execute(text("""SELECT table_name,privilege_type
        FROM information_schema.role_table_grants WHERE table_schema='public'
          AND table_name=ANY(CAST(:tables AS text[])) AND grantee='jous_runtime'"""),
        {"tables": list(_PRICE_TABLES)}).all()
    if not _runtime_price_grants_match(
            [(row[0], row[1], row[2]) for row in runtime_price_columns], runtime_price_relations):
        raise DevelopmentMigrationHold("RUNTIME_PRICE_GRANTS_NOT_EXACT")

    if not _role_state_matches(_role_snapshot(connection), baseline["roles"]):
        raise DevelopmentMigrationHold("PREREQUISITE_ROLE_STATE_CHANGED")
    old_tables = list(baseline["data"])
    security_post = _security_snapshot(connection, tables=old_tables)
    if not _preexisting_grants_match(baseline["security"], security_post):
        raise DevelopmentMigrationHold("PREEXISTING_GRANTS_CHANGED")
    _require(connection, """SELECT count(*)=7 AND pg_catalog.bool_and(
        pg_catalog.pg_get_userbyid(c.relowner)='postgres')
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind='r' AND c.relname=ANY(CAST(:tables AS text[]))""",
        {"tables": list(_CHAIN_NEW_TABLES)})
    _require(connection, """SELECT count(*)=7 AND pg_catalog.bool_and(
        NOT EXISTS (SELECT 1 FROM pg_catalog.aclexplode(
          COALESCE(c.relacl,pg_catalog.acldefault('r',c.relowner))) actual
          WHERE actual.grantee=c.relowner AND NOT EXISTS (
            SELECT 1 FROM pg_catalog.aclexplode(pg_catalog.acldefault('r',c.relowner)) expected
            WHERE (expected.grantor,expected.grantee,expected.privilege_type,expected.is_grantable)=
                  (actual.grantor,actual.grantee,actual.privilege_type,actual.is_grantable)))
        AND NOT EXISTS (SELECT 1 FROM pg_catalog.aclexplode(pg_catalog.acldefault('r',c.relowner)) expected
          WHERE expected.grantee=c.relowner AND NOT EXISTS (
            SELECT 1 FROM pg_catalog.aclexplode(
              COALESCE(c.relacl,pg_catalog.acldefault('r',c.relowner))) actual
            WHERE (actual.grantor,actual.grantee,actual.privilege_type,actual.is_grantable)=
                  (expected.grantor,expected.grantee,expected.privilege_type,expected.is_grantable)))
        AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute att
          CROSS JOIN LATERAL pg_catalog.aclexplode(
            att.attacl) a
          WHERE att.attrelid=c.oid AND att.attnum>0 AND NOT att.attisdropped
            AND a.grantee=c.relowner))
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind='r' AND c.relname=ANY(CAST(:tables AS text[]))""",
        {"tables": list(_CHAIN_NEW_TABLES)}, code="NEW_TABLE_OWNER_ACL_REJECTED")
    catalog_acl = _catalog_acl_snapshot(connection, set(old_tables) | _CHAIN_NEW_TABLES)
    if not _catalog_acl_continuity_matches(baseline["catalog_acl"], catalog_acl,
                                           _chain_new_table_acl_contract()):
        raise DevelopmentMigrationHold("PREEXISTING_GRANTS_CHANGED")
    if not _owner_acl_continuity_matches(baseline["catalog_owner_acl"],
                                         _catalog_owner_acl_snapshot(connection, old_tables)):
        raise DevelopmentMigrationHold("PREEXISTING_GRANTS_CHANGED")
    rls_post = _rls_policy_snapshot(connection)
    if not _rls_continuity_matches(baseline["rls_policies"]["rls"], rls_post["rls"]):
        raise DevelopmentMigrationHold("PREEXISTING_RLS_CHANGED")
    if not _policy_continuity_matches(baseline["rls_policies"]["policies"],
                                      rls_post["policies"], _chain_policy_contract()):
        raise DevelopmentMigrationHold("PREEXISTING_POLICIES_CHANGED")
    _require(connection, """SELECT count(*)=2 FROM pg_catalog.pg_policies
        WHERE schemaname='public' AND tablename=ANY(CAST(:tables AS text[]))
          AND policyname=ANY(CAST(:policies AS text[])) AND cmd='SELECT'
          AND roles=ARRAY['jous_runtime'] AND permissive='PERMISSIVE'
          AND qual IS NOT NULL AND with_check IS NULL AND
        (SELECT count(*)=2 FROM pg_catalog.pg_policies WHERE schemaname='public'
          AND tablename=ANY(CAST(:tables AS text[])))""",
        {"tables": list(_PRICE_TABLES), "policies": list(_POLICIES)},
        code="PRICE_POLICY_CONTRACT_REJECTED")
    _require(connection, """SELECT count(*)=3 FROM pg_catalog.pg_proc p
        JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
        JOIN pg_catalog.pg_roles owner ON owner.oid=p.proowner
        JOIN pg_catalog.pg_language l ON l.oid=p.prolang
        WHERE n.nspname='public' AND p.proname=ANY(CAST(:names AS text[]))
          AND owner.rolname='postgres' AND l.lanname='plpgsql' AND NOT p.prosecdef
          AND p.proconfig=ARRAY['search_path=pg_catalog']
          AND NOT EXISTS (SELECT 1 FROM pg_catalog.aclexplode(COALESCE(p.proacl,
            pg_catalog.acldefault('f',p.proowner))) a WHERE a.grantee<>p.proowner)""",
        {"names": list(_FUNCTIONS)}, code="PRICE_FUNCTION_SECURITY_REJECTED")
    _require(connection, """SELECT count(*)=4 FROM pg_catalog.pg_trigger t
        JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
        JOIN pg_catalog.pg_proc p ON p.oid=t.tgfoid
        JOIN pg_catalog.pg_namespace pn ON pn.oid=p.pronamespace
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND NOT t.tgisinternal AND t.tgenabled='O'
          AND ((t.tgname='customer_commercial_price_versions_immutable'
                AND c.relname='customer_commercial_price_versions'
                AND p.proname='guard_customer_commercial_price_immutable' AND t.tgtype=27) OR
               (t.tgname IN ('customer_commercial_price_events_immutable',
                             'customer_commercial_price_event_guard')
                AND c.relname='customer_commercial_price_events' AND
                  ((t.tgname='customer_commercial_price_events_immutable' AND
                    p.proname='guard_customer_commercial_price_immutable' AND t.tgtype=27) OR
                   (t.tgname='customer_commercial_price_event_guard' AND
                    p.proname='validate_customer_price_event' AND t.tgtype=7))) OR
               (t.tgname='route_decision_customer_price_guard' AND c.relname='route_decisions'
                AND p.proname='validate_route_decision_customer_price' AND t.tgtype=23))
          AND pn.nspname='public'""",
        code="PRICE_TRIGGER_BINDING_REJECTED")
    _require(connection, """SELECT NOT EXISTS (SELECT 1 FROM information_schema.column_privileges
        WHERE table_schema='public' AND table_name=ANY(CAST(:tables AS text[]))
          AND grantee='jous_runtime' AND privilege_type IN ('INSERT','UPDATE','REFERENCES'))""",
        {"tables": list(_PRICE_TABLES)}, code="RUNTIME_PRICE_PRIVILEGE_BROADENED")

    pre_columns = {table: state["columns"] for table, state in baseline["data"].items()}
    post_data = _data_snapshot(connection, expected_columns=pre_columns)
    for table, state in baseline["data"].items():
        actual = post_data.get(table)
        if (actual is None or actual["count"] != state["count"] or
                actual["digest"] != state["digest"]):
            raise DevelopmentMigrationHold("PREEXISTING_DATA_CHANGED")
    return {"revision": versions[0], "existing_tables_preserved": len(baseline["data"]),
            "independent": bool(independent)}


def _run_alembic_and_certify(sync_connection, *, authority, config_factory,
                             upgrade_fn, baseline, certifier):
    if not sync_connection.in_transaction():
        raise DevelopmentMigrationHold("CALLER_TRANSACTION_REQUIRED")
    transaction = sync_connection.get_transaction()
    cfg = config_factory()
    cfg.attributes["connection"] = sync_connection
    cfg.attributes["_jous_controlled_development_authority"] = authority
    cfg.attributes["_jous_controlled_development_operation"] = "upgrade"
    validate_authority(authority, environment="development", command="upgrade",
                       target=TARGET_REVISION, current_revision=START_REVISION)
    upgrade_fn(cfg, TARGET_REVISION)
    certifier(sync_connection, baseline=baseline, independent=False)
    if not sync_connection.in_transaction() or sync_connection.get_transaction() is not transaction:
        raise DevelopmentMigrationHold("ALEMBIC_TRANSACTION_OWNERSHIP_LOST")


async def execute_operation(engine, authority, *, config_factory=None, upgrade_fn=None,
                            certifier=certify_release):
    """Execute one operation with caller-owned transaction and fresh post-check checkout."""
    validate_authority(authority, environment="development", command="upgrade",
                       target=TARGET_REVISION, current_revision=START_REVISION)
    config_factory = config_factory or (lambda: Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")))
    upgrade_fn = upgrade_fn or command.upgrade
    async with engine.connect() as preflight:
        baseline = await preflight.run_sync(capture_prestate)
    async with engine.connect() as migration:
        if migration.sync_connection.in_transaction():
            raise DevelopmentMigrationHold("MIGRATION_CONNECTION_NOT_FRESH")
        transaction = await migration.begin()
        try:
            await migration.run_sync(lambda conn: _run_alembic_and_certify(
                conn, authority=authority, config_factory=config_factory,
                upgrade_fn=upgrade_fn, baseline=baseline, certifier=certifier))
            await transaction.commit()
        except BaseException:
            if transaction.is_active:
                await transaction.rollback()
            raise
    await engine.dispose()
    async with engine.connect() as postcommit:
        result = await postcommit.run_sync(
            lambda conn: certifier(conn, baseline=baseline, independent=True))
    return result


async def _run_from_process_environment():
    global _OPERATOR_ENTRY_ACTIVE
    engine = None
    _OPERATOR_ENTRY_ACTIVE = True
    try:
        authority = _issue_for_operator_runner()
        settings = load_controlled_development_migration_settings(authority)
        connect_args = migration_transport.connection_arguments(settings, authority=authority)
        url = settings.database_url.get_secret_value()
        from sqlalchemy.engine import make_url
        engine = create_async_engine(
            make_url(url).set(drivername="postgresql+asyncpg"),
            connect_args=connect_args, pool_size=1, max_overflow=0,
            pool_pre_ping=False, echo=False, hide_parameters=True)
        return await execute_operation(engine, authority)
    finally:
        if engine is not None:
            await engine.dispose()
        # The runner owns the process-scoped migration secret and removes it on exit.
        os.environ.pop("JOUS_MIGRATION_DATABASE_URL", None)
        _OPERATOR_ENTRY_ACTIVE = False


def main():
    try:
        asyncio.run(_run_from_process_environment())
    except Exception as exc:
        # Do not render exception args: driver/Alembic errors can contain DSNs.
        message = f"DEVELOPMENT_MIGRATION_HOLD:{type(exc).__name__}"
        if (type(exc) is DevelopmentMigrationRejected and len(exc.args) == 1 and
                type(exc.args[0]) is str and exc.args[0] in _SAFE_REJECTION_CODES):
            message += f":{exc.args[0]}"
        elif (type(exc) is DevelopmentMigrationHold and len(exc.args) == 1 and
              type(exc.args[0]) is str and exc.args[0] in _SAFE_HOLD_CODES):
            message += f"\nSAFE_HOLD_CODE={exc.args[0]}"
        raise SystemExit(message) from None


if __name__ == "__main__":
    main()
