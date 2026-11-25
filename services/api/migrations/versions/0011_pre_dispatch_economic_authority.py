"""Permit claim-scoped economic processor access before supplier dispatch."""
from alembic import op


revision = "0011_pre_dispatch_auth"
down_revision = "0010_reconciliation_evidence"
branch_labels = None
depends_on = None


_CLAIM = """CASE
  WHEN pg_catalog.length(pg_catalog.current_setting('jous.dispatch_claim_id', true))=36
   AND pg_catalog.current_setting('jous.dispatch_claim_id', true) OPERATOR(pg_catalog.~)
       '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
  THEN CAST(pg_catalog.current_setting('jous.dispatch_claim_id', true) AS pg_catalog.uuid)
  ELSE NULL
END"""

_PRECONDITION = r"""DO $preflight$
BEGIN
  IF current_user <> 'postgres' THEN
    RAISE EXCEPTION 'Migration owner must be postgres';
  END IF;
  IF (SELECT count(*) FROM public.alembic_version) <> 1 OR
     (SELECT max(version_num) FROM public.alembic_version) <> '0010_reconciliation_evidence' THEN
    RAISE EXCEPTION 'Expected migration revision 0010_reconciliation_evidence';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='jous_economic_processor') OR
     NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='jous_runtime') THEN
    RAISE EXCEPTION 'Required Jous roles are missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c
      JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relname='tasks' AND c.relrowsecurity AND c.relforcerowsecurity) OR
     NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c
      JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relname='route_decisions' AND c.relrowsecurity AND c.relforcerowsecurity) THEN
    RAISE EXCEPTION 'Expected FORCE RLS on task and route decision tables';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_policies
      WHERE schemaname='public' AND tablename IN ('tasks','route_decisions') AND
       policyname IN ('jous_tasks_economic_processor_dispatch_claim_select',
                      'jous_route_decisions_pre_dispatch_economic_select')) THEN
    RAISE EXCEPTION 'Pre-dispatch economic authority policy already exists';
  END IF;
  IF pg_catalog.has_table_privilege('jous_economic_processor','public.tasks','SELECT') OR
     EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
       WHERE a.attrelid='public.tasks'::regclass AND a.attnum>0 AND NOT a.attisdropped
         AND a.attname IN ('id','organization_id','project_id','actor_user_id',
                           'dispatch_claim_id','dispatch_deadline_at')
         AND pg_catalog.has_column_privilege('jous_economic_processor',a.attrelid,a.attnum,'SELECT')) THEN
    RAISE EXCEPTION 'Unexpected pre-existing processor task read authority';
  END IF;
END
$preflight$"""

_TASK_SELECT = """CREATE POLICY jous_tasks_economic_processor_dispatch_claim_select
ON public.tasks AS PERMISSIVE FOR SELECT TO jous_economic_processor
USING (dispatch_claim_id = (__CLAIM__) AND dispatch_deadline_at > pg_catalog.statement_timestamp())""".replace(
    "__CLAIM__", _CLAIM
)

_DECISION_SELECT = """CREATE POLICY jous_route_decisions_pre_dispatch_economic_select
ON public.route_decisions AS PERMISSIVE FOR SELECT TO jous_economic_processor
USING (
  dispatch_claim_id = ({claim}) AND
  funding_authority_id IS NOT NULL AND funding_authority_version IS NOT NULL AND
  funding_authority_digest IS NOT NULL AND
  EXISTS (
    SELECT 1 FROM public.tasks t
    WHERE t.id=route_decisions.task_id
      AND t.organization_id=route_decisions.organization_id
      AND t.project_id=route_decisions.project_id
      AND t.actor_user_id=route_decisions.actor_user_id
      AND t.dispatch_claim_id=route_decisions.dispatch_claim_id
      AND t.dispatch_deadline_at > pg_catalog.statement_timestamp()
  ) AND EXISTS (
    SELECT 1 FROM public.supplier_funding_authorities a
    WHERE a.funding_authority_id=route_decisions.funding_authority_id
      AND a.authority_version=route_decisions.funding_authority_version
      AND a.authority_digest=route_decisions.funding_authority_digest
      AND a.route_id=route_decisions.selected_route_id
      AND a.route_version=route_decisions.selected_route_version
      AND (a.scope='JOUS_GLOBAL' OR
           (a.scope='ORGANIZATION' AND a.organization_id=route_decisions.organization_id))
  )
)""".replace("{claim}", _CLAIM)


def upgrade():
    op.execute("SET LOCAL search_path = pg_catalog")
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '20s'")
    op.execute(_PRECONDITION)
    op.execute(
        "GRANT SELECT (id,organization_id,project_id,actor_user_id,dispatch_claim_id,dispatch_deadline_at) "
        "ON public.tasks TO jous_economic_processor"
    )
    op.execute(_TASK_SELECT)
    op.execute(_DECISION_SELECT)


def downgrade():
    op.execute("SET LOCAL search_path = pg_catalog")
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '20s'")
    op.execute(
        "DROP POLICY jous_route_decisions_pre_dispatch_economic_select ON public.route_decisions"
    )
    op.execute(
        "DROP POLICY jous_tasks_economic_processor_dispatch_claim_select ON public.tasks"
    )
    op.execute(
        "REVOKE SELECT (id,organization_id,project_id,actor_user_id,dispatch_claim_id,dispatch_deadline_at) "
        "ON public.tasks FROM jous_economic_processor"
    )
