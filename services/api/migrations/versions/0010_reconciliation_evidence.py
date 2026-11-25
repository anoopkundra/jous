"""Add immutable supplier evidence and reconciliation results."""
from alembic import op


revision = "0010_reconciliation_evidence"
down_revision = "0009_economic_ledger_core"
branch_labels = None
depends_on = None


UPGRADE_SQL = (
    "SET LOCAL search_path = pg_catalog",
    "SET LOCAL lock_timeout = '3s'",
    "SET LOCAL statement_timeout = '20s'",
    r"""DO $preflight$
BEGIN
  IF current_user <> 'postgres' THEN RAISE EXCEPTION 'Migration owner must be postgres'; END IF;
  IF (SELECT count(*) FROM public.alembic_version) <> 1 OR
     (SELECT max(version_num) FROM public.alembic_version) <> '0009_economic_ledger_core' THEN
    RAISE EXCEPTION 'Expected migration revision 0009_economic_ledger_core';
  END IF;
  IF (SELECT count(*) FROM pg_catalog.pg_roles WHERE rolname IN
      ('postgres','jous_runtime','jous_security_reader','jous_economic_processor',
       'anon','authenticated','service_role')) <> 7 THEN
    RAISE EXCEPTION 'Required reconciliation roles are missing';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles r
      WHERE r.rolname='jous_economic_processor' AND
       (NOT r.rolcanlogin OR r.rolsuper OR r.rolbypassrls OR r.rolcreatedb OR
        r.rolcreaterole OR r.rolreplication OR r.rolinherit)) OR
     EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m
      WHERE m.member=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='jous_economic_processor') OR
            (m.roleid=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='jous_economic_processor') AND
             (m.member<>(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='postgres') OR
              m.inherit_option OR m.set_option))) OR
     pg_catalog.pg_has_role('jous_runtime','jous_economic_processor','MEMBER') THEN
    RAISE EXCEPTION 'Economic processor role attributes or membership are unsafe';
  END IF;
  IF NOT pg_catalog.has_schema_privilege('jous_economic_processor','public','USAGE') THEN
    RAISE EXCEPTION 'Economic processor requires pre-provisioned public schema USAGE';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relname IN
       ('supplier_economic_evidence','economic_reconciliation_results',
        'prepare_economic_reconciliation_result','guard_reconciliation_append_only')) THEN
    RAISE EXCEPTION 'Reconciliation objects already exist';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_default_acl d
      CROSS JOIN LATERAL pg_catalog.aclexplode(d.defaclacl) a
      WHERE d.defaclrole=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='postgres')
        AND d.defaclobjtype='r' AND d.defaclnamespace IN
          (0,(SELECT oid FROM pg_catalog.pg_namespace WHERE nspname='public'))
        AND a.grantee IN (0,(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='anon'),
          (SELECT oid FROM pg_catalog.pg_roles WHERE rolname='authenticated'),
          (SELECT oid FROM pg_catalog.pg_roles WHERE rolname='service_role'))
        AND a.privilege_type IN ('SELECT','INSERT','UPDATE','DELETE','TRUNCATE',
                                 'REFERENCES','TRIGGER','MAINTAIN')) THEN
    RAISE EXCEPTION 'Unsafe global or public postgres table defaults require separate review';
  END IF;
END
$preflight$""",
    r"""CREATE TABLE public.supplier_economic_evidence (
      supplier_economic_evidence_id uuid NOT NULL,
      organization_id uuid NOT NULL,
      supplier_id varchar(255) NOT NULL,
      source_system varchar(128) NOT NULL,
      supplier_account_ref varchar(255) NOT NULL,
      external_record_id varchar(255),
      external_line_id varchar(255),
      external_version varchar(255),
      source_version_key varchar(255) NOT NULL,
      source_item_locator varchar(255),
      source_identity_key bytea NOT NULL,
      source_artifact_ref varchar(255),
      source_artifact_digest bytea,
      observed_at timestamptz,
      effective_at timestamptz,
      ingested_at timestamptz NOT NULL,
      currency char(3) NOT NULL,
      amount_component varchar(16) NOT NULL,
      reported_amount numeric(50,18) NOT NULL,
      canonical_evidence jsonb NOT NULL,
      canonical_digest bytea NOT NULL,
      ingestion_actor_id uuid,
      ingestion_channel varchar(24) NOT NULL,
      created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
      CONSTRAINT pk_supplier_economic_evidence PRIMARY KEY (supplier_economic_evidence_id),
      CONSTRAINT uq_supplier_economic_evidence_source_version UNIQUE
        (organization_id,supplier_id,source_system,supplier_account_ref,source_identity_key,source_version_key),
      CONSTRAINT uq_supplier_economic_evidence_tenant_identity UNIQUE
        (supplier_economic_evidence_id,organization_id,source_identity_key),
      CONSTRAINT fk_supplier_economic_evidence_organization FOREIGN KEY (organization_id)
        REFERENCES public.organizations(id) ON DELETE RESTRICT ON UPDATE RESTRICT NOT DEFERRABLE,
      CONSTRAINT fk_supplier_economic_evidence_actor FOREIGN KEY (ingestion_actor_id)
        REFERENCES public.users(id) ON DELETE RESTRICT ON UPDATE RESTRICT NOT DEFERRABLE,
      CONSTRAINT ck_supplier_economic_evidence_identity CHECK
        (length(btrim(supplier_id)) BETWEEN 1 AND 255 AND length(btrim(source_system)) BETWEEN 1 AND 128 AND
         length(btrim(supplier_account_ref)) BETWEEN 1 AND 255 AND
         (supplier_account_ref='__NO_ACCOUNT__' OR
          (supplier_account_ref !~* '^[a-z][a-z0-9+.-]*://' AND position('?' in supplier_account_ref)=0 AND
           position('#' in supplier_account_ref)=0)) AND
         ((external_record_id IS NOT NULL AND length(btrim(external_record_id))>0) OR
          (external_record_id IS NULL AND source_artifact_digest IS NOT NULL AND
           source_item_locator IS NOT NULL AND length(btrim(source_item_locator))>0)) AND
         (external_line_id IS NULL OR length(btrim(external_line_id))>0) AND
         (external_version IS NULL OR (length(btrim(external_version))>0 AND external_version<>'UNVERSIONED')) AND
         source_version_key=coalesce(external_version,'UNVERSIONED') AND
         (source_item_locator IS NULL OR length(btrim(source_item_locator))>0) AND
         (source_artifact_ref IS NULL OR (length(btrim(source_artifact_ref))>0 AND
          source_artifact_ref !~* '^[a-z][a-z0-9+.-]*://' AND position('?' in source_artifact_ref)=0 AND
          position('#' in source_artifact_ref)=0)) AND
         ((source_artifact_ref IS NULL AND source_artifact_digest IS NULL) OR
          (source_artifact_ref IS NOT NULL AND source_artifact_digest IS NOT NULL)) AND
         octet_length(source_identity_key)=32 AND
         source_identity_key=pg_catalog.sha256(pg_catalog.convert_to(pg_catalog.jsonb_build_object(
           'schema_version','jous.supplier-economic-identity.v1','organization_id',organization_id,
           'supplier_id',supplier_id,'source_system',source_system,'supplier_account_ref',supplier_account_ref,
           'locator',CASE WHEN external_record_id IS NOT NULL THEN
             pg_catalog.jsonb_build_object('external_record_id',external_record_id,'external_line_id',external_line_id)
             ELSE pg_catalog.jsonb_build_object('source_artifact_digest',pg_catalog.encode(source_artifact_digest,'hex'),
                                                'source_item_locator',source_item_locator) END)::text,'UTF8')) AND
         currency ~ '^[A-Z]{3}$' AND amount_component IN ('PROVIDER','GATEWAY','TOTAL') AND
         reported_amount>=0 AND
         (observed_at IS NULL OR pg_catalog.isfinite(observed_at)) AND
         (effective_at IS NULL OR pg_catalog.isfinite(effective_at)) AND
         pg_catalog.isfinite(ingested_at) AND pg_catalog.isfinite(created_at) AND
         ingestion_channel IN ('SUPPLIER_ADAPTER','TRUSTED_OPERATOR') AND
         ((ingestion_channel='TRUSTED_OPERATOR' AND ingestion_actor_id IS NOT NULL) OR
          ingestion_channel='SUPPLIER_ADAPTER') AND
         octet_length(canonical_digest)=32 AND
         canonical_digest=pg_catalog.sha256(pg_catalog.convert_to(canonical_evidence::text,'UTF8')) AND
         canonical_evidence=pg_catalog.jsonb_build_object(
           'schema_version','jous.supplier-economic-evidence.v1','organization_id',organization_id,
           'supplier_id',supplier_id,'source_system',source_system,'supplier_account_ref',supplier_account_ref,
           'external_record_id',external_record_id,'external_line_id',external_line_id,
           'external_version',external_version,'source_version_key',source_version_key,
           'source_item_locator',source_item_locator,'source_identity_key',pg_catalog.encode(source_identity_key,'hex'),
           'source_artifact_ref',source_artifact_ref,
           'source_artifact_digest',CASE WHEN source_artifact_digest IS NULL THEN NULL ELSE pg_catalog.encode(source_artifact_digest,'hex') END,
           'observed_at',CASE WHEN observed_at IS NULL THEN NULL ELSE pg_catalog.to_char(observed_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') END,
           'effective_at',CASE WHEN effective_at IS NULL THEN NULL ELSE pg_catalog.to_char(effective_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') END,
           'currency',currency,'amount_component',amount_component,'reported_amount',reported_amount))
    )""",
    "CREATE INDEX ix_supplier_economic_evidence_org_supplier_created ON public.supplier_economic_evidence (organization_id,supplier_id,created_at,supplier_economic_evidence_id)",
    r"""CREATE TABLE public.economic_reconciliation_results (
      economic_reconciliation_result_id uuid NOT NULL,
      organization_id uuid NOT NULL,
      supplier_economic_evidence_id uuid NOT NULL,
      source_identity_key bytea NOT NULL,
      economic_receipt_id uuid,
      reconciliation_policy_version varchar(128) NOT NULL,
      reconciliation_policy_digest bytea NOT NULL,
      input_digest bytea NOT NULL,
      status varchar(32) NOT NULL,
      reported_component varchar(16) NOT NULL,
      reported_currency char(3) NOT NULL,
      reported_amount numeric(50,18) NOT NULL,
      computed_component varchar(16),
      computed_currency char(3),
      computed_amount numeric(50,18),
      variance numeric(50,18),
      disposition varchar(16) NOT NULL DEFAULT 'NOT_REQUIRED',
      disposition_actor_id uuid,
      disposition_at timestamptz,
      disposition_reference varchar(255),
      predecessor_reconciliation_result_id uuid,
      created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
      CONSTRAINT pk_economic_reconciliation_results PRIMARY KEY (economic_reconciliation_result_id),
      CONSTRAINT uq_economic_reconciliation_result_tenant_lineage UNIQUE
        (economic_reconciliation_result_id,organization_id,source_identity_key),
      CONSTRAINT uq_economic_reconciliation_result_single_successor UNIQUE
        (predecessor_reconciliation_result_id),
      CONSTRAINT fk_economic_reconciliation_evidence_binding FOREIGN KEY
        (supplier_economic_evidence_id,organization_id,source_identity_key)
        REFERENCES public.supplier_economic_evidence
          (supplier_economic_evidence_id,organization_id,source_identity_key)
        ON DELETE RESTRICT ON UPDATE RESTRICT NOT DEFERRABLE,
      CONSTRAINT fk_economic_reconciliation_receipt FOREIGN KEY (economic_receipt_id)
        REFERENCES public.economic_receipts(economic_receipt_id)
        ON DELETE RESTRICT ON UPDATE RESTRICT NOT DEFERRABLE,
      CONSTRAINT fk_economic_reconciliation_disposition_actor FOREIGN KEY (disposition_actor_id)
        REFERENCES public.users(id) ON DELETE RESTRICT ON UPDATE RESTRICT NOT DEFERRABLE,
      CONSTRAINT fk_economic_reconciliation_predecessor_binding FOREIGN KEY
        (predecessor_reconciliation_result_id,organization_id,source_identity_key)
        REFERENCES public.economic_reconciliation_results
          (economic_reconciliation_result_id,organization_id,source_identity_key)
        ON DELETE RESTRICT ON UPDATE RESTRICT NOT DEFERRABLE,
      CONSTRAINT ck_economic_reconciliation_policy CHECK
        (length(btrim(reconciliation_policy_version)) BETWEEN 1 AND 128 AND
         octet_length(reconciliation_policy_digest)=32 AND octet_length(input_digest)=32 AND
         octet_length(source_identity_key)=32),
      CONSTRAINT ck_economic_reconciliation_amounts CHECK
        (reported_component IN ('PROVIDER','GATEWAY','TOTAL') AND reported_currency ~ '^[A-Z]{3}$' AND
         reported_amount>=0 AND (computed_component IS NULL OR computed_component IN ('PROVIDER','GATEWAY','TOTAL')) AND
         (computed_currency IS NULL OR computed_currency ~ '^[A-Z]{3}$') AND
         (computed_amount IS NULL OR computed_amount>=0) AND
         (variance IS NULL OR variance=reported_amount-computed_amount)),
      CONSTRAINT ck_economic_reconciliation_status_shape CHECK
        ((status IN ('MATCHED','VARIANCE') AND economic_receipt_id IS NOT NULL AND
          reported_currency='USD' AND computed_currency='USD' AND computed_amount IS NOT NULL AND
          computed_component=reported_component AND variance IS NOT NULL AND
          ((status='MATCHED' AND variance=0) OR (status='VARIANCE' AND variance<>0))) OR
         (status IN ('UNMATCHED','UNALLOCATED') AND economic_receipt_id IS NULL AND
          computed_component IS NULL AND computed_currency IS NULL AND computed_amount IS NULL AND variance IS NULL) OR
         (status='INSUFFICIENT_EVIDENCE' AND computed_component IS NULL AND computed_currency IS NULL AND
          computed_amount IS NULL AND variance IS NULL) OR
         (status='WITHDRAWN' AND predecessor_reconciliation_result_id IS NOT NULL AND
          computed_component IS NULL AND computed_currency IS NULL AND computed_amount IS NULL AND variance IS NULL)),
      CONSTRAINT ck_economic_reconciliation_disposition CHECK
        (((status='VARIANCE' AND disposition IN ('PENDING','ACCEPTED','REJECTED')) OR
         (status<>'VARIANCE' AND disposition='NOT_REQUIRED')) AND
        ((disposition IN ('ACCEPTED','REJECTED') AND disposition_actor_id IS NOT NULL AND
          disposition_at IS NOT NULL AND pg_catalog.isfinite(disposition_at) AND
          disposition_reference IS NOT NULL AND length(btrim(disposition_reference)) BETWEEN 1 AND 255) OR
         (disposition IN ('NOT_REQUIRED','PENDING') AND disposition_actor_id IS NULL AND
          disposition_at IS NULL AND disposition_reference IS NULL))),
      CONSTRAINT ck_economic_reconciliation_predecessor CHECK
        (predecessor_reconciliation_result_id IS NULL OR
         predecessor_reconciliation_result_id<>economic_reconciliation_result_id),
      CONSTRAINT ck_economic_reconciliation_created CHECK (pg_catalog.isfinite(created_at))
    )""",
    "CREATE UNIQUE INDEX uq_economic_reconciliation_result_root ON public.economic_reconciliation_results (organization_id,source_identity_key) WHERE predecessor_reconciliation_result_id IS NULL",
    "CREATE INDEX ix_economic_reconciliation_results_org_receipt_created ON public.economic_reconciliation_results (organization_id,economic_receipt_id,created_at,economic_reconciliation_result_id)",
    r"""CREATE FUNCTION public.guard_reconciliation_append_only() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $function$
BEGIN
  RAISE EXCEPTION 'Reconciliation evidence is append-only' USING ERRCODE='55000';
END
$function$""",
    r"""CREATE FUNCTION public.prepare_economic_reconciliation_result() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $function$
DECLARE
  ev public.supplier_economic_evidence%ROWTYPE;
  rec public.economic_receipts%ROWTYPE;
  prior public.economic_reconciliation_results%ROWTYPE;
  expected_amount numeric(50,18);
  expected_digest bytea;
BEGIN
  SELECT * INTO ev FROM public.supplier_economic_evidence
   WHERE supplier_economic_evidence_id=NEW.supplier_economic_evidence_id
     AND organization_id=NEW.organization_id
     AND source_identity_key=NEW.source_identity_key;
  IF NOT FOUND OR NEW.reported_component<>ev.amount_component OR
     NEW.reported_currency<>ev.currency OR NEW.reported_amount<>ev.reported_amount THEN
    RAISE EXCEPTION 'Reconciliation report does not match immutable supplier evidence' USING ERRCODE='23514';
  END IF;
  IF NEW.economic_receipt_id IS NOT NULL THEN
    SELECT * INTO rec FROM public.economic_receipts
     WHERE economic_receipt_id=NEW.economic_receipt_id AND organization_id=NEW.organization_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Reconciliation receipt tenant binding is invalid' USING ERRCODE='23514'; END IF;
    IF rec.assessment_status<>'COMPUTED' OR rec.currency<>'USD' THEN
      IF NEW.status<>'INSUFFICIENT_EVIDENCE' THEN
        RAISE EXCEPTION 'Only computed USD receipts are comparable' USING ERRCODE='23514';
      END IF;
    ELSE
      CASE NEW.reported_component
        WHEN 'PROVIDER' THEN expected_amount:=rec.provider_usage_cost_usd+rec.provider_request_fee_usd;
        WHEN 'GATEWAY' THEN expected_amount:=rec.gateway_request_fee_usd;
        WHEN 'TOTAL' THEN expected_amount:=rec.computed_usage_cost_usd;
        ELSE RAISE EXCEPTION 'Unsupported reconciliation component' USING ERRCODE='23514';
      END CASE;
      IF NEW.status IN ('MATCHED','VARIANCE') AND
         (NEW.computed_component<>NEW.reported_component OR NEW.computed_currency<>'USD' OR
          NEW.computed_amount IS DISTINCT FROM expected_amount OR
          NEW.variance IS DISTINCT FROM NEW.reported_amount-expected_amount) THEN
        RAISE EXCEPTION 'Reconciliation comparison differs from immutable receipt' USING ERRCODE='23514';
      END IF;
    END IF;
  END IF;
  IF NEW.status IN ('MATCHED','VARIANCE') AND
     (NEW.economic_receipt_id IS NULL OR NEW.reported_currency<>'USD') THEN
    RAISE EXCEPTION 'Comparable reconciliation requires a receipt and USD evidence' USING ERRCODE='23514';
  END IF;
  IF NEW.predecessor_reconciliation_result_id IS NOT NULL THEN
    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(
      'jous.reconciliation:'||NEW.organization_id::text||':'||pg_catalog.encode(NEW.source_identity_key,'hex'),0));
    SELECT * INTO prior FROM public.economic_reconciliation_results
     WHERE economic_reconciliation_result_id=NEW.predecessor_reconciliation_result_id
       AND organization_id=NEW.organization_id AND source_identity_key=NEW.source_identity_key;
    IF NOT FOUND OR EXISTS (SELECT 1 FROM public.economic_reconciliation_results
       WHERE predecessor_reconciliation_result_id=prior.economic_reconciliation_result_id) THEN
      RAISE EXCEPTION 'Reconciliation predecessor is not the current lineage leaf' USING ERRCODE='23514';
    END IF;
    IF NEW.disposition IN ('ACCEPTED','REJECTED') AND
       (prior.status<>'VARIANCE' OR prior.disposition<>'PENDING' OR NEW.status<>'VARIANCE' OR
        NEW.supplier_economic_evidence_id<>prior.supplier_economic_evidence_id OR
        NEW.economic_receipt_id IS DISTINCT FROM prior.economic_receipt_id OR
        NEW.reconciliation_policy_digest<>prior.reconciliation_policy_digest OR
        NEW.input_digest<>prior.input_digest OR NEW.reported_amount<>prior.reported_amount OR
       NEW.computed_amount<>prior.computed_amount OR NEW.variance<>prior.variance) THEN
      RAISE EXCEPTION 'Variance disposition must be an immutable successor' USING ERRCODE='23514';
    END IF;
    IF NEW.status='WITHDRAWN' AND
       (prior.status NOT IN ('MATCHED','VARIANCE') OR
        (prior.status='VARIANCE' AND prior.disposition<>'ACCEPTED') OR
        NEW.economic_receipt_id IS DISTINCT FROM prior.economic_receipt_id) THEN
      RAISE EXCEPTION 'Withdrawal must supersede an accepted current reconciliation without changing its receipt' USING ERRCODE='23514';
    END IF;
  ELSIF NEW.status='WITHDRAWN' OR NEW.disposition IN ('ACCEPTED','REJECTED') THEN
    RAISE EXCEPTION 'Withdrawal and variance disposition require a predecessor' USING ERRCODE='23514';
  END IF;
  IF NEW.economic_receipt_id IS NOT NULL AND
     EXISTS (SELECT 1 FROM public.economic_receipts successor
       WHERE successor.supersedes_receipt_id=NEW.economic_receipt_id) THEN
    RAISE EXCEPTION 'Superseded EconomicReceipt cannot be reconciled' USING ERRCODE='23514';
  END IF;
  expected_digest:=pg_catalog.sha256(pg_catalog.convert_to(pg_catalog.jsonb_build_object(
    'schema_version','jous.economic-reconciliation-input.v1',
    'evidence_digest',pg_catalog.encode(ev.canonical_digest,'hex'),
    'receipt_digest',CASE WHEN NEW.economic_receipt_id IS NULL THEN NULL ELSE
      (SELECT pg_catalog.encode(canonical_digest,'hex') FROM public.economic_receipts
       WHERE economic_receipt_id=NEW.economic_receipt_id AND organization_id=NEW.organization_id) END,
    'policy_version',NEW.reconciliation_policy_version,
    'policy_digest',pg_catalog.encode(NEW.reconciliation_policy_digest,'hex'),
    'status',NEW.status,'reported_component',NEW.reported_component,
    'reported_currency',NEW.reported_currency,'reported_amount',NEW.reported_amount,
    'computed_component',NEW.computed_component,'computed_currency',NEW.computed_currency,
    'computed_amount',NEW.computed_amount,'variance',NEW.variance)::text,'UTF8'));
  IF NEW.input_digest IS DISTINCT FROM expected_digest THEN
    RAISE EXCEPTION 'Reconciliation input digest is not canonical' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END
$function$""",
    "CREATE TRIGGER supplier_economic_evidence_immutable BEFORE UPDATE OR DELETE ON public.supplier_economic_evidence FOR EACH ROW EXECUTE FUNCTION public.guard_reconciliation_append_only()",
    "CREATE TRIGGER supplier_economic_evidence_no_truncate BEFORE TRUNCATE ON public.supplier_economic_evidence FOR EACH STATEMENT EXECUTE FUNCTION public.guard_reconciliation_append_only()",
    "CREATE TRIGGER economic_reconciliation_results_immutable BEFORE UPDATE OR DELETE ON public.economic_reconciliation_results FOR EACH ROW EXECUTE FUNCTION public.guard_reconciliation_append_only()",
    "CREATE TRIGGER economic_reconciliation_results_no_truncate BEFORE TRUNCATE ON public.economic_reconciliation_results FOR EACH STATEMENT EXECUTE FUNCTION public.guard_reconciliation_append_only()",
    "CREATE TRIGGER economic_reconciliation_result_source_guard BEFORE INSERT ON public.economic_reconciliation_results FOR EACH ROW EXECUTE FUNCTION public.prepare_economic_reconciliation_result()",
    "ALTER TABLE public.supplier_economic_evidence ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.supplier_economic_evidence FORCE ROW LEVEL SECURITY",
    "ALTER TABLE public.economic_reconciliation_results ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.economic_reconciliation_results FORCE ROW LEVEL SECURITY",
    "CREATE POLICY supplier_economic_evidence_processor_select ON public.supplier_economic_evidence AS PERMISSIVE FOR SELECT TO jous_economic_processor USING (true)",
    "CREATE POLICY supplier_economic_evidence_processor_insert ON public.supplier_economic_evidence AS PERMISSIVE FOR INSERT TO jous_economic_processor WITH CHECK (true)",
    "CREATE POLICY economic_reconciliation_results_processor_select ON public.economic_reconciliation_results AS PERMISSIVE FOR SELECT TO jous_economic_processor USING (true)",
    "CREATE POLICY economic_reconciliation_results_processor_insert ON public.economic_reconciliation_results AS PERMISSIVE FOR INSERT TO jous_economic_processor WITH CHECK (true)",
    "REVOKE ALL PRIVILEGES ON TABLE public.supplier_economic_evidence,public.economic_reconciliation_results FROM PUBLIC,anon,authenticated,service_role,jous_runtime,jous_security_reader,jous_economic_processor",
    "GRANT SELECT ON public.supplier_economic_evidence,public.economic_reconciliation_results TO jous_economic_processor",
    "GRANT INSERT (supplier_economic_evidence_id,organization_id,supplier_id,source_system,supplier_account_ref,external_record_id,external_line_id,external_version,source_version_key,source_item_locator,source_identity_key,source_artifact_ref,source_artifact_digest,observed_at,effective_at,ingested_at,currency,amount_component,reported_amount,canonical_evidence,canonical_digest,ingestion_actor_id,ingestion_channel) ON public.supplier_economic_evidence TO jous_economic_processor",
    "GRANT INSERT (economic_reconciliation_result_id,organization_id,supplier_economic_evidence_id,source_identity_key,economic_receipt_id,reconciliation_policy_version,reconciliation_policy_digest,input_digest,status,reported_component,reported_currency,reported_amount,computed_component,computed_currency,computed_amount,variance,disposition,disposition_actor_id,disposition_at,disposition_reference,predecessor_reconciliation_result_id) ON public.economic_reconciliation_results TO jous_economic_processor",
    "REVOKE ALL ON FUNCTION public.guard_reconciliation_append_only() FROM PUBLIC,jous_runtime,jous_economic_processor",
    "REVOKE ALL ON FUNCTION public.prepare_economic_reconciliation_result() FROM PUBLIC,jous_runtime,jous_economic_processor",
    r"""DO $postcondition$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relname IN ('supplier_economic_evidence','economic_reconciliation_results')
       AND (pg_catalog.pg_get_userbyid(c.relowner)<>'postgres' OR NOT c.relrowsecurity OR NOT c.relforcerowsecurity)) THEN
    RAISE EXCEPTION 'Reconciliation relation owner or FORCE RLS contract failed';
  END IF;
  IF EXISTS (SELECT 1 FROM (VALUES ('anon'),('authenticated'),('service_role'),('jous_runtime'),('jous_security_reader')) r(name)
      CROSS JOIN (VALUES ('SELECT'),('INSERT'),('UPDATE'),('DELETE'),('TRUNCATE'),('REFERENCES'),('TRIGGER'),('MAINTAIN')) p(priv)
      CROSS JOIN (VALUES ('supplier_economic_evidence'),('economic_reconciliation_results')) t(name)
      WHERE pg_catalog.has_table_privilege(r.name,'public.'||t.name,p.priv)) THEN
    RAISE EXCEPTION 'Unexpected runtime/customer reconciliation table authority';
  END IF;
  IF pg_catalog.has_table_privilege('jous_economic_processor','public.supplier_economic_evidence','UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN') OR
     pg_catalog.has_table_privilege('jous_economic_processor','public.economic_reconciliation_results','UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN') OR
     NOT pg_catalog.has_table_privilege('jous_economic_processor','public.supplier_economic_evidence','SELECT') OR
     NOT pg_catalog.has_table_privilege('jous_economic_processor','public.economic_reconciliation_results','SELECT') OR
     pg_catalog.has_any_column_privilege('jous_runtime','public.supplier_economic_evidence','SELECT') OR
     pg_catalog.has_any_column_privilege('jous_runtime','public.economic_reconciliation_results','SELECT') THEN
    RAISE EXCEPTION 'Reconciliation privilege boundary failed';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
      WHERE n.nspname='public' AND p.proname IN
       ('guard_reconciliation_append_only','prepare_economic_reconciliation_result') AND p.prosecdef) THEN
    RAISE EXCEPTION 'Reconciliation invariant functions must remain SECURITY INVOKER';
  END IF;
END
$postcondition$""",
)


def upgrade():
    for statement in UPGRADE_SQL:
        op.execute(statement)


def downgrade():
    raise RuntimeError("0010 contains append-only economic evidence and cannot be downgraded")
