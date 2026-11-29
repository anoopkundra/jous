"""Grant the economic processor cached-input quantity access."""
from alembic import op


revision = "0017_processor_cached_input_acl"
down_revision = "0016_customer_direct_pricing"
branch_labels = None
depends_on = None


_PRIOR_COLUMNS = (
    "usage_event_id", "organization_id", "project_id", "actor_user_id", "task_id",
    "dispatch_claim_id", "execution_id", "supplier_id", "input_tokens", "output_tokens",
    "route_decision_id", "usage_status", "evidence_sha256", "observed_at",
)
_UPGRADE_COLUMNS = _PRIOR_COLUMNS + ("cached_input_tokens",)
_COLUMN_NAMES = "ARRAY[" + ",".join(f"'{name}'" for name in _UPGRADE_COLUMNS) + "]::text[]"
_PRIOR_COLUMN_NAMES = "ARRAY[" + ",".join(f"'{name}'" for name in _PRIOR_COLUMNS) + "]::text[]"


def _preflight(expected_revision: str, *, cached_input_allowed: bool) -> str:
    names = _COLUMN_NAMES if cached_input_allowed else _PRIOR_COLUMN_NAMES
    return f"""DO $preflight$
DECLARE processor_oid oid;
DECLARE postgres_oid oid;
BEGIN
  IF current_user <> 'postgres' OR
     (SELECT count(*) FROM public.alembic_version) <> 1 OR
     (SELECT max(version_num) FROM public.alembic_version) <> '{expected_revision}' THEN
    RAISE EXCEPTION 'Unexpected cached-input ACL migration state';
  END IF;
  SELECT oid INTO processor_oid FROM pg_catalog.pg_roles
    WHERE rolname='jous_economic_processor';
  SELECT oid INTO postgres_oid FROM pg_catalog.pg_roles WHERE rolname='postgres';
  IF processor_oid IS NULL OR EXISTS (
      SELECT 1 FROM pg_catalog.pg_roles r WHERE r.oid=processor_oid AND
       (NOT r.rolcanlogin OR r.rolsuper OR r.rolbypassrls OR r.rolcreatedb OR
        r.rolcreaterole OR r.rolreplication OR r.rolinherit)) OR
     EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m
        WHERE m.member=processor_oid OR
          (m.roleid=processor_oid AND
           (m.member<>postgres_oid OR m.inherit_option OR m.set_option))) THEN
    RAISE EXCEPTION 'Economic processor role contract is unsafe';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c
      JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
      JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
      WHERE n.nspname='public' AND c.relname='usage_events'
        AND a.attname='cached_input_tokens' AND a.attnum>0 AND NOT a.attisdropped) THEN
    RAISE EXCEPTION 'Cached input usage column is missing';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_class c
      JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace,
      LATERAL pg_catalog.aclexplode(COALESCE(c.relacl,pg_catalog.acldefault('r',c.relowner))) acl
      WHERE n.nspname='public' AND c.relname='usage_events'
        AND acl.grantee<>c.relowner) OR
     EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
      JOIN pg_catalog.pg_class c ON c.oid=a.attrelid
      JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relname='usage_events'
        AND a.attnum>0 AND NOT a.attisdropped AND
        (pg_catalog.has_column_privilege(processor_oid,c.oid,a.attnum,'SELECT')
           IS DISTINCT FROM (a.attname=ANY({names})) OR
         pg_catalog.has_column_privilege(processor_oid,c.oid,a.attnum,'INSERT,UPDATE,REFERENCES'))) THEN
    RAISE EXCEPTION 'Economic processor usage-event ACL differs from expected state';
  END IF;
  IF pg_catalog.has_table_privilege(processor_oid,'public.usage_events','SELECT') OR
     pg_catalog.has_table_privilege(processor_oid,'public.usage_events','INSERT') OR
     pg_catalog.has_table_privilege(processor_oid,'public.usage_events','UPDATE') OR
     pg_catalog.has_table_privilege(processor_oid,'public.usage_events','DELETE') OR
     pg_catalog.has_table_privilege(processor_oid,'public.usage_events','TRUNCATE') OR
     pg_catalog.has_table_privilege(processor_oid,'public.usage_events','REFERENCES') OR
     pg_catalog.has_table_privilege(processor_oid,'public.usage_events','TRIGGER') THEN
    RAISE EXCEPTION 'Economic processor has unexpected relation-level usage-event privileges';
  END IF;
END $preflight$"""


UPGRADE_SQL = (
    "SET LOCAL search_path = pg_catalog",
    "SET LOCAL lock_timeout = '3s'",
    "SET LOCAL statement_timeout = '15s'",
    _preflight("0016_customer_direct_pricing", cached_input_allowed=False),
    "GRANT SELECT (cached_input_tokens) ON public.usage_events TO jous_economic_processor",
    _preflight("0016_customer_direct_pricing", cached_input_allowed=True),
)

DOWNGRADE_SQL = (
    "SET LOCAL search_path = pg_catalog",
    "SET LOCAL lock_timeout = '3s'",
    "SET LOCAL statement_timeout = '15s'",
    _preflight("0017_processor_cached_input_acl", cached_input_allowed=True),
    "REVOKE SELECT (cached_input_tokens) ON public.usage_events FROM jous_economic_processor",
    _preflight("0017_processor_cached_input_acl", cached_input_allowed=False),
)


def upgrade():
    for statement in UPGRADE_SQL:
        op.execute(statement)


def downgrade():
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
