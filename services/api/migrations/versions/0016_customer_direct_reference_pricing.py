"""Add exact OpenAI reference pricing and processor-safe authorization reads."""
from alembic import op

revision = "0016_customer_direct_pricing"
down_revision = "0015_openai_data_transmission"
branch_labels = None
depends_on = None

_ORG = """CASE WHEN pg_catalog.length(pg_catalog.current_setting('jous.organization_id',true))=36 AND
 pg_catalog.current_setting('jous.organization_id',true) OPERATOR(pg_catalog.~)
 '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
 THEN CAST(pg_catalog.current_setting('jous.organization_id',true) AS pg_catalog.uuid) ELSE NULL END"""

UPGRADE_SQL = (
    "SET LOCAL search_path = pg_catalog",
    "SET LOCAL lock_timeout = '3s'",
    "SET LOCAL statement_timeout = '20s'",
    r"""DO $preflight$ BEGIN
      IF current_user <> 'postgres' OR (SELECT count(*) FROM public.alembic_version) <> 1 OR
         (SELECT max(version_num) FROM public.alembic_version) <> '0015_openai_data_transmission' THEN
        RAISE EXCEPTION 'Expected 0015_openai_data_transmission migration state';
      END IF;
      IF EXISTS (SELECT 1 FROM pg_catalog.pg_attribute WHERE attrelid='public.route_pricing_versions'::regclass
          AND attname='cached_input_price_per_1m' AND NOT attisdropped) OR
         EXISTS (SELECT 1 FROM pg_catalog.pg_policy WHERE polname IN
          ('jous_provider_connections_processor_select','jous_provider_transmission_processor_select')) THEN
        RAISE EXCEPTION 'Customer-direct pricing objects already exist';
      END IF;
    END $preflight$""",
    "ALTER TABLE public.route_pricing_versions ADD COLUMN cached_input_price_per_1m numeric(20,12)",
    "ALTER TABLE public.route_pricing_versions DROP CONSTRAINT ck_route_pricing_billing",
    "ALTER TABLE public.route_pricing_versions ADD CONSTRAINT ck_route_pricing_billing CHECK (billing_basis IN ('input_output_tokens_plus_request_fees_v1','openai_input_cached_output_reference_v1'))",
    "ALTER TABLE public.route_pricing_versions ADD CONSTRAINT ck_route_pricing_cached_reference CHECK ((billing_basis='input_output_tokens_plus_request_fees_v1' AND cached_input_price_per_1m IS NULL) OR (billing_basis='openai_input_cached_output_reference_v1' AND route_id='openai.gpt-6-2-sol.customer-direct.v1' AND route_version=1 AND currency='USD' AND source_type='provider_published' AND cached_input_price_per_1m IS NOT NULL AND cached_input_price_per_1m>=0 AND input_price_per_1m=2.000000000000 AND cached_input_price_per_1m=0.100000000000 AND output_price_per_1m=10.000000000000 AND NOT provider_fee_applicable AND NOT gateway_fee_applicable AND fee_basis_verified))",
    "GRANT SELECT (cached_input_price_per_1m) ON public.route_pricing_versions TO jous_runtime,jous_economic_processor",
    f"CREATE POLICY jous_provider_connections_processor_select ON public.provider_connections AS PERMISSIVE FOR SELECT TO jous_economic_processor USING (organization_id=({_ORG}))",
    f"CREATE POLICY jous_provider_transmission_processor_select ON public.provider_data_transmission_authorizations AS PERMISSIVE FOR SELECT TO jous_economic_processor USING (organization_id=({_ORG}))",
    "GRANT SELECT (id,organization_id,provider_id,authorization_type,status,credential_version) ON public.provider_connections TO jous_economic_processor",
    "GRANT SELECT (id,organization_id,connection_id,provider_id,authorization_version,allow_input_count,allow_responses_execution,policy_version,revoked_at) ON public.provider_data_transmission_authorizations TO jous_economic_processor",
)

DOWNGRADE_SQL = (
    "SET LOCAL search_path = pg_catalog",
    "SET LOCAL lock_timeout = '3s'",
    "SET LOCAL statement_timeout = '20s'",
    "DROP POLICY jous_provider_connections_processor_select ON public.provider_connections",
    "DROP POLICY jous_provider_transmission_processor_select ON public.provider_data_transmission_authorizations",
    "REVOKE SELECT (id,organization_id,provider_id,authorization_type,status,credential_version) ON public.provider_connections FROM jous_economic_processor",
    "REVOKE SELECT (id,organization_id,connection_id,provider_id,authorization_version,allow_input_count,allow_responses_execution,policy_version,revoked_at) ON public.provider_data_transmission_authorizations FROM jous_economic_processor",
    "REVOKE SELECT (cached_input_price_per_1m) ON public.route_pricing_versions FROM jous_runtime,jous_economic_processor",
    "ALTER TABLE public.route_pricing_versions DROP CONSTRAINT ck_route_pricing_cached_reference",
    "ALTER TABLE public.route_pricing_versions DROP CONSTRAINT ck_route_pricing_billing",
    "ALTER TABLE public.route_pricing_versions ADD CONSTRAINT ck_route_pricing_billing CHECK (billing_basis='input_output_tokens_plus_request_fees_v1')",
    "ALTER TABLE public.route_pricing_versions DROP COLUMN cached_input_price_per_1m",
)


def upgrade():
    for statement in UPGRADE_SQL:
        op.execute(statement)


def downgrade():
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
