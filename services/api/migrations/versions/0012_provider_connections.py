"""Add organization-scoped provider connection lifecycle metadata."""
from alembic import op


revision = "0012_provider_connections"
down_revision = "0011_pre_dispatch_auth"
branch_labels = None
depends_on = None


ORG = """CASE
 WHEN pg_catalog.length(pg_catalog.current_setting('jous.organization_id',true))=36 AND
 pg_catalog.current_setting('jous.organization_id',true) OPERATOR(pg_catalog.~)
 '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
 THEN CAST(pg_catalog.current_setting('jous.organization_id',true) AS pg_catalog.uuid)
 ELSE NULL END"""
USER = """CASE
 WHEN pg_catalog.length(pg_catalog.current_setting('jous.user_id',true))=36 AND
 pg_catalog.current_setting('jous.user_id',true) OPERATOR(pg_catalog.~)
 '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
 THEN CAST(pg_catalog.current_setting('jous.user_id',true) AS pg_catalog.uuid)
 ELSE NULL END"""


UPGRADE_SQL = (
    "SET LOCAL search_path = pg_catalog",
    "SET LOCAL lock_timeout = '3s'",
    "SET LOCAL statement_timeout = '20s'",
    r"""DO $preflight$
BEGIN
 IF current_user <> 'postgres' THEN RAISE EXCEPTION 'Migration owner must be postgres'; END IF;
 IF (SELECT count(*) FROM public.alembic_version)=1 AND
    (SELECT max(version_num) FROM public.alembic_version)='0011_pre_dispatch_auth' THEN
   NULL;
 ELSE RAISE EXCEPTION 'Expected migration revision 0011_pre_dispatch_auth'; END IF;
 IF (SELECT count(*) FROM pg_catalog.pg_roles WHERE rolname IN
   ('postgres','jous_runtime','jous_security_reader','jous_economic_processor','anon','authenticated','service_role')) <> 7
 THEN RAISE EXCEPTION 'Required Jous roles are missing'; END IF;
 IF pg_catalog.pg_has_role('jous_runtime','jous_economic_processor','MEMBER') OR
    pg_catalog.pg_has_role('jous_economic_processor','jous_runtime','MEMBER') THEN
   RAISE EXCEPTION 'Unexpected runtime/processor role membership'; END IF;
 IF EXISTS (SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
   WHERE n.nspname='public' AND c.relname IN ('provider_connections','provider_connection_events')) THEN
   RAISE EXCEPTION 'Provider connection objects already exist'; END IF;
END $preflight$""",
    r"""CREATE TABLE public.provider_connections (
      id uuid NOT NULL,
      organization_id uuid NOT NULL,
      provider_id varchar(32) NOT NULL,
      authorization_type varchar(32) NOT NULL,
      status varchar(24) NOT NULL DEFAULT 'ACTIVE',
      validation_status varchar(24) NOT NULL DEFAULT 'NOT_VALIDATED',
      credential_version integer NOT NULL,
      secret_handle uuid NOT NULL,
      display_label varchar(120),
      created_by_user_id uuid NOT NULL,
      created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
      updated_at timestamptz NOT NULL DEFAULT statement_timestamp(),
      last_validated_at timestamptz,
      revoked_at timestamptz,
      CONSTRAINT pk_provider_connections PRIMARY KEY (id),
      CONSTRAINT uq_provider_connections_org_id UNIQUE (organization_id,id),
      CONSTRAINT uq_provider_connections_secret_handle UNIQUE (secret_handle),
      CONSTRAINT fk_provider_connections_organization FOREIGN KEY (organization_id)
        REFERENCES public.organizations(id) ON DELETE RESTRICT ON UPDATE RESTRICT NOT DEFERRABLE,
      CONSTRAINT fk_provider_connections_creator FOREIGN KEY (created_by_user_id)
        REFERENCES public.users(id) ON DELETE RESTRICT ON UPDATE RESTRICT NOT DEFERRABLE,
      CONSTRAINT ck_provider_connections_provider_registered CHECK (provider_id IN ('openai')),
      CONSTRAINT ck_provider_connections_authorization_type_registered CHECK
        (authorization_type IN ('API_KEY','SERVICE_ACCOUNT','OAUTH','DELEGATED_AUTHORIZATION',
         'DELEGATED_BILLING','CLOUD_IAM','WORKLOAD_IDENTITY')),
      CONSTRAINT ck_provider_connections_lifecycle_status CHECK (status IN ('ACTIVE','INVALID','REVOKED')),
      CONSTRAINT ck_provider_connections_validation_status CHECK
        (validation_status IN ('NOT_VALIDATED','VALIDATION_FAILED')),
      CONSTRAINT ck_provider_connections_credential_version CHECK (credential_version >= 1),
      CONSTRAINT ck_provider_connections_display_label CHECK
        (display_label IS NULL OR (length(btrim(display_label)) BETWEEN 1 AND 120 AND display_label !~ '[[:cntrl:]]')),
      CONSTRAINT ck_provider_connections_revocation_timestamp CHECK
        ((status='REVOKED') = (revoked_at IS NOT NULL))
    )""",
    "CREATE INDEX ix_provider_connections_org_provider_status ON public.provider_connections (organization_id,provider_id,status)",
    r"""CREATE TABLE public.provider_connection_events (
      id uuid NOT NULL,
      organization_id uuid NOT NULL,
      connection_id uuid NOT NULL,
      credential_version integer NOT NULL,
      actor_user_id uuid NOT NULL,
      operation varchar(16) NOT NULL,
      result_category varchar(32) NOT NULL,
      request_id varchar(64) NOT NULL,
      created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
      CONSTRAINT pk_provider_connection_events PRIMARY KEY (id),
      CONSTRAINT fk_provider_connection_events_binding FOREIGN KEY (organization_id,connection_id)
        REFERENCES public.provider_connections(organization_id,id) ON DELETE RESTRICT ON UPDATE RESTRICT NOT DEFERRABLE,
      CONSTRAINT fk_provider_connection_events_actor FOREIGN KEY (actor_user_id)
        REFERENCES public.users(id) ON DELETE RESTRICT ON UPDATE RESTRICT NOT DEFERRABLE,
      CONSTRAINT ck_provider_connection_events_version CHECK (credential_version >= 1),
      CONSTRAINT ck_provider_connection_events_operation CHECK (operation IN ('CONNECT','ROTATE','REVOKE')),
      CONSTRAINT ck_provider_connection_events_result CHECK (result_category IN ('SUCCEEDED','AUTHORITY_CLEANUP_PENDING')),
      CONSTRAINT ck_provider_connection_events_request_id CHECK (length(btrim(request_id)) BETWEEN 1 AND 64)
    )""",
    "CREATE INDEX ix_provider_connection_events_org_connection_created ON public.provider_connection_events (organization_id,connection_id,created_at)",
    "ALTER TABLE public.provider_connections ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.provider_connections FORCE ROW LEVEL SECURITY",
    "ALTER TABLE public.provider_connection_events ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.provider_connection_events FORCE ROW LEVEL SECURITY",
    f"""CREATE POLICY jous_provider_connections_select ON public.provider_connections
       AS PERMISSIVE FOR SELECT TO jous_runtime USING (
       organization_id=({ORG}) AND jous_security.organization_is_active(organization_id) AND
       EXISTS (SELECT 1 FROM public.users u WHERE u.id=({USER}) AND u.status='active') AND
       EXISTS (SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=provider_connections.organization_id
         AND m.user_id=({USER}) AND m.status='active' AND m.role IN ('owner','member')))""",
    f"""CREATE POLICY jous_provider_connections_insert ON public.provider_connections
       AS PERMISSIVE FOR INSERT TO jous_runtime WITH CHECK (
       organization_id=({ORG}) AND created_by_user_id=({USER}) AND
       jous_security.organization_is_active(organization_id) AND
       EXISTS (SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=provider_connections.organization_id
         AND m.user_id=({USER}) AND m.status='active' AND m.role='owner'))""",
    f"""CREATE POLICY jous_provider_connections_update ON public.provider_connections
       AS PERMISSIVE FOR UPDATE TO jous_runtime USING (
       organization_id=({ORG}) AND jous_security.organization_is_active(organization_id) AND
       EXISTS (SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=provider_connections.organization_id
         AND m.user_id=({USER}) AND m.status='active' AND m.role='owner')) WITH CHECK (
       organization_id=({ORG}) AND jous_security.organization_is_active(organization_id) AND
       EXISTS (SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=provider_connections.organization_id
         AND m.user_id=({USER}) AND m.status='active' AND m.role='owner'))""",
    f"""CREATE POLICY jous_provider_connection_events_insert ON public.provider_connection_events
       AS PERMISSIVE FOR INSERT TO jous_runtime WITH CHECK (
       organization_id=({ORG}) AND actor_user_id=({USER}) AND
       EXISTS (SELECT 1 FROM public.provider_connections c WHERE c.id=provider_connection_events.connection_id
         AND c.organization_id=provider_connection_events.organization_id) AND
       EXISTS (SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=provider_connection_events.organization_id
         AND m.user_id=({USER}) AND m.status='active' AND m.role='owner'))""",
    "REVOKE ALL ON TABLE public.provider_connections,public.provider_connection_events FROM PUBLIC,anon,authenticated,service_role,jous_economic_processor,jous_security_reader",
    "REVOKE ALL ON TABLE public.provider_connections,public.provider_connection_events FROM jous_runtime",
    "GRANT SELECT (id,organization_id,provider_id,authorization_type,status,validation_status,credential_version,secret_handle,display_label,created_by_user_id,created_at,updated_at,last_validated_at,revoked_at) ON public.provider_connections TO jous_runtime",
    "GRANT INSERT (id,organization_id,provider_id,authorization_type,status,validation_status,credential_version,secret_handle,display_label,created_by_user_id,last_validated_at,revoked_at) ON public.provider_connections TO jous_runtime",
    "GRANT UPDATE (status,validation_status,credential_version,display_label,updated_at,last_validated_at,revoked_at) ON public.provider_connections TO jous_runtime",
    "GRANT INSERT (id,organization_id,connection_id,credential_version,actor_user_id,operation,result_category,request_id) ON public.provider_connection_events TO jous_runtime",
)


def upgrade():
    for statement in UPGRADE_SQL:
        op.execute(statement)


def downgrade():
    op.execute("SET LOCAL search_path = pg_catalog")
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '20s'")
    op.execute("DROP TABLE public.provider_connection_events")
    op.execute("DROP TABLE public.provider_connections")
