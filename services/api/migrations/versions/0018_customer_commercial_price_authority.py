"""Add immutable customer commercial price authority and CEPC bindings."""
from alembic import op

revision = "0018_customer_commercial_price_authority"
down_revision = "0017_processor_cached_input_acl"
branch_labels = None
depends_on = None


UPGRADE_SQL = (
    "SET LOCAL search_path = pg_catalog",
    "SET LOCAL lock_timeout = '3s'",
    "SET LOCAL statement_timeout = '20s'",
    r"""DO $preflight$ BEGIN
      IF current_user <> 'postgres' OR (SELECT count(*) FROM public.alembic_version) <> 1 OR
         (SELECT max(version_num) FROM public.alembic_version) <> '0017_processor_cached_input_acl' THEN
        RAISE EXCEPTION 'Expected 0017_processor_cached_input_acl migration state';
      END IF;
      IF EXISTS (SELECT 1 FROM pg_catalog.pg_class WHERE relname IN
        ('customer_commercial_price_versions','customer_commercial_price_events')) OR
         EXISTS (SELECT 1 FROM pg_catalog.pg_attribute WHERE attrelid='public.route_decisions'::regclass
           AND attname IN ('customer_price_authority_id','customer_price_authority_version',
             'customer_price_authority_digest','customer_effective_cost_usd') AND NOT attisdropped) THEN
        RAISE EXCEPTION 'Customer commercial price objects already exist';
      END IF;
      IF pg_catalog.pg_get_userbyid((SELECT relowner FROM pg_catalog.pg_class
          WHERE oid='public.route_decisions'::regclass)) <> 'postgres' OR
         NOT (SELECT relrowsecurity AND relforcerowsecurity FROM pg_catalog.pg_class
          WHERE oid='public.route_decisions'::regclass) THEN
        RAISE EXCEPTION 'RouteDecision ownership/RLS contract differs';
      END IF;
    END $preflight$""",
    r"""CREATE TABLE public.customer_commercial_price_versions (
      authority_id uuid NOT NULL,
      authority_version integer NOT NULL,
      authority_digest bytea NOT NULL,
      organization_id uuid NOT NULL,
      project_id uuid NULL,
      logical_model_id varchar(255) NOT NULL,
      logical_model_version integer NOT NULL,
      supplier_id varchar(255) NOT NULL,
      route_id varchar(255) NOT NULL,
      route_version integer NOT NULL,
      supply_authority varchar(32) NOT NULL,
      authority_kind varchar(32) NOT NULL,
      service_tier varchar(255) NOT NULL,
      billing_basis varchar(64) NOT NULL,
      currency varchar(3) NOT NULL,
      input_rate_per_million numeric(20,12) NOT NULL,
      cached_input_rate_per_million numeric(20,12) NULL,
      output_rate_per_million numeric(20,12) NOT NULL,
      request_fee_applicable boolean NOT NULL,
      customer_request_fee_usd numeric(20,12) NULL,
      fee_basis_verified boolean NOT NULL,
      source_id varchar(255) NOT NULL,
      source_version varchar(255) NOT NULL,
      evidence_type varchar(48) NOT NULL,
      evidence_reference varchar(512) NOT NULL,
      evidence_digest bytea NOT NULL,
      approval_status varchar(16) NOT NULL,
      approved_by varchar(255) NOT NULL,
      approved_at timestamptz NOT NULL,
      effective_from timestamptz NOT NULL,
      valid_until timestamptz NULL,
      created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
      CONSTRAINT pk_customer_commercial_price_versions PRIMARY KEY(authority_id,authority_version),
      CONSTRAINT uq_customer_commercial_price_digest UNIQUE(authority_id,authority_version,authority_digest),
      CONSTRAINT uq_customer_commercial_price_decision_binding UNIQUE
        (authority_id,authority_version,authority_digest,organization_id,project_id,logical_model_id,
         logical_model_version,route_id,route_version),
      CONSTRAINT fk_customer_commercial_price_organization FOREIGN KEY(organization_id)
        REFERENCES public.organizations(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
      CONSTRAINT fk_customer_commercial_price_project FOREIGN KEY(organization_id,project_id)
        REFERENCES public.projects(organization_id,id) ON DELETE RESTRICT ON UPDATE RESTRICT,
      CONSTRAINT ck_customer_commercial_price_versions CHECK(authority_version>0 AND logical_model_version>0 AND route_version>0),
      CONSTRAINT ck_customer_commercial_price_authority CHECK(supply_authority IN ('CUSTOMER_AUTHORIZED','JOUS_QUALIFIED') AND
        ((supply_authority='CUSTOMER_AUTHORIZED' AND authority_kind='CUSTOMER_PROVIDER_TERMS') OR
         (supply_authority='JOUS_QUALIFIED' AND authority_kind='JOUS_CUSTOMER_OFFER'))),
      CONSTRAINT ck_customer_commercial_price_terms CHECK(currency='USD' AND billing_basis='token_linear_customer_price_v1'),
      CONSTRAINT ck_customer_commercial_price_rates CHECK(input_rate_per_million>=0 AND output_rate_per_million>=0 AND
        (cached_input_rate_per_million IS NULL OR cached_input_rate_per_million>=0)),
      CONSTRAINT ck_customer_commercial_price_fee CHECK((request_fee_applicable AND customer_request_fee_usd IS NOT NULL AND
        customer_request_fee_usd>=0 AND fee_basis_verified) OR (NOT request_fee_applicable AND customer_request_fee_usd IS NULL)),
      CONSTRAINT ck_customer_commercial_price_approval CHECK(approval_status='APPROVED' AND
        pg_catalog.isfinite(approved_at) AND pg_catalog.isfinite(created_at) AND
        approved_at<=effective_from AND created_at>=approved_at),
      CONSTRAINT ck_customer_commercial_price_evidence_type CHECK(
        (authority_kind='CUSTOMER_PROVIDER_TERMS' AND evidence_type IN
          ('CUSTOMER_ACCOUNT_TERMS','CUSTOMER_CONTRACT_SCHEDULE','VERIFIED_PUBLIC_PRICE_APPLICABILITY')) OR
        (authority_kind='JOUS_CUSTOMER_OFFER' AND evidence_type='JOUS_APPROVED_OFFER')),
      CONSTRAINT ck_customer_commercial_price_interval CHECK(pg_catalog.isfinite(effective_from) AND
        (valid_until IS NULL OR (pg_catalog.isfinite(valid_until) AND valid_until>effective_from))),
      CONSTRAINT ck_customer_commercial_price_evidence CHECK(octet_length(authority_digest)=32 AND
        octet_length(evidence_digest)=32 AND length(btrim(source_id))>0 AND length(btrim(source_version))>0 AND
        length(btrim(evidence_reference))>0 AND length(btrim(approved_by))>0)
    )""",
    r"""CREATE TABLE public.customer_commercial_price_events (
      event_id uuid PRIMARY KEY,
      authority_id uuid NOT NULL,
      authority_version integer NOT NULL,
      authority_digest bytea NOT NULL,
      event_kind varchar(32) NOT NULL,
      occurred_at timestamptz NOT NULL,
      replacement_authority_id uuid NULL,
      replacement_authority_version integer NULL,
      replacement_authority_digest bytea NULL,
      effective_boundary timestamptz NULL,
      dispatch_honor_until timestamptz NULL,
      evidence_reference varchar(512) NOT NULL,
      evidence_digest bytea NOT NULL,
      CONSTRAINT fk_customer_commercial_price_event_authority FOREIGN KEY
        (authority_id,authority_version,authority_digest) REFERENCES public.customer_commercial_price_versions
        (authority_id,authority_version,authority_digest) ON DELETE RESTRICT ON UPDATE RESTRICT,
      CONSTRAINT fk_customer_commercial_price_event_replacement FOREIGN KEY
        (replacement_authority_id,replacement_authority_version,replacement_authority_digest)
        REFERENCES public.customer_commercial_price_versions(authority_id,authority_version,authority_digest)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      CONSTRAINT ck_customer_commercial_price_event_kind CHECK(event_kind IN ('REVOKED','SUPERSEDED_FOR_NEW_SELECTION')),
      CONSTRAINT ck_customer_commercial_price_event_shape CHECK(
        (event_kind='REVOKED' AND replacement_authority_id IS NULL AND replacement_authority_version IS NULL AND
         replacement_authority_digest IS NULL AND effective_boundary IS NULL AND dispatch_honor_until IS NULL) OR
        (event_kind='SUPERSEDED_FOR_NEW_SELECTION' AND replacement_authority_id IS NOT NULL AND
         replacement_authority_version IS NOT NULL AND replacement_authority_version>authority_version AND
         replacement_authority_digest IS NOT NULL AND
         effective_boundary IS NOT NULL AND dispatch_honor_until IS NOT NULL AND
         dispatch_honor_until>=effective_boundary AND occurred_at<=effective_boundary)),
      CONSTRAINT ck_customer_commercial_price_event_evidence CHECK(octet_length(authority_digest)=32 AND
        octet_length(evidence_digest)=32 AND (replacement_authority_digest IS NULL OR
        octet_length(replacement_authority_digest)=32) AND length(btrim(evidence_reference))>0)
    )""",
    "CREATE UNIQUE INDEX uq_customer_price_single_supersession ON public.customer_commercial_price_events(authority_id,authority_version) WHERE event_kind='SUPERSEDED_FOR_NEW_SELECTION'",
    "CREATE UNIQUE INDEX uq_customer_price_single_revocation ON public.customer_commercial_price_events(authority_id,authority_version) WHERE event_kind='REVOKED'",
    "CREATE INDEX ix_customer_price_scope_lookup ON public.customer_commercial_price_versions(organization_id,project_id,logical_model_id,logical_model_version,route_id,route_version,effective_from)",
    "CREATE INDEX ix_customer_price_events_authority ON public.customer_commercial_price_events(authority_id,authority_version,event_kind)",
    "ALTER TABLE public.route_decisions ADD COLUMN customer_price_authority_id uuid NULL",
    "ALTER TABLE public.route_decisions ADD COLUMN customer_price_authority_version integer NULL",
    "ALTER TABLE public.route_decisions ADD COLUMN customer_price_authority_digest bytea NULL",
    "ALTER TABLE public.route_decisions ADD COLUMN customer_effective_cost_usd numeric(38,18) NULL",
    "ALTER TABLE public.route_decisions ADD CONSTRAINT ck_route_decisions_customer_price_binding CHECK ((customer_price_authority_id IS NULL AND customer_price_authority_version IS NULL AND customer_price_authority_digest IS NULL AND customer_effective_cost_usd IS NULL) OR (customer_price_authority_id IS NOT NULL AND customer_price_authority_version IS NOT NULL AND customer_price_authority_version>0 AND customer_price_authority_digest IS NOT NULL AND octet_length(customer_price_authority_digest)=32 AND customer_effective_cost_usd IS NOT NULL AND customer_effective_cost_usd>=0))",
    "ALTER TABLE public.route_decisions ADD CONSTRAINT fk_route_decisions_customer_price FOREIGN KEY(customer_price_authority_id,customer_price_authority_version,customer_price_authority_digest) REFERENCES public.customer_commercial_price_versions(authority_id,authority_version,authority_digest) ON DELETE RESTRICT ON UPDATE RESTRICT",
    "ALTER TABLE public.customer_commercial_price_versions ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.customer_commercial_price_versions FORCE ROW LEVEL SECURITY",
    "ALTER TABLE public.customer_commercial_price_events ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.customer_commercial_price_events FORCE ROW LEVEL SECURITY",
    "CREATE POLICY jous_customer_price_select ON public.customer_commercial_price_versions AS PERMISSIVE FOR SELECT TO jous_runtime USING (approval_status='APPROVED' AND organization_id=CASE WHEN pg_catalog.length(pg_catalog.current_setting('jous.organization_id',true))=36 AND pg_catalog.current_setting('jous.organization_id',true) OPERATOR(pg_catalog.~) '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN CAST(pg_catalog.current_setting('jous.organization_id',true) AS uuid) ELSE NULL END)",
    "CREATE POLICY jous_customer_price_events_select ON public.customer_commercial_price_events AS PERMISSIVE FOR SELECT TO jous_runtime USING (EXISTS (SELECT 1 FROM public.customer_commercial_price_versions v WHERE v.authority_id=customer_commercial_price_events.authority_id AND v.authority_version=customer_commercial_price_events.authority_version AND v.organization_id=CASE WHEN pg_catalog.length(pg_catalog.current_setting('jous.organization_id',true))=36 AND pg_catalog.current_setting('jous.organization_id',true) OPERATOR(pg_catalog.~) '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN CAST(pg_catalog.current_setting('jous.organization_id',true) AS uuid) ELSE NULL END))",
    "REVOKE ALL ON TABLE public.customer_commercial_price_versions,public.customer_commercial_price_events FROM PUBLIC,anon,authenticated,service_role,jous_runtime,jous_security_reader,jous_economic_processor",
    "-- estimated_cost_usd remains the supplier/route estimate; CEPC is stored separately.",
    "GRANT SELECT (authority_id,authority_version,authority_digest,organization_id,project_id,logical_model_id,logical_model_version,supplier_id,route_id,route_version,supply_authority,authority_kind,service_tier,billing_basis,currency,input_rate_per_million,cached_input_rate_per_million,output_rate_per_million,request_fee_applicable,customer_request_fee_usd,fee_basis_verified,source_id,source_version,evidence_type,evidence_reference,evidence_digest,approval_status,approved_by,approved_at,effective_from,valid_until,created_at) ON public.customer_commercial_price_versions TO jous_runtime",
    "GRANT SELECT (authority_id,authority_version,authority_digest,event_kind,occurred_at,replacement_authority_id,replacement_authority_version,replacement_authority_digest,effective_boundary,dispatch_honor_until,evidence_reference,evidence_digest) ON public.customer_commercial_price_events TO jous_runtime",
    "GRANT SELECT (customer_price_authority_id,customer_price_authority_version,customer_price_authority_digest,customer_effective_cost_usd) ON public.route_decisions TO jous_runtime",
    "GRANT INSERT (customer_price_authority_id,customer_price_authority_version,customer_price_authority_digest,customer_effective_cost_usd) ON public.route_decisions TO jous_runtime",
    r"""CREATE FUNCTION public.guard_customer_commercial_price_immutable() RETURNS trigger
      LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $function$
BEGIN RAISE EXCEPTION 'Customer commercial price authority is append-only' USING ERRCODE='23514'; END
$function$""",
    "CREATE TRIGGER customer_commercial_price_versions_immutable BEFORE UPDATE OR DELETE ON public.customer_commercial_price_versions FOR EACH ROW EXECUTE FUNCTION public.guard_customer_commercial_price_immutable()",
    "CREATE TRIGGER customer_commercial_price_events_immutable BEFORE UPDATE OR DELETE ON public.customer_commercial_price_events FOR EACH ROW EXECUTE FUNCTION public.guard_customer_commercial_price_immutable()",
    r"""CREATE FUNCTION public.validate_customer_price_event() RETURNS trigger
      LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $function$
DECLARE old_price record; new_price record;
BEGIN
  SELECT * INTO old_price FROM public.customer_commercial_price_versions
   WHERE authority_id=NEW.authority_id AND authority_version=NEW.authority_version
     AND authority_digest=NEW.authority_digest;
  IF NOT FOUND THEN RAISE EXCEPTION 'Customer price event authority is missing' USING ERRCODE='23514'; END IF;
  IF NEW.event_kind='REVOKED' THEN RETURN NEW; END IF;
  SELECT * INTO new_price FROM public.customer_commercial_price_versions
   WHERE authority_id=NEW.replacement_authority_id
     AND authority_version=NEW.replacement_authority_version
     AND authority_digest=NEW.replacement_authority_digest;
  IF NOT FOUND THEN RAISE EXCEPTION 'Customer price replacement is missing' USING ERRCODE='23514'; END IF;
  IF ROW(old_price.organization_id,old_price.project_id,old_price.logical_model_id,
      old_price.logical_model_version,old_price.supplier_id,old_price.route_id,old_price.route_version,
      old_price.supply_authority,old_price.authority_kind,old_price.service_tier,old_price.currency,
      old_price.billing_basis) IS DISTINCT FROM ROW(new_price.organization_id,new_price.project_id,
      new_price.logical_model_id,new_price.logical_model_version,new_price.supplier_id,new_price.route_id,
      new_price.route_version,new_price.supply_authority,new_price.authority_kind,new_price.service_tier,
      new_price.currency,new_price.billing_basis) OR new_price.effective_from>NEW.effective_boundary OR
      old_price.effective_from>=NEW.effective_boundary OR
      (new_price.valid_until IS NOT NULL AND NEW.effective_boundary>=new_price.valid_until) OR
      (old_price.valid_until IS NOT NULL AND NEW.dispatch_honor_until>old_price.valid_until) THEN
    RAISE EXCEPTION 'Customer price supersession binding is invalid' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END
$function$""",
    "CREATE TRIGGER customer_commercial_price_event_guard BEFORE INSERT ON public.customer_commercial_price_events FOR EACH ROW EXECUTE FUNCTION public.validate_customer_price_event()",
    r"""CREATE FUNCTION public.validate_route_decision_customer_price() RETURNS trigger
      LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $function$
DECLARE p record; envelope jsonb; member jsonb;
BEGIN
  IF TG_OP='UPDATE' AND ROW(NEW.customer_price_authority_id,NEW.customer_price_authority_version,
    NEW.customer_price_authority_digest,NEW.customer_effective_cost_usd) IS DISTINCT FROM
    ROW(OLD.customer_price_authority_id,OLD.customer_price_authority_version,
    OLD.customer_price_authority_digest,OLD.customer_effective_cost_usd) THEN
    RAISE EXCEPTION 'RouteDecision customer price binding is immutable' USING ERRCODE='23514';
  END IF;
  IF NEW.customer_price_authority_id IS NULL THEN RETURN NEW; END IF;
  SELECT organization_id,project_id,logical_model_id,logical_model_version,supplier_id,route_id,route_version,
         supply_authority,service_tier
    INTO p FROM public.customer_commercial_price_versions WHERE authority_id=NEW.customer_price_authority_id
      AND authority_version=NEW.customer_price_authority_version AND authority_digest=NEW.customer_price_authority_digest;
  IF NOT FOUND THEN RAISE EXCEPTION 'RouteDecision customer price authority is missing' USING ERRCODE='23514'; END IF;
  envelope := NEW.decision_snapshot::jsonb -> 'auto_continuity';
  IF jsonb_typeof(envelope) IS DISTINCT FROM 'object' OR
     pg_catalog.jsonb_object_length(envelope)<>6 OR
     NOT (envelope ?& ARRAY['envelope_version','selection_mode','authorized_universe_sha256',
       'authorized_member_sha256','logical_model_version','member']) OR
     jsonb_typeof(envelope->'envelope_version') IS DISTINCT FROM 'number' OR
     envelope->>'envelope_version' IS DISTINCT FROM '1' OR
     jsonb_typeof(envelope->'selection_mode') IS DISTINCT FROM 'string' OR
     envelope->>'selection_mode' IS DISTINCT FROM 'AUTO' OR
     jsonb_typeof(envelope->'logical_model_version') IS DISTINCT FROM 'number' OR
     envelope->>'logical_model_version' !~ '^[1-9][0-9]*$' OR
     jsonb_typeof(envelope->'authorized_universe_sha256') IS DISTINCT FROM 'string' OR
     envelope->>'authorized_universe_sha256' !~ '^[0-9a-f]{64}$' OR
     jsonb_typeof(envelope->'authorized_member_sha256') IS DISTINCT FROM 'string' OR
     envelope->>'authorized_member_sha256' !~ '^[0-9a-f]{64}$' OR
     jsonb_typeof(envelope->'member') IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION 'CEPC RouteDecision requires canonical AUTO continuity evidence' USING ERRCODE='23514';
  END IF;
  member := envelope->'member';
  IF pg_catalog.jsonb_object_length(member)<>19 OR
     NOT (member ?& ARRAY['organization_id','project_id','capability_id','logical_model_id',
       'supplier_id','supply_authority','route_id','route_version','authority_source_id',
       'authority_source_version','policy_id','policy_version','policy_sha256',
       'commercial_evidence_id','commercial_authority_id','commercial_evidence_version',
       'commercial_evidence_sha256','candidate_sha256','eligibility_decision_sha256']) OR
     jsonb_typeof(member->'organization_id') IS DISTINCT FROM 'string' OR
     jsonb_typeof(member->'project_id') IS DISTINCT FROM 'string' OR
     jsonb_typeof(member->'capability_id') IS DISTINCT FROM 'string' OR
     jsonb_typeof(member->'logical_model_id') IS DISTINCT FROM 'string' OR
     jsonb_typeof(member->'supplier_id') IS DISTINCT FROM 'string' OR
     jsonb_typeof(member->'supply_authority') IS DISTINCT FROM 'string' OR
     jsonb_typeof(member->'route_id') IS DISTINCT FROM 'string' OR
     jsonb_typeof(member->'authority_source_id') IS DISTINCT FROM 'string' OR
     jsonb_typeof(member->'route_version') IS DISTINCT FROM 'number' OR
     jsonb_typeof(member->'authority_source_version') IS DISTINCT FROM 'number' OR
     jsonb_typeof(member->'policy_version') IS DISTINCT FROM 'number' OR
     jsonb_typeof(member->'commercial_evidence_version') IS DISTINCT FROM 'number' OR
     member->>'route_version' !~ '^[1-9][0-9]*$' OR
     member->>'authority_source_version' !~ '^[1-9][0-9]*$' OR
     member->>'policy_version' !~ '^[1-9][0-9]*$' OR
     member->>'commercial_evidence_version' !~ '^[1-9][0-9]*$' OR
     NULLIF(pg_catalog.btrim(member->>'organization_id'),'') IS NULL OR
     NULLIF(pg_catalog.btrim(member->>'project_id'),'') IS NULL OR
     NULLIF(pg_catalog.btrim(member->>'capability_id'),'') IS NULL OR
     NULLIF(pg_catalog.btrim(member->>'logical_model_id'),'') IS NULL OR
     NULLIF(pg_catalog.btrim(member->>'supplier_id'),'') IS NULL OR
     NULLIF(pg_catalog.btrim(member->>'supply_authority'),'') IS NULL OR
     NULLIF(pg_catalog.btrim(member->>'route_id'),'') IS NULL OR
     NULLIF(pg_catalog.btrim(member->>'authority_source_id'),'') IS NULL OR
     jsonb_typeof(member->'policy_id') IS DISTINCT FROM 'string' OR
     NULLIF(pg_catalog.btrim(member->>'policy_id'),'') IS NULL OR
     jsonb_typeof(member->'commercial_evidence_id') IS DISTINCT FROM 'string' OR
     NULLIF(pg_catalog.btrim(member->>'commercial_evidence_id'),'') IS NULL OR
     jsonb_typeof(member->'commercial_authority_id') IS DISTINCT FROM 'string' OR
     NULLIF(pg_catalog.btrim(member->>'commercial_authority_id'),'') IS NULL OR
     jsonb_typeof(member->'policy_sha256') IS DISTINCT FROM 'string' OR
     member->>'policy_sha256' !~ '^[0-9a-f]{64}$' OR
     jsonb_typeof(member->'commercial_evidence_sha256') IS DISTINCT FROM 'string' OR
     member->>'commercial_evidence_sha256' !~ '^[0-9a-f]{64}$' OR
     jsonb_typeof(member->'candidate_sha256') IS DISTINCT FROM 'string' OR
     member->>'candidate_sha256' !~ '^[0-9a-f]{64}$' OR
     jsonb_typeof(member->'eligibility_decision_sha256') IS DISTINCT FROM 'string' OR
     member->>'eligibility_decision_sha256' !~ '^[0-9a-f]{64}$' THEN
    RAISE EXCEPTION 'CEPC RouteDecision AUTO member evidence is malformed' USING ERRCODE='23514';
  END IF;
  IF p.organization_id IS DISTINCT FROM NEW.organization_id OR
     (p.project_id IS NOT NULL AND p.project_id IS DISTINCT FROM NEW.project_id) OR
     p.logical_model_id IS DISTINCT FROM NEW.logical_model_id OR
     p.logical_model_version IS DISTINCT FROM NEW.logical_model_version OR
     p.route_id IS DISTINCT FROM NEW.selected_route_id OR p.route_version IS DISTINCT FROM NEW.selected_route_version OR
     p.service_tier IS DISTINCT FROM NEW.service_tier OR
     member->>'organization_id' IS DISTINCT FROM NEW.organization_id::text OR
     member->>'project_id' IS DISTINCT FROM NEW.project_id::text OR
     member->>'logical_model_id' IS DISTINCT FROM NEW.logical_model_id OR
     (envelope->>'logical_model_version')::integer IS DISTINCT FROM NEW.logical_model_version OR
     member->>'supplier_id' IS DISTINCT FROM p.supplier_id OR
     member->>'route_id' IS DISTINCT FROM p.route_id OR
     (member->>'route_version')::integer IS DISTINCT FROM p.route_version OR
     member->>'supply_authority' IS DISTINCT FROM p.supply_authority THEN
    RAISE EXCEPTION 'RouteDecision customer price identity mismatch' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END
$function$""",
    "CREATE TRIGGER route_decision_customer_price_guard BEFORE INSERT OR UPDATE OF customer_price_authority_id,customer_price_authority_version,customer_price_authority_digest,customer_effective_cost_usd ON public.route_decisions FOR EACH ROW EXECUTE FUNCTION public.validate_route_decision_customer_price()",
    "REVOKE ALL ON FUNCTION public.guard_customer_commercial_price_immutable() FROM PUBLIC,jous_runtime,jous_security_reader,jous_economic_processor",
    "REVOKE ALL ON FUNCTION public.validate_customer_price_event() FROM PUBLIC,jous_runtime,jous_security_reader,jous_economic_processor",
    "REVOKE ALL ON FUNCTION public.validate_route_decision_customer_price() FROM PUBLIC,jous_runtime,jous_security_reader,jous_economic_processor",
    r"""DO $postflight$ DECLARE runtime_oid oid;
BEGIN
  SELECT oid INTO runtime_oid FROM pg_catalog.pg_roles WHERE rolname='jous_runtime';
  IF runtime_oid IS NULL OR EXISTS (
      SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
       WHERE n.nspname='public' AND c.relname IN ('customer_commercial_price_versions',
         'customer_commercial_price_events') AND (pg_catalog.pg_get_userbyid(c.relowner)<>'postgres' OR
         NOT c.relrowsecurity OR NOT c.relforcerowsecurity OR
         pg_catalog.has_table_privilege(runtime_oid,c.oid,'UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'))) OR
     EXISTS (SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
       JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
       WHERE n.nspname='public' AND c.relname IN ('customer_commercial_price_versions',
         'customer_commercial_price_events') AND a.attnum>0 AND NOT a.attisdropped AND
         pg_catalog.has_column_privilege(runtime_oid,c.oid,a.attnum,'INSERT,UPDATE,REFERENCES')) OR
     EXISTS (SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
       CROSS JOIN (VALUES ('anon'),('authenticated'),('service_role')) r(name)
       WHERE n.nspname='public' AND c.relname IN ('customer_commercial_price_versions',
         'customer_commercial_price_events') AND
         (pg_catalog.has_any_column_privilege(r.name,c.oid,'SELECT,INSERT,UPDATE,REFERENCES') OR
          pg_catalog.has_table_privilege(r.name,c.oid,'DELETE,TRUNCATE,TRIGGER'))) OR
     NOT pg_catalog.has_column_privilege(runtime_oid,'public.route_decisions','customer_effective_cost_usd','INSERT') OR
     pg_catalog.has_column_privilege(runtime_oid,'public.route_decisions','customer_effective_cost_usd','UPDATE') OR
     (SELECT count(*) FROM pg_catalog.pg_trigger t WHERE t.tgname IN
       ('customer_commercial_price_versions_immutable','customer_commercial_price_events_immutable',
        'customer_commercial_price_event_guard','route_decision_customer_price_guard') AND NOT t.tgisinternal)<>4 THEN
    RAISE EXCEPTION 'Customer commercial price postcondition failed';
  END IF;
END $postflight$""",
)

