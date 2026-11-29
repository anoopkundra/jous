"""Fail-closed catalog boundary for customer provider-connection metadata."""
from sqlalchemy import text

from .database import DatabaseUnavailable
from .usage_event_validation import validate_economic_usage_event_runtime


REVISION = "0017_processor_cached_input_acl"
_RELATIONS = text("""SELECT c.relname::text,pg_catalog.pg_get_userbyid(c.relowner)::text,c.relkind::text,
 c.relrowsecurity,c.relforcerowsecurity FROM pg_catalog.pg_class c
 JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname='public' AND c.relname IN ('provider_connections','provider_connection_events','provider_data_transmission_authorizations')
 ORDER BY c.relname""")
_COLUMNS = text("""SELECT c.relname::text,a.attname::text,pg_catalog.format_type(a.atttypid,a.atttypmod),
 a.attnotnull FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
 JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
 WHERE n.nspname='public' AND c.relname IN ('provider_connections','provider_connection_events','provider_data_transmission_authorizations')
 AND a.attnum>0 AND NOT a.attisdropped ORDER BY c.relname,a.attnum""")
_POLICIES = text("""SELECT c.relname::text,p.polname::text,p.polcmd::text,p.polpermissive,
 ARRAY(SELECT r.rolname::text FROM pg_catalog.pg_roles r WHERE r.oid=ANY(p.polroles) ORDER BY r.rolname),
 pg_catalog.pg_get_expr(p.polqual,p.polrelid),pg_catalog.pg_get_expr(p.polwithcheck,p.polrelid)
 FROM pg_catalog.pg_policy p JOIN pg_catalog.pg_class c ON c.oid=p.polrelid
 JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
 AND c.relname IN ('provider_connections','provider_connection_events','provider_data_transmission_authorizations') ORDER BY p.polname""")


_CONNECTION_COLUMNS = (
    "id", "organization_id", "provider_id", "authorization_type", "status",
    "validation_status", "credential_version", "secret_handle", "display_label",
    "created_by_user_id", "created_at", "updated_at", "last_validated_at", "revoked_at",
)
_EVENT_COLUMNS = (
    "id", "organization_id", "connection_id", "credential_version", "actor_user_id",
    "operation", "result_category", "request_id", "created_at",
)
_TRANSMISSION_COLUMNS = (
    "id", "organization_id", "connection_id", "provider_id", "authorization_version",
    "allow_input_count", "allow_responses_execution", "policy_version", "created_by_user_id",
    "revoked_by_user_id", "revoked_at", "created_at", "updated_at",
)
_TRANSMISSION_INSERT = {"id", "organization_id", "connection_id", "provider_id",
                        "authorization_version", "allow_input_count", "allow_responses_execution",
                        "policy_version", "created_by_user_id"}
_CONNECTION_SELECT = set(_CONNECTION_COLUMNS)
_CONNECTION_INSERT = set(_CONNECTION_COLUMNS) - {"created_at", "updated_at"}
_CONNECTION_UPDATE = {"status", "validation_status", "credential_version", "display_label",
                      "updated_at", "last_validated_at", "revoked_at"}
_EVENT_INSERT = set(_EVENT_COLUMNS) - {"created_at"}


