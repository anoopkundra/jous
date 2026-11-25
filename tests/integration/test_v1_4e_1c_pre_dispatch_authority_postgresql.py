"""Opt-in V1.4E-1C processor claim and policy certification on local PostgreSQL 17."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import unittest
from urllib.parse import urlsplit
from uuid import uuid4
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
ENABLED = os.environ.get("JOUS_V14E_1C_DISPOSABLE_AUTHORIZED") == "YES"


def _urls():
    values = [os.environ.get(f"JOUS_V14E_1C_DISPOSABLE_{name}_URL", "")
              for name in ("ADMIN", "PROCESSOR", "RUNTIME")]
    parsed = [urlsplit(value) for value in values]
    if any(p.scheme != "postgresql" or p.hostname != "127.0.0.1" or not p.port
           or not p.path.startswith("/jous_e1c1_disposable_") or p.query or p.fragment
           for p in parsed):
        raise RuntimeError("Only the named loopback E1C disposable PostgreSQL target is accepted")
    if [p.username for p in parsed] != ["postgres", "jous_economic_processor", "jous_runtime"]:
        raise RuntimeError("Disposable admin/processor/runtime identities must remain separate")
    if len({(p.hostname, p.port, p.path) for p in parsed}) != 1:
        raise RuntimeError("All principals must use the same disposable database")
    return values


@unittest.skipUnless(ENABLED, "Explicit fresh disposable PostgreSQL authorization required; never managed Dev")
class PreDispatchEconomicAuthorityPostgreSQLTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.admin_url, cls.processor_url, cls.runtime_url = _urls()

        async def migrate_naturally():
            import asyncpg
            from alembic import command
            from alembic.config import Config
            from sqlalchemy import text
            from sqlalchemy.ext.asyncio import create_async_engine

            admin = await asyncpg.connect(cls.admin_url)
            try:
                version = await admin.fetchval("SELECT current_setting('server_version')")
                sentinel = await admin.fetchval(
                    "SELECT shobj_description(oid,'pg_database') FROM pg_database WHERE datname=current_database()")
                if not version.startswith("17.11") or sentinel != "JOUS_E1C1_DISPOSABLE_AUTHORIZED":
                    raise RuntimeError("Fresh PostgreSQL 17.11 E1C1 disposable sentinel required")
                if not await admin.fetchval("SELECT rolsuper FROM pg_roles WHERE rolname=current_user"):
                    raise RuntimeError("Disposable migration principal must be superuser")
                for role in ("jous_security_reader", "anon", "authenticated", "service_role"):
                    await admin.execute(f"CREATE ROLE {role} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT")
                await admin.execute("GRANT USAGE ON SCHEMA public TO jous_runtime,jous_security_reader")
            finally:
                await admin.close()

            engine = create_async_engine(cls.admin_url.replace("postgresql://", "postgresql+asyncpg://", 1))
            try:
                async with engine.begin() as connection:
                    def upgrade(sync_connection, revision):
                        config = Config(str(ROOT / "services/api/alembic.ini"))
                        config.attributes["connection"] = sync_connection
                        command.upgrade(config, revision)
                    await connection.run_sync(upgrade, "0001_identity_project")
                    for table in ("users", "organizations", "organization_memberships", "projects"):
                        await connection.execute(text(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY"))
                    await connection.run_sync(upgrade, "0006_snapshot_binding")

                admin = await asyncpg.connect(cls.admin_url)
                try:
                    await admin.execute("ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public "
                                         "GRANT TRUNCATE, REFERENCES, TRIGGER, MAINTAIN ON TABLES "
                                         "TO anon, authenticated, service_role")
                    await admin.execute("GRANT USAGE ON SCHEMA public TO jous_economic_processor")
                finally:
                    await admin.close()

                async with engine.begin() as connection:
                    await connection.run_sync(upgrade, "0008_usage_event_acl_hardening")

                admin = await asyncpg.connect(cls.admin_url)
                try:
                    await admin.execute("ALTER ROLE jous_economic_processor WITH LOGIN NOSUPERUSER NOCREATEDB "
                                        "NOCREATEROLE NOREPLICATION NOINHERIT NOBYPASSRLS")
                    await admin.execute("GRANT USAGE ON SCHEMA public TO jous_economic_processor")
                finally:
                    await admin.close()

                # Apply the unchanged prior chain first so the snapshots below
                # isolate only the additive 0011 migration's effects.
                async with engine.begin() as connection:
                    await connection.run_sync(upgrade, "0010_reconciliation_evidence")

                admin = await asyncpg.connect(cls.admin_url)
                try:
                    cls.pre_0011_roles = [tuple(row) for row in await admin.fetch("""SELECT rolname,rolsuper,
                      rolinherit,rolcreaterole,rolcreatedb,rolcanlogin,rolreplication,rolbypassrls
                      FROM pg_catalog.pg_roles ORDER BY rolname""")]
                    cls.pre_0011_memberships = [tuple(row) for row in await admin.fetch("""SELECT
                      roleid::pg_catalog.regrole::text,member::pg_catalog.regrole::text,
                      grantor::pg_catalog.regrole::text,admin_option,inherit_option,set_option
                      FROM pg_catalog.pg_auth_members ORDER BY 1,2,3""")]
                    cls.pre_0011_functions = [tuple(row) for row in await admin.fetch("""SELECT
                      p.oid::pg_catalog.regprocedure::text,p.prosecdef,p.proconfig
                      FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
                      WHERE n.nspname='public' ORDER BY 1""")]
                    cls.pre_0011_runtime_table_privileges = [tuple(row) for row in await admin.fetch("""SELECT
                      table_name,privilege_type,is_grantable FROM information_schema.table_privileges
                      WHERE table_schema='public' AND grantee='jous_runtime'
                      ORDER BY table_name,privilege_type,is_grantable""")]
                    cls.pre_0011_runtime_column_privileges = [tuple(row) for row in await admin.fetch("""SELECT
                      table_name,column_name,privilege_type,is_grantable FROM information_schema.column_privileges
                      WHERE table_schema='public' AND grantee='jous_runtime'
                      ORDER BY table_name,column_name,privilege_type,is_grantable""")]
                finally:
                    await admin.close()

                async with engine.begin() as connection:
                    await connection.run_sync(upgrade, "0011_pre_dispatch_auth")
            finally:
                await engine.dispose()

            admin = await asyncpg.connect(cls.admin_url)
            try:
                cls.post_0011_roles = [tuple(row) for row in await admin.fetch("""SELECT rolname,rolsuper,
                  rolinherit,rolcreaterole,rolcreatedb,rolcanlogin,rolreplication,rolbypassrls
                  FROM pg_catalog.pg_roles ORDER BY rolname""")]
                cls.post_0011_memberships = [tuple(row) for row in await admin.fetch("""SELECT
                  roleid::pg_catalog.regrole::text,member::pg_catalog.regrole::text,
                  grantor::pg_catalog.regrole::text,admin_option,inherit_option,set_option
                  FROM pg_catalog.pg_auth_members ORDER BY 1,2,3""")]
                cls.post_0011_functions = [tuple(row) for row in await admin.fetch("""SELECT
                  p.oid::pg_catalog.regprocedure::text,p.prosecdef,p.proconfig
                  FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
                  WHERE n.nspname='public' ORDER BY 1""")]
                cls.post_0011_runtime_table_privileges = [tuple(row) for row in await admin.fetch("""SELECT
                  table_name,privilege_type,is_grantable FROM information_schema.table_privileges
                  WHERE table_schema='public' AND grantee='jous_runtime'
                  ORDER BY table_name,privilege_type,is_grantable""")]
                cls.post_0011_runtime_column_privileges = [tuple(row) for row in await admin.fetch("""SELECT
                  table_name,column_name,privilege_type,is_grantable FROM information_schema.column_privileges
                  WHERE table_schema='public' AND grantee='jous_runtime'
                  ORDER BY table_name,column_name,privilege_type,is_grantable""")]
                if cls.pre_0011_roles != cls.post_0011_roles:
                    raise RuntimeError("0011 changed role identities or attributes")
                if cls.pre_0011_memberships != cls.post_0011_memberships:
                    raise RuntimeError("0011 changed role memberships")
                if cls.pre_0011_functions != cls.post_0011_functions:
                    raise RuntimeError("0011 created or changed public functions")
                if cls.pre_0011_runtime_table_privileges != cls.post_0011_runtime_table_privileges:
                    raise RuntimeError("0011 changed runtime table privileges")
                if cls.pre_0011_runtime_column_privileges != cls.post_0011_runtime_column_privileges:
                    raise RuntimeError("0011 changed runtime column privileges")
            finally:
                await admin.close()

        asyncio.run(migrate_naturally())

    async def test_claim_visibility_authorization_boundaries_and_downgrade(self):
        import asyncpg
        from alembic import command
        from alembic.config import Config
        from sqlalchemy.ext.asyncio import create_async_engine
        from test_route_decision_snapshot_binding_0006 import (
            BILLING_BASIS, INSERT_DECISION, create_price, create_task, exact_snapshot_bytes,
        )
        from jous_api.config import Settings
        from jous_api.economic_dispatch_authorization import (
            DispatchAuthorizationRequest, EconomicDispatchAuthorizer,
        )

        admin = await asyncpg.connect(self.admin_url)
        processor = await asyncpg.connect(self.processor_url)
        runtime = await asyncpg.connect(self.runtime_url)
        engine = create_async_engine(self.admin_url.replace("postgresql://", "postgresql+asyncpg://", 1))
        authorizer = EconomicDispatchAuthorizer(Settings(
            economic_processor_database_url=self.processor_url,
        ))
        user, other_user, org, other_org, project, other_project = [uuid4() for _ in range(6)]
        claim, task_id = uuid4(), None
        now = datetime.now(timezone.utc)
        try:
            self.assertEqual(await admin.fetchval("SELECT version_num FROM public.alembic_version"),
                             "0011_pre_dispatch_auth")
            self.assertTrue(await admin.fetchval("SELECT current_setting('server_version') LIKE '17.11%'"))
            await admin.execute("INSERT INTO public.users(id) VALUES($1),($2)", user, other_user)
            for org_id in (org, other_org):
                await admin.execute("INSERT INTO public.organizations(id,name) VALUES($1,'E1C1')", org_id)
            await admin.execute("INSERT INTO public.organization_memberships(id,user_id,organization_id,role) "
                                "VALUES($1,$2,$3,'owner'),($4,$5,$6,'owner')",
                                uuid4(), user, org, uuid4(), other_user, other_org)
            for project_id, org_id in ((project, org), (other_project, other_org)):
                await admin.execute("INSERT INTO public.projects(id,organization_id,name) "
                                "VALUES($1,$2,'E1C1')", project_id, org_id)
            cross_project = uuid4()
            await admin.execute("INSERT INTO public.projects(id,organization_id,name) "
                                "VALUES($1,$2,'E1C1-other-project')", cross_project, org)

            task_id = await create_task(admin, user, org, project, claim)
            foreign_claim = uuid4()
            foreign_task_id = await create_task(admin, other_user, other_org, other_project, foreign_claim)
            price_id = await create_price(admin)
            authority_id = uuid4()
            digest = await admin.fetchval("""WITH e AS (SELECT pg_catalog.jsonb_build_object(
              'schema_version','jous.supplier-funding-authority.v1','funding_authority_id',$1::uuid,
              'authority_version',1,'scope','JOUS_GLOBAL','organization_id',NULL,'supplier_id','local',
              'route_id','route-bind','route_version',1,'credential_authority_ref','fixture:jous-account',
              'account_owner','JOUS','cost_bearer','JOUS_BORNE','evidence_type','controlled_fixture',
              'evidence_reference','e1c1:fixture','effective_at',pg_catalog.to_char(
                $2::timestamptz AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'))::text AS canonical)
              INSERT INTO public.supplier_funding_authorities
                (funding_authority_id,authority_version,scope,organization_id,supplier_id,route_id,route_version,
                 credential_authority_ref,account_owner,cost_bearer,evidence_type,evidence_reference,effective_at,
                 canonical_evidence,authority_digest)
              SELECT $1,1,'JOUS_GLOBAL',NULL,'local','route-bind',1,'fixture:jous-account','JOUS',
                'JOUS_BORNE','controlled_fixture','e1c1:fixture',$2,e.canonical,
                pg_catalog.sha256(pg_catalog.convert_to(e.canonical,'UTF8')) FROM e
              RETURNING authority_digest""", authority_id, now)
            snapshot = {"decision_version":"route-decision.v1","logical_model_id":"jous.text.general.v1",
                "logical_model_version":1,"selector_version":"economic.v0","decision_time":now.isoformat(),
                "input_token_bound":1,"output_allowance":1024,"selected":{"route_id":"route-bind",
                "route_version":1,"pricing_version_id":price_id,"estimated_cost":"0.123","currency":"USD"},
                "candidate_evaluations":[{"route_id":"route-bind"}]}
            raw = exact_snapshot_bytes(snapshot)
            insert_decision = INSERT_DECISION.replace(
                "decision_snapshot,snapshot_sha256)",
                "decision_snapshot,snapshot_sha256,funding_authority_id,funding_authority_version,funding_authority_digest)")
            insert_decision = insert_decision.replace("$9,$10)", "$9,$10,$11,$12,$13)")
            await admin.execute(insert_decision, task_id, org, project, user, claim, now, price_id,
                                BILLING_BASIS, raw, hashlib.sha256(raw.encode("utf-8")).digest(),
                                authority_id, 1, digest)
            await admin.execute(insert_decision, foreign_task_id, other_org, other_project, other_user,
                                foreign_claim, now, price_id, BILLING_BASIS, raw,
                                hashlib.sha256(raw.encode("utf-8")).digest(), authority_id, 1, digest)

            async def add_decision(task, decision_org, decision_project, actor, decision_claim,
                                   bound_authority_id=authority_id, bound_digest=digest):
                snapshot_bytes = exact_snapshot_bytes(snapshot)
                await admin.execute(insert_decision, task, decision_org, decision_project, actor,
                    decision_claim, now, price_id, BILLING_BASIS, snapshot_bytes,
                    hashlib.sha256(snapshot_bytes.encode("utf-8")).digest(),
                    bound_authority_id, 1, bound_digest)

            # Same-tenant rows in another project and another task must not be
            # enumerable under the active task's claim.
            cross_project_claim = uuid4()
            cross_project_task = await create_task(admin, user, org, cross_project, cross_project_claim)
            await add_decision(cross_project_task, org, cross_project, user, cross_project_claim)
            unrelated_claim = uuid4()
            unrelated_task = await create_task(admin, user, org, project, unrelated_claim)
            await add_decision(unrelated_task, org, project, user, unrelated_claim)

            # Expiration is tested through the existing database deadline
            # predicate with valid persisted timestamps, not a mocked clock.
            expired_claim = uuid4()
            expired_task = await create_task(admin, user, org, project, expired_claim)
            expired_created_at = now - timedelta(seconds=40)
            expired_deadline = now - timedelta(seconds=1)
            await admin.execute("UPDATE public.tasks SET created_at=$2,dispatch_deadline_at=$3 WHERE id=$1",
                                expired_task, expired_created_at, expired_deadline)
            await add_decision(expired_task, org, project, user, expired_claim)

            async def visible(claim_value):
                async with processor.transaction():
                    if claim_value is not None:
                        await processor.execute("SELECT set_config('jous.dispatch_claim_id',$1,true)",
                                                str(claim_value))
                    tasks = await processor.fetch("SELECT id,organization_id,project_id,actor_user_id,"
                                                  "dispatch_claim_id,dispatch_deadline_at FROM public.tasks")
                    decisions = await processor.fetch("SELECT task_id,organization_id,project_id,actor_user_id,"
                        "dispatch_claim_id,funding_authority_id,funding_authority_version,funding_authority_digest,"
                        "selected_route_id,selected_route_version FROM public.route_decisions")
                    return tasks, decisions

            tasks, decisions = await visible(None)
            self.assertEqual((len(tasks), len(decisions)), (0, 0))
            tasks, decisions = await visible("malformed-claim")
            self.assertEqual((len(tasks), len(decisions)), (0, 0))
            tasks, decisions = await visible(uuid4())
            self.assertEqual((len(tasks), len(decisions)), (0, 0))
            tasks, decisions = await visible(claim)
            self.assertEqual([row["id"] for row in tasks], [task_id])
            self.assertEqual([row["task_id"] for row in decisions], [task_id])
            self.assertEqual(decisions[0]["funding_authority_digest"], digest)
            self.assertNotIn(cross_project_task, [row["id"] for row in tasks])
            self.assertNotIn(cross_project_task, [row["task_id"] for row in decisions])
            self.assertNotIn(unrelated_task, [row["id"] for row in tasks])
            self.assertNotIn(unrelated_task, [row["task_id"] for row in decisions])
            expired_tasks, expired_decisions = await visible(expired_claim)
            self.assertEqual((len(expired_tasks), len(expired_decisions)), (0, 0))
            tasks, decisions = await visible(None)
            self.assertEqual((len(tasks), len(decisions)), (0, 0), "SET LOCAL claim must not leak after commit")

            # Exercise the original 0009 post-UsageEvent visibility anchor
            # functionally, after the pre-dispatch claim has been cleared.
            task_values = dict(await admin.fetchrow("SELECT * FROM public.tasks WHERE id=$1", task_id))
            execution_id = uuid4()
            usage = {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5}
            await admin.execute("""INSERT INTO public.executions
              (id,task_id,organization_id,project_id,actor_user_id,dispatch_claim_id,status,
               response_text,reported_provider_id,usage,usage_status,request_started_at,response_received_at,
               credential_authority_ref)
              VALUES($1,$2,$3,$4,$5,$6,'succeeded','ok','provider-a',$7::jsonb,'available',$8,$8,
               'fixture:jous-account')""", execution_id, task_id, org, project, user, claim,
              json.dumps(usage), now)
            from jous_api.usage_events import normalize_execution
            execution = SimpleNamespace(id=execution_id, task_id=task_id, organization_id=org,
                project_id=project, actor_user_id=user, dispatch_claim_id=claim,
                usage_status="available", usage=usage, reported_provider_id="provider-a",
                response_received_at=now, request_started_at=now, recorded_at=now,
                credential_authority_ref="fixture:jous-account")
            decision = SimpleNamespace(task_id=task_id, dispatch_claim_id=claim,
                organization_id=org, project_id=project, actor_user_id=user,
                logical_model_id="jous.text.general.v1", logical_model_version=1,
                selected_route_id="route-bind", selected_route_version=1, pricing_version_id=price_id)
            route = SimpleNamespace(route_id="route-bind", supplier_id="local",
                underlying_provider="provider-a")
            event = normalize_execution(SimpleNamespace(**task_values), execution,
                                        route_decision=decision, dispatch_route=route)
            event_columns = ("usage_event_id", "organization_id", "project_id", "actor_user_id", "task_id",
                "dispatch_claim_id", "execution_id", "route_decision_id", "logical_model_id",
                "logical_model_version", "route_id", "route_version", "supplier_id", "underlying_provider",
                "reported_provider_id", "input_tokens", "output_tokens", "total_tokens", "cached_input_tokens",
                "reasoning_tokens", "usage_status", "source_type", "source_reference", "source_revision",
                "observed_at", "normalizer_version", "canonical_payload", "evidence_sha256",
                "supersedes_usage_event_id")
            await admin.execute("INSERT INTO public.usage_events ("+",".join(event_columns)+") VALUES ("+
                ",".join(f"${i}" for i in range(1,len(event_columns)+1))+")",
                *[getattr(event, name) for name in event_columns])
            async with processor.transaction():
                post_usage_decision = await processor.fetch(
                    "SELECT task_id FROM public.route_decisions WHERE task_id=$1", task_id)
            self.assertEqual([row["task_id"] for row in post_usage_decision], [task_id])

            # Run the frozen post-execution economic path from this same
            # UsageEvent: receipt derivation followed by balanced ledger post.
            from sqlalchemy.engine import make_url
            from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
            from jous_api.economic_receipts import derive_and_persist_economic_receipt
            from jous_api.economic_ledger_posting import post_economic_receipt
            receipt_engine = create_async_engine(make_url(self.processor_url).set(
                drivername="postgresql+asyncpg"), echo=False, hide_parameters=True)
            try:
                async with AsyncSession(receipt_engine) as receipt_session:
                    receipt = await derive_and_persist_economic_receipt(receipt_session, event.usage_event_id)
                    self.assertEqual(receipt["cost_bearer"], "JOUS_BORNE")
                    posting = await post_economic_receipt(receipt_session, receipt["economic_receipt_id"])
                    self.assertEqual(posting.status, "POSTED")
                    self.assertEqual(posting.entry_count, 2)
                    self.assertTrue(posting.created)
                self.assertEqual(await processor.fetchval(
                    "SELECT count(*) FROM public.ledger_transactions WHERE economic_receipt_id=$1",
                    receipt["economic_receipt_id"]), 1)
                self.assertEqual(await processor.fetchval(
                    "SELECT count(*) FROM public.ledger_entries WHERE ledger_transaction_id=$1",
                    posting.ledger_transaction_id), 2)
            finally:
                await receipt_engine.dispose()

            async def insert_authority(*, owner, bearer, credential_ref, scope="JOUS_GLOBAL", authority_org=None):
                new_id = uuid4()
                canonical = await admin.fetchval("""SELECT pg_catalog.jsonb_build_object(
                  'schema_version','jous.supplier-funding-authority.v1','funding_authority_id',$1::uuid,
                  'authority_version',1,'scope',$2::text,'organization_id',$3::uuid,'supplier_id','local',
                  'route_id','route-bind','route_version',1,'credential_authority_ref',$4::text,
                  'account_owner',$5::text,'cost_bearer',$6::text,'evidence_type','controlled_fixture',
                  'evidence_reference','e1c1:boundary','effective_at',pg_catalog.to_char(
                    $7::timestamptz AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'))::text""",
                  new_id, scope, authority_org, credential_ref, owner, bearer, now)
                new_digest = await admin.fetchval("""INSERT INTO public.supplier_funding_authorities
                  (funding_authority_id,authority_version,scope,organization_id,supplier_id,route_id,route_version,
                   credential_authority_ref,account_owner,cost_bearer,evidence_type,evidence_reference,effective_at,
                   canonical_evidence,authority_digest)
                  VALUES($1,1,$2,$3,'local','route-bind',1,$4,$5,$6,'controlled_fixture',
                    'e1c1:boundary',$7,$8,pg_catalog.sha256(pg_catalog.convert_to($8,'UTF8')))
                  RETURNING authority_digest""", new_id, scope, authority_org, credential_ref, owner, bearer,
                  now, canonical)
                return new_id, bytes(new_digest)

            async def denied_authorization(bound_authority_id, bound_digest, *, decision_org=org,
                                           decision_project=project, actor=user):
                test_claim = uuid4()
                test_task = await create_task(admin, actor, decision_org, decision_project, test_claim)
                await add_decision(test_task, decision_org, decision_project, actor, test_claim,
                                   bound_authority_id, bound_digest)
                return await authorizer.authorize(DispatchAuthorizationRequest(
                    task_id=test_task, organization_id=decision_org, project_id=decision_project,
                    actor_user_id=actor, dispatch_claim_id=test_claim,
                    funding_authority_id=bound_authority_id, funding_authority_version=1,
                    funding_authority_digest=bound_digest, route_id="route-bind", route_version=1,
                    supplier_id="local", underlying_provider="provider-a"))

            customer_authority_id, customer_digest = await insert_authority(
                owner="CUSTOMER", bearer="CUSTOMER_DIRECT", credential_ref="fixture:customer-account",
                scope="ORGANIZATION", authority_org=org)
            customer_denial = await denied_authorization(customer_authority_id, customer_digest)
            self.assertFalse(customer_denial.authorized)
            self.assertIsNone(customer_denial.credential_authority_ref)
            self.assertNotIn("CUSTOMER_DIRECT", repr(customer_denial))

            missing_ref_authority_id, missing_ref_digest = await insert_authority(
                owner="JOUS", bearer="JOUS_BORNE", credential_ref=None)
            missing_ref_denial = await denied_authorization(missing_ref_authority_id, missing_ref_digest)
            self.assertFalse(missing_ref_denial.authorized)
            self.assertIsNone(missing_ref_denial.credential_authority_ref)
            self.assertTrue(await admin.fetchval("SELECT credential_authority_ref IS NULL FROM "
                "public.supplier_funding_authorities WHERE funding_authority_id=$1", missing_ref_authority_id))

            success = await authorizer.authorize(DispatchAuthorizationRequest(
                task_id=task_id, organization_id=org, project_id=project, actor_user_id=user,
                dispatch_claim_id=claim, funding_authority_id=authority_id,
                funding_authority_version=1, funding_authority_digest=bytes(digest),
                route_id="route-bind", route_version=1, supplier_id="local", underlying_provider="provider-a"))
            self.assertTrue(success.authorized)
            self.assertEqual(success.credential_authority_ref, "fixture:jous-account")
            for changes in (
                {"funding_authority_version":2}, {"funding_authority_digest":b"x"*32},
                {"route_id":"other-route"}, {"supplier_id":"other-supplier"},
                {"organization_id":other_org}, {"project_id":other_project},
            ):
                values = dict(task_id=task_id, organization_id=org, project_id=project, actor_user_id=user,
                    dispatch_claim_id=claim, funding_authority_id=authority_id,
                    funding_authority_version=1, funding_authority_digest=bytes(digest),
                    route_id="route-bind", route_version=1, supplier_id="local", underlying_provider="provider-a")
                values.update(changes)
                denied = await authorizer.authorize(DispatchAuthorizationRequest(**values))
                self.assertFalse(denied.authorized, changes)

            self.assertFalse(await admin.fetchval("SELECT has_column_privilege('jous_runtime',"
                "'public.supplier_funding_authorities','cost_bearer','SELECT')"))
            self.assertTrue(await admin.fetchval("SELECT has_column_privilege('jous_runtime',"
                "'public.route_decisions','funding_authority_id','SELECT')"))
            self.assertFalse(await admin.fetchval("SELECT has_table_privilege('jous_runtime','public.tasks','SELECT')"))
            self.assertFalse(await admin.fetchval("SELECT has_table_privilege('jous_economic_processor',"
                "'public.tasks','SELECT')"))
            self.assertTrue(await admin.fetchval("SELECT has_column_privilege('jous_economic_processor',"
                "'public.tasks','dispatch_claim_id','SELECT')"))
            self.assertFalse(await admin.fetchval("SELECT has_column_privilege('jous_economic_processor',"
                "'public.tasks','prompt','SELECT')"))
            self.assertFalse(await admin.fetchval("SELECT pg_catalog.pg_has_role('jous_runtime',"
                "'jous_economic_processor','MEMBER')"))
            self.assertFalse(await admin.fetchval("SELECT rolbypassrls FROM pg_roles "
                "WHERE rolname='jous_economic_processor'"))
            self.assertEqual(await admin.fetchval("SELECT count(*) FROM pg_catalog.pg_proc p "
                "JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' "
                "AND p.proname IN ('pre_dispatch_authorize','economic_dispatch_authorize')"), 0)
            policy = await admin.fetchval("SELECT pg_catalog.pg_get_expr(polqual,polrelid) FROM pg_catalog.pg_policy "
                "WHERE polname='jous_route_decisions_economic_select'")
            self.assertIn("usage_events", policy)
            policies = await admin.fetch("SELECT polname FROM pg_catalog.pg_policy WHERE polrelid="
                "'public.route_decisions'::regclass ORDER BY polname")
            self.assertIn("jous_route_decisions_economic_select", [row["polname"] for row in policies])

            async with engine.begin() as connection:
                def downgrade(sync_connection):
                    config = Config(str(ROOT / "services/api/alembic.ini"))
                    config.attributes["connection"] = sync_connection
                    command.downgrade(config, "0010_reconciliation_evidence")
                await connection.run_sync(downgrade)
            self.assertFalse(await admin.fetchval("SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_policy "
                "WHERE polname='jous_route_decisions_pre_dispatch_economic_select')"))
            self.assertFalse(await admin.fetchval("SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_policy "
                "WHERE polname='jous_tasks_economic_processor_dispatch_claim_select')"))
            self.assertFalse(await admin.fetchval("SELECT has_column_privilege('jous_economic_processor',"
                "'public.tasks','dispatch_claim_id','SELECT')"))
            self.assertTrue(await admin.fetchval("SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_policy "
                "WHERE polname='jous_route_decisions_economic_select')"))
            async with engine.begin() as connection:
                def reupgrade(sync_connection):
                    config = Config(str(ROOT / "services/api/alembic.ini"))
                    config.attributes["connection"] = sync_connection
                    command.upgrade(config, "0011_pre_dispatch_auth")
                await connection.run_sync(reupgrade)
            self.assertEqual(await admin.fetchval("SELECT version_num FROM public.alembic_version"),
                             "0011_pre_dispatch_auth")
        finally:
            await authorizer.dispose()
            await runtime.close()
            await processor.close()
            await admin.close()
            await engine.dispose()


if __name__ == "__main__":
    unittest.main()
