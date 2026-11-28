"""Persist purpose-scoped organization authorization for OpenAI task transmission."""
from alembic import op

revision = "0015_openai_data_transmission"
down_revision = "0014_openai_input_count"
branch_labels = None
depends_on = None

ORG = """CASE WHEN pg_catalog.length(pg_catalog.current_setting('jous.organization_id',true))=36 AND
 pg_catalog.current_setting('jous.organization_id',true) OPERATOR(pg_catalog.~)
 '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
 THEN CAST(pg_catalog.current_setting('jous.organization_id',true) AS pg_catalog.uuid) ELSE NULL END"""
USER = """CASE WHEN pg_catalog.length(pg_catalog.current_setting('jous.user_id',true))=36 AND
 pg_catalog.current_setting('jous.user_id',true) OPERATOR(pg_catalog.~)
 '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
 THEN CAST(pg_catalog.current_setting('jous.user_id',true) AS pg_catalog.uuid) ELSE NULL END"""

UPGRADE_SQL = (
    "SET LOCAL search_path = pg_catalog",
    "SET LOCAL lock_timeout = '3s'",
    "SET LOCAL statement_timeout = '20s'",
    r"""DO $preflight$ BEGIN
      IF current_user <> 'postgres' OR (SELECT count(*) FROM public.alembic_version) <> 1 OR
         (SELECT max(version_num) FROM public.alembic_version) <> '0014_openai_input_count' THEN
        RAISE EXCEPTION 'Expected 0014_openai_input_count migration state';
      END IF;
      IF (SELECT count(*) FROM pg_catalog.pg_roles WHERE rolname IN
          ('postgres','jous_runtime','jous_security_reader','jous_economic_processor','anon','authenticated','service_role')) <> 7 THEN
        RAISE EXCEPTION 'Required Jous roles are missing';
      END IF;
      IF pg_catalog.to_regclass('public.provider_data_transmission_authorizations') IS NOT NULL OR
         EXISTS (SELECT 1 FROM pg_catalog.pg_constraint WHERE conname='ck_tasks_openai_route_binding') THEN
        RAISE EXCEPTION 'OpenAI transmission objects already exist';
      END IF;
    END $preflight$""",
    r"""CREATE TABLE public.provider_data_transmission_authorizations (
      id uuid NOT NULL,
      organization_id uuid NOT NULL,
      connection_id uuid NOT NULL,
      provider_id varchar(32) NOT NULL,
      authorization_version integer NOT NULL,
      allow_input_count boolean NOT NULL DEFAULT false,
      allow_responses_execution boolean NOT NULL DEFAULT false,
      policy_version varchar(64) NOT NULL,
      created_by_user_id uuid NOT NULL,
      revoked_by_user_id uuid,
      revoked_at timestamptz,
      created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
      updated_at timestamptz NOT NULL DEFAULT statement_timestamp(),
      CONSTRAINT pk_provider_data_transmission_authorizations PRIMARY KEY (id),
      CONSTRAINT uq_provider_transmission_org_id UNIQUE (organization_id,id),
      CONSTRAINT uq_provider_transmission_connection_version UNIQUE (organization_id,connection_id,authorization_version),
      CONSTRAINT fk_provider_transmission_connection FOREIGN KEY (organization_id,connection_id)
        REFERENCES public.provider_connections(organization_id,id) ON DELETE RESTRICT ON UPDATE RESTRICT NOT DEFERRABLE,
      CONSTRAINT fk_provider_data_transmission_authorizations_created_by_user_id FOREIGN KEY (created_by_user_id)
        REFERENCES public.users(id) ON DELETE RESTRICT ON UPDATE RESTRICT NOT DEFERRABLE,
      CONSTRAINT fk_provider_data_transmission_authorizations_revoked_by_user_id FOREIGN KEY (revoked_by_user_id)
        REFERENCES public.users(id) ON DELETE RESTRICT ON UPDATE RESTRICT NOT DEFERRABLE,
      CONSTRAINT ck_provider_data_transmission_authorizations_provider_registered CHECK (provider_id='openai'),
      CONSTRAINT ck_provider_data_transmission_authorizations_version_positive CHECK (authorization_version>=1),
      CONSTRAINT ck_provider_data_transmission_authorizations_policy_registered CHECK (policy_version='jous.openai.data-transmission.v1'),
      CONSTRAINT ck_provider_data_transmission_authorizations_purpose_nonempty CHECK (allow_input_count OR allow_responses_execution),
      CONSTRAINT ck_provider_data_transmission_authorizations_revocation_pair CHECK ((revoked_at IS NULL)=(revoked_by_user_id IS NULL))
    )""",
    "CREATE INDEX ix_provider_transmission_org_connection ON public.provider_data_transmission_authorizations (organization_id,connection_id)",
    "ALTER TABLE public.provider_data_transmission_authorizations ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.provider_data_transmission_authorizations FORCE ROW LEVEL SECURITY",
    f"""CREATE POLICY jous_provider_transmission_select ON public.provider_data_transmission_authorizations
      AS PERMISSIVE FOR SELECT TO jous_runtime USING (
        organization_id=({ORG}) AND jous_security.organization_is_active(organization_id) AND
        EXISTS (SELECT 1 FROM public.users u WHERE u.id=({USER}) AND u.status='active') AND
        EXISTS (SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=provider_data_transmission_authorizations.organization_id
          AND m.user_id=({USER}) AND m.status='active' AND m.role IN ('owner','member')))""",
    f"""CREATE POLICY jous_provider_transmission_insert ON public.provider_data_transmission_authorizations
      AS PERMISSIVE FOR INSERT TO jous_runtime WITH CHECK (
        organization_id=({ORG}) AND created_by_user_id=({USER}) AND jous_security.organization_is_active(organization_id) AND
        EXISTS (SELECT 1 FROM public.users u WHERE u.id=({USER}) AND u.status='active') AND
        EXISTS (SELECT 1 FROM public.provider_connections c WHERE c.id=provider_data_transmission_authorizations.connection_id AND c.organization_id=provider_data_transmission_authorizations.organization_id AND c.provider_id='openai' AND c.authorization_type='API_KEY' AND c.status='ACTIVE') AND
        EXISTS (SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=provider_data_transmission_authorizations.organization_id
          AND m.user_id=({USER}) AND m.status='active' AND m.role='owner'))""",
    f"""CREATE POLICY jous_provider_transmission_revoke ON public.provider_data_transmission_authorizations
      AS PERMISSIVE FOR UPDATE TO jous_runtime USING (
        organization_id=({ORG}) AND jous_security.organization_is_active(organization_id) AND revoked_at IS NULL AND
        EXISTS (SELECT 1 FROM public.users u WHERE u.id=({USER}) AND u.status='active') AND
        EXISTS (SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=provider_data_transmission_authorizations.organization_id
          AND m.user_id=({USER}) AND m.status='active' AND m.role='owner')) WITH CHECK (
        organization_id=({ORG}) AND revoked_at IS NOT NULL AND revoked_by_user_id=({USER}) AND jous_security.organization_is_active(organization_id) AND
        EXISTS (SELECT 1 FROM public.users u WHERE u.id=({USER}) AND u.status='active') AND
        EXISTS (SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=provider_data_transmission_authorizations.organization_id
          AND m.user_id=({USER}) AND m.status='active' AND m.role='owner'))""",
    "REVOKE ALL ON TABLE public.provider_data_transmission_authorizations FROM PUBLIC,anon,authenticated,service_role,jous_economic_processor,jous_security_reader",
    "REVOKE ALL ON TABLE public.provider_data_transmission_authorizations FROM jous_runtime",
    "GRANT SELECT (id,organization_id,connection_id,provider_id,authorization_version,allow_input_count,allow_responses_execution,policy_version,created_by_user_id,revoked_by_user_id,revoked_at,created_at,updated_at) ON public.provider_data_transmission_authorizations TO jous_runtime",
    "GRANT INSERT (id,organization_id,connection_id,provider_id,authorization_version,allow_input_count,allow_responses_execution,policy_version,created_by_user_id) ON public.provider_data_transmission_authorizations TO jous_runtime",
    "GRANT UPDATE (revoked_by_user_id,revoked_at,updated_at) ON public.provider_data_transmission_authorizations TO jous_runtime",
    "ALTER TABLE public.tasks ADD CONSTRAINT ck_tasks_openai_route_binding CHECK (token_bound_method <> 'OPENAI_RESPONSES_INPUT_COUNT_V1' OR (token_bound_evidence ?& ARRAY['provider_id','authorization_type','provider_model_id','logical_capability','logical_model_id','route_id','route_version','request_format_id','transmission_authorization_id','transmission_authorization_version','transmission_policy_version','credential_version'] AND logical_model_id='jous.text.general.v1' AND underlying_provider='openai' AND token_bound_evidence->>'provider_id'='openai' AND token_bound_evidence->>'authorization_type'='API_KEY' AND token_bound_evidence->>'provider_model_id'='gpt-6.2-sol' AND token_bound_evidence->>'model_id'='gpt-6.2-sol' AND token_bound_evidence->>'logical_capability'='jous.text.general.v1' AND token_bound_evidence->>'logical_model_id'='jous.text.general.v1' AND token_bound_evidence->>'route_id'='openai.gpt-6-2-sol.customer-direct.v1' AND token_bound_evidence->>'route_version'='1' AND token_bound_evidence->>'request_format_id'='responses-system-user-text-v1' AND token_bound_evidence->>'transmission_policy_version'='jous.openai.data-transmission.v1' AND token_bound_evidence->>'credential_version' ~ '^[1-9][0-9]{0,8}$' AND token_bound_evidence->>'transmission_authorization_id' ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' AND token_bound_evidence->>'transmission_authorization_version' ~ '^[1-9][0-9]{0,8}$' AND token_bound_evidence->>'context_capacity'='32768' AND token_bound_evidence->>'output_allowance'='1024' AND CASE WHEN token_bound_evidence->>'provider_count' ~ '^(0|[1-9][0-9]{0,4})$' THEN (token_bound_evidence->>'provider_count')::numeric<=31744 ELSE false END)) NOT VALID",
)

def upgrade():
    for statement in UPGRADE_SQL:
        op.execute(statement)

def downgrade():
    for statement in (
        "SET LOCAL search_path = pg_catalog",
        "SET LOCAL lock_timeout = '3s'",
        "SET LOCAL statement_timeout = '20s'",
        "ALTER TABLE public.tasks DROP CONSTRAINT ck_tasks_openai_route_binding",
        "DROP TABLE public.provider_data_transmission_authorizations",
    ):
        op.execute(statement)