DOWNGRADE_SQL = (
    "SET LOCAL search_path = pg_catalog",
    "SET LOCAL lock_timeout = '3s'",
    "SET LOCAL statement_timeout = '20s'",
    "DROP TRIGGER route_decision_customer_price_guard ON public.route_decisions",
    "DROP FUNCTION public.validate_route_decision_customer_price()",
    "DROP TRIGGER customer_commercial_price_events_immutable ON public.customer_commercial_price_events",
    "DROP TRIGGER customer_commercial_price_event_guard ON public.customer_commercial_price_events",
    "DROP FUNCTION public.validate_customer_price_event()",
    "DROP TRIGGER customer_commercial_price_versions_immutable ON public.customer_commercial_price_versions",
    "DROP FUNCTION public.guard_customer_commercial_price_immutable()",
    "DROP POLICY jous_customer_price_events_select ON public.customer_commercial_price_events",
    "DROP POLICY jous_customer_price_select ON public.customer_commercial_price_versions",
    "REVOKE SELECT (customer_price_authority_id,customer_price_authority_version,customer_price_authority_digest,customer_effective_cost_usd) ON public.route_decisions FROM jous_runtime",
    "REVOKE INSERT (customer_price_authority_id,customer_price_authority_version,customer_price_authority_digest,customer_effective_cost_usd) ON public.route_decisions FROM jous_runtime",
    "ALTER TABLE public.route_decisions DROP CONSTRAINT fk_route_decisions_customer_price",
    "ALTER TABLE public.route_decisions DROP CONSTRAINT ck_route_decisions_customer_price_binding",
    "ALTER TABLE public.route_decisions DROP COLUMN customer_effective_cost_usd",
    "ALTER TABLE public.route_decisions DROP COLUMN customer_price_authority_digest",
    "ALTER TABLE public.route_decisions DROP COLUMN customer_price_authority_version",
    "ALTER TABLE public.route_decisions DROP COLUMN customer_price_authority_id",
    "DROP TABLE public.customer_commercial_price_events",
    "DROP TABLE public.customer_commercial_price_versions",
)


def upgrade():
    for statement in UPGRADE_SQL:
        op.execute(statement)


def downgrade():
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