async def validate_provider_connection_catalog(connection):
    try:
        relations = (await connection.execute(_RELATIONS)).all()
        if relations != [
            ("provider_connection_events", "postgres", "r", True, True),
            ("provider_connections", "postgres", "r", True, True),
            ("provider_data_transmission_authorizations", "postgres", "r", True, True),
        ]:
            raise ValueError()
        columns = (await connection.execute(_COLUMNS)).all()
        if tuple(name for table, name, _, _ in columns if table == "provider_connections") != _CONNECTION_COLUMNS:
            raise ValueError()
        if tuple(name for table, name, _, _ in columns if table == "provider_connection_events") != _EVENT_COLUMNS:
            raise ValueError()
        if tuple(name for table, name, _, _ in columns if table == "provider_data_transmission_authorizations") != _TRANSMISSION_COLUMNS:
            raise ValueError()
        transmission_types = {name: sql_type for table, name, sql_type, _ in columns
                              if table == "provider_data_transmission_authorizations"}
        if transmission_types != {
            "id": "uuid", "organization_id": "uuid", "connection_id": "uuid",
            "provider_id": "character varying(32)", "authorization_version": "integer",
            "allow_input_count": "boolean", "allow_responses_execution": "boolean",
            "policy_version": "character varying(64)", "created_by_user_id": "uuid",
            "revoked_by_user_id": "uuid", "revoked_at": "timestamp with time zone",
            "created_at": "timestamp with time zone", "updated_at": "timestamp with time zone",
        }:
            raise ValueError()
        # Exact allowlists make raw secrets, hashes, external resource names and
        # provider payload columns impossible to silently add.
        if any(not not_null for _, _, _, not_null in columns):
            nullable = {("provider_connections", name) for name in
                        ("display_label", "last_validated_at", "revoked_at")} | {
                        ("provider_data_transmission_authorizations", name)
                        for name in ("revoked_by_user_id", "revoked_at")}
            if any(not not_null and (table, name) not in nullable for table, name, _, not_null in columns):
                raise ValueError()
        policies = (await connection.execute(_POLICIES)).all()
        if {row[1] for row in policies} != {
            "jous_provider_connections_select", "jous_provider_connections_insert",
            "jous_provider_connections_update", "jous_provider_connection_events_insert",
            "jous_provider_transmission_select", "jous_provider_transmission_insert",
            "jous_provider_transmission_revoke",
            "jous_provider_connections_processor_select",
            "jous_provider_transmission_processor_select",
        }:
            raise ValueError()
        for table, name, command, permissive, roles, using, check in policies:
            processor_policy = name in {"jous_provider_connections_processor_select",
                                        "jous_provider_transmission_processor_select"}
            if not permissive or roles != (["jous_economic_processor"] if processor_policy else ["jous_runtime"]):
                raise ValueError()
            expression = (using or "") + " " + (check or "")
            compact = expression.replace("::text", "").replace(" ", "")
            if processor_policy:
                if command != "r" or not using or check is not None or "current_setting('jous.organization_id'" not in compact:
                    raise ValueError()
            elif "jous.organization_id" not in compact:
                raise ValueError()
            if name == "jous_provider_connections_select" and (command != "r" or not using or check is not None):
                raise ValueError()
            if name == "jous_provider_connections_insert" and (command != "a" or using is not None or not check or "role='owner'" not in compact):
                raise ValueError()
            if name == "jous_provider_connections_update" and (command != "w" or not using or not check or compact.count("role='owner'") < 2):
                raise ValueError()
            if name == "jous_provider_connection_events_insert" and (command != "a" or using is not None or not check or "role='owner'" not in compact):
                raise ValueError()
            if name == "jous_provider_transmission_select" and (command != "r" or not using or check is not None):
                raise ValueError()
            if name == "jous_provider_transmission_insert" and (command != "a" or using is not None or not check or "role='owner'" not in compact or "provider_connections" not in compact):
                raise ValueError()
            if name == "jous_provider_transmission_revoke" and (command != "w" or not using or not check or "role='owner'" not in compact or "revoked_at" not in compact):
                raise ValueError()

        privileges = (await connection.execute(text("""SELECT c.relname::text,a.attname::text,
          r.name::text,p.priv::text,pg_catalog.has_column_privilege(r.name,c.oid,a.attnum,p.priv),
          pg_catalog.has_table_privilege(r.name,c.oid,p.priv)
          FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
          JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
          CROSS JOIN (VALUES ('jous_runtime'),('jous_security_reader'),('jous_economic_processor'),
            ('anon'),('authenticated'),('service_role')) r(name)
          CROSS JOIN (VALUES ('SELECT'),('INSERT'),('UPDATE'),('REFERENCES')) p(priv)
          WHERE n.nspname='public' AND c.relname IN ('provider_connections','provider_connection_events','provider_data_transmission_authorizations')
            AND a.attnum>0 AND NOT a.attisdropped"""))).all()
        if len(privileges) != (len(_CONNECTION_COLUMNS) + len(_EVENT_COLUMNS) + len(_TRANSMISSION_COLUMNS)) * 6 * 4:
            raise ValueError()
        for table, column, role, privilege, column_grant, table_grant in privileges:
            if role == "jous_economic_processor":
                allowed_processor_select = (
                    table == "provider_connections" and column in
                    {"id", "organization_id", "provider_id", "authorization_type", "status", "credential_version"}
                ) or (
                    table == "provider_data_transmission_authorizations" and column in
                    {"id", "organization_id", "connection_id", "provider_id", "authorization_version",
                     "allow_input_count", "allow_responses_execution", "policy_version", "revoked_at"}
                )
                if column_grant is not (privilege == "SELECT" and allowed_processor_select) or table_grant:
                    raise ValueError()
                continue
            if role != "jous_runtime":
                if column_grant or table_grant:
                    raise ValueError()
                continue
            expected_select = table == "provider_connections" and column in _CONNECTION_SELECT
            expected_insert = ((table == "provider_connections" and column in _CONNECTION_INSERT) or
                               (table == "provider_connection_events" and column in _EVENT_INSERT))
            expected_update = table == "provider_connections" and column in _CONNECTION_UPDATE
            expected_select = expected_select or (table == "provider_data_transmission_authorizations" and column in _TRANSMISSION_COLUMNS)
            expected_insert = expected_insert or (table == "provider_data_transmission_authorizations" and column in _TRANSMISSION_INSERT)
            expected_update = expected_update or (table == "provider_data_transmission_authorizations" and column in {"revoked_by_user_id", "revoked_at", "updated_at"})
            expected_column = {"SELECT": expected_select, "INSERT": expected_insert,
                               "UPDATE": expected_update, "REFERENCES": False}[privilege]
            if column_grant is not expected_column or table_grant:
                raise ValueError()
        unsafe_acl = await connection.scalar(text("""SELECT EXISTS (
          SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace,
          LATERAL pg_catalog.aclexplode(COALESCE(c.relacl,pg_catalog.acldefault('r',c.relowner))) a
          WHERE n.nspname='public' AND c.relname IN ('provider_connections','provider_connection_events','provider_data_transmission_authorizations')
          AND a.grantee NOT IN (c.relowner,(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='jous_runtime'),
            (SELECT oid FROM pg_catalog.pg_roles WHERE rolname='jous_economic_processor')))
          OR EXISTS (SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
          JOIN pg_catalog.pg_attribute x ON x.attrelid=c.oid,
          LATERAL pg_catalog.aclexplode(x.attacl) a WHERE n.nspname='public'
          AND c.relname IN ('provider_connections','provider_connection_events','provider_data_transmission_authorizations') AND
          (a.is_grantable OR a.grantee NOT IN (c.relowner,(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='jous_runtime'),
            (SELECT oid FROM pg_catalog.pg_roles WHERE rolname='jous_economic_processor'))))"""))
        if unsafe_acl is not False:
            raise ValueError()
    except Exception:
        raise DatabaseUnavailable("Provider connection database safety check failed") from None


async def validate_current_provider_connection_runtime(connection, *, stage_observer=None):
    try:
        revisions = (await connection.execute(text(
            "SELECT version_num::text FROM public.alembic_version ORDER BY version_num"))).scalars().all()
        if revisions != [REVISION]:
            raise ValueError()
        result = await validate_economic_usage_event_runtime(
            connection, stage_observer=stage_observer, expected_revision=REVISION,
            provider_connections=True)
        from .economic_ledger_validation import validate_economic_ledger_catalog
        await validate_economic_ledger_catalog(connection)
        await validate_provider_connection_catalog(connection)
        return result
    except Exception:
        raise DatabaseUnavailable("Provider connection database revision is not supported") from None
