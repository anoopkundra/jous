"""Append-only task storage. Each unit owns one short authorized transaction."""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4
import hashlib
from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert
from fastapi import HTTPException
from .access import AccessService
from .task_permissions import authorize_project
from .task_models import Task, Execution
from .models import ProviderConnection, ProviderDataTransmissionAuthorization
from .task_context import canonical, bounded, validate_claim
from .usage_events import normalize_execution, persist_usage_event
from sqlalchemy import text
from types import SimpleNamespace


def request_hash(data, *, selected_route_id=None):
    # Bind idempotency to Jous's persisted selection, never the client's
    # compatibility route hint.
    return hashlib.sha256(canonical({'schema_version':'jous.task.request.v1','prompt': data.prompt, 'task_context': data.task_context,
        'logical_model_id': data.logical_model_id,
        'route_id': selected_route_id if selected_route_id is not None else data.route_id})).digest()


class TaskDetailDTO(dict):
    """Explicit safe detail projection; never ORM serialization."""


class TaskSummaryDTO(dict):
    """Bounded list projection; no response/context/usage payload."""


class SubmissionResult(dict):
    def __init__(self, value, status, *, economic_usage_event_id=None):
        super().__init__(value)
        self.http_status = status
        self.economic_usage_event_id = economic_usage_event_id


def dto(task, outcome=None, *, now=None):
    now = now or datetime.now(timezone.utc)
    status = outcome.status if outcome else ('unknown' if now >= task.dispatch_deadline_at else 'claimed')
    return TaskDetailDTO({'id': str(task.id), 'project_id': str(task.project_id), 'prompt': task.prompt,
        'logical_model_id': task.logical_model_id, 'supplier': task.supplier_id,
        'native_model': task.supplier_native_model_id, 'status': status,
        'created_at': task.created_at.isoformat(), 'execution': None if outcome is None else {
            'id': str(outcome.id), 'status': outcome.status, 'response_text': outcome.response_text,
            'reported_model_id': outcome.reported_model_id, 'reported_provider_id': outcome.reported_provider_id,
            'finish_reason': outcome.finish_reason, 'usage': outcome.usage, 'usage_status': outcome.usage_status,
            'error_code': outcome.error_code, 'recorded_at': outcome.recorded_at.isoformat()}})


class SQLTaskStore:
    def __init__(self, database): self.database = database

    @asynccontextmanager
    async def unit(self, principal, project_id, *, execute=False):
        async with self.database.scoped_transaction() as session:
            access = AccessService(session)
            identity = await access.resolve(principal)
            project = await authorize_project(access, identity, project_id, execute=execute)
            yield SQLUnit(session, project, identity.user_id)


class SQLUnit:
    def __init__(self, session, project, actor):
        self.session, self.project, self.actor = session, project, actor

    def scope(self):
        return (Task.organization_id == self.project.organization_id, Task.project_id == self.project.id)

    async def existing(self, key):
        return await self.session.scalar(select(Task).where(*self.scope(), Task.actor_user_id == self.actor,
                                                            Task.client_request_id == key))

    async def task(self, task_id):
        task = await self.session.scalar(select(Task).where(*self.scope(), Task.id == task_id))
        if task is None: raise HTTPException(404, 'Task unavailable')
        return task

    async def outcome(self, task):
        return await self.session.scalar(select(Execution).where(Execution.task_id == task.id,
            Execution.organization_id == self.project.organization_id, Execution.project_id == self.project.id))

    async def openai_connection_binding(self, organization_id, *, connection_id=None,
                                        authorization_id=None):
        """Return one active org connection and its unrevoked dual-purpose grant."""
        from .provider_data_transmission import OPENAI_INPUT_COUNT, OPENAI_RESPONSES_EXECUTION
        query = select(ProviderConnection).where(
            ProviderConnection.organization_id == organization_id,
            ProviderConnection.provider_id == "openai",
            ProviderConnection.authorization_type == "API_KEY",
            ProviderConnection.status == "ACTIVE")
        if connection_id is not None:
            query = query.where(ProviderConnection.id == connection_id)
        connections = (await self.session.scalars(query.order_by(ProviderConnection.id).limit(2))).all()
        if len(connections) != 1:
            return None, None
        connection = connections[0]
        grant_query = select(ProviderDataTransmissionAuthorization).where(
            ProviderDataTransmissionAuthorization.organization_id == organization_id,
            ProviderDataTransmissionAuthorization.connection_id == connection.id,
            ProviderDataTransmissionAuthorization.revoked_at.is_(None))
        if authorization_id is not None:
            grant_query = grant_query.where(ProviderDataTransmissionAuthorization.id == authorization_id)
        grants = (await self.session.scalars(grant_query.order_by(
            ProviderDataTransmissionAuthorization.authorization_version.desc()).limit(2))).all()
        if (len(grants) != 1 or not {OPENAI_INPUT_COUNT, OPENAI_RESPONSES_EXECUTION} <= grants[0].purposes):
            return None, None
        return connection, grants[0]

    async def openai_route_candidate(self, organization_id, at):
        """Return only the exact qualified route's bound safe candidate inputs."""
        from .openai_route_qualification import OPENAI_ROUTE_QUALIFICATION, openai_reference_pricing_is_qualified
        from .server_route_selection import _pricing
        connection, grant = await self.openai_connection_binding(organization_id)
        if connection is None:
            return None
        route = OPENAI_ROUTE_QUALIFICATION
        price_row, funding_rows = await self.route_economic_inputs(
            route.route_id, route.route_version, organization_id, at)
        price = _pricing(price_row)
        if (not openai_reference_pricing_is_qualified(price, at=at)
                or len(funding_rows) != 1
                or funding_rows[0].get("scope") != "ORGANIZATION"
                or funding_rows[0].get("organization_id") != organization_id
                or funding_rows[0].get("supplier_id") != "openai"
                or funding_rows[0].get("credential_authority_ref") !=
                   f"customer-provider-connection:{connection.id}:v{connection.credential_version}"):
            return None
        return connection, grant, price_row, funding_rows[0]

    async def route_economic_inputs(self, route_id, route_version, organization_id, at):
        """Read reviewed price and opaque route funding bindings only.

        The runtime projection deliberately excludes account_owner and
        cost_bearer; E1C's processor authorization remains the authority for
        bearer/account semantics.
        """
        pricing = (await self.session.execute(text("""SELECT
            p.pricing_version_id,p.route_id,p.route_version,p.service_tier,p.currency,
            p.billing_basis,p.input_price_per_1m,p.cached_input_price_per_1m,p.output_price_per_1m,
            p.provider_fee_applicable,p.provider_request_fee_usd,
            p.gateway_fee_applicable,p.gateway_request_fee_usd,p.fee_basis_verified,
            p.source_type,p.source_evidence_id,p.reviewed_at,p.effective_from,p.valid_until,
            p.pricing_status,FALSE AS revoked
          FROM public.route_pricing_versions p
          WHERE p.route_id=:route_id AND p.route_version=:route_version
            AND p.pricing_status='approved' AND p.effective_from<=:at AND :at<p.valid_until
            AND NOT EXISTS (SELECT 1 FROM public.route_pricing_revocations r
                            WHERE r.pricing_version_id=p.pricing_version_id)
          ORDER BY p.effective_from DESC,p.pricing_version_id
          LIMIT 2"""), {"route_id": route_id, "route_version": route_version, "at": at})).mappings().all()
        funding = (await self.session.execute(text("""SELECT
            funding_authority_id,authority_version,authority_digest,scope,organization_id,
            supplier_id,route_id,route_version,credential_authority_ref
          FROM public.supplier_funding_authorities
          WHERE route_id=:route_id AND route_version=:route_version
            AND credential_authority_ref IS NOT NULL
            AND length(pg_catalog.btrim(credential_authority_ref))>0
            AND (scope='JOUS_GLOBAL' OR (scope='ORGANIZATION' AND organization_id=:organization_id))
          ORDER BY authority_version DESC,funding_authority_id
          LIMIT 2"""), {"route_id": route_id, "route_version": route_version,
                         "organization_id": organization_id})).mappings().all()
        # Overlapping approved prices or multiple applicable funding records
        # are ambiguous; never resolve them by selecting an arbitrary row.
        return (pricing[0] if len(pricing) == 1 else None), [dict(row) for row in funding]

    async def persist_route_decision(self, task, selection):
        from .server_route_selection import decision_insert_values
        values = decision_insert_values(task, selection)
        await self.session.execute(text("""INSERT INTO public.route_decisions
          (task_id,organization_id,project_id,actor_user_id,dispatch_claim_id,
           decision_version,selector_version,logical_model_id,logical_model_version,decided_at,
           pricing_version_id,selected_route_id,selected_route_version,service_tier,currency,
           billing_basis,input_token_bound,output_allowance,estimated_cost_usd,
           decision_snapshot,snapshot_sha256,funding_authority_id,
           funding_authority_version,funding_authority_digest,
           customer_price_authority_id,customer_price_authority_version,
           customer_price_authority_digest,customer_effective_cost_usd)
          VALUES (:task_id,:organization_id,:project_id,:actor_user_id,:dispatch_claim_id,
           :decision_version,:selector_version,:logical_model_id,:logical_model_version,:decided_at,
           :pricing_version_id,:selected_route_id,:selected_route_version,:service_tier,:currency,
           :billing_basis,:input_token_bound,:output_allowance,:estimated_cost_usd,
           :decision_snapshot,:snapshot_sha256,:funding_authority_id,
           :funding_authority_version,:funding_authority_digest,
           :customer_price_authority_id,:customer_price_authority_version,
           :customer_price_authority_digest,:customer_effective_cost_usd)"""), values)

    async def customer_commercial_price_inputs(
        self, organization_id, project_id, logical_model_id, logical_model_version,
        supplier_id, route_id, route_version, at,
    ):
        """Read only server-approved commercial schedules/events for one exact candidate."""
        from .customer_commercial_price_authority import (
            CommercialAuthorityKind, CommercialEvidenceType, CustomerCommercialPriceVersion,
            PriceAuthorityEvent, PriceEventKind, PriceIdentity,
        )
        prices = (await self.session.execute(text("""SELECT
            authority_id,authority_version,authority_digest,organization_id,project_id,
            logical_model_id,logical_model_version,supplier_id,route_id,route_version,
            supply_authority,authority_kind,service_tier,billing_basis,currency,
            input_rate_per_million,cached_input_rate_per_million,output_rate_per_million,
            request_fee_applicable,customer_request_fee_usd,fee_basis_verified,
            source_id,source_version,evidence_type,evidence_reference,evidence_digest,
            approval_status,approved_by,approved_at,effective_from,valid_until,created_at
          FROM public.customer_commercial_price_versions
          WHERE organization_id=:organization_id AND (project_id IS NULL OR project_id=:project_id)
            AND logical_model_id=:logical_model_id AND logical_model_version=:logical_model_version
            AND supplier_id=:supplier_id AND route_id=:route_id AND route_version=:route_version
          ORDER BY project_id NULLS FIRST,effective_from,authority_id,authority_version"""), {
              "organization_id": organization_id, "project_id": project_id,
              "logical_model_id": logical_model_id, "logical_model_version": logical_model_version,
              "supplier_id": supplier_id, "route_id": route_id, "route_version": route_version,
          })).mappings().all()
        if not prices:
            return (), ()
        def hexdigest(value):
            return bytes(value).hex()
        versions = tuple(CustomerCommercialPriceVersion(
            identity=PriceIdentity(
                authority_id=str(row["authority_id"]), version=row["authority_version"],
                organization_id=str(row["organization_id"]),
                project_id=None if row["project_id"] is None else str(row["project_id"]),
                logical_model_id=row["logical_model_id"], logical_model_version=row["logical_model_version"],
                supplier_id=row["supplier_id"], route_id=row["route_id"], route_version=row["route_version"],
                supply_authority=row["supply_authority"],
                authority_kind=CommercialAuthorityKind(row["authority_kind"])),
            service_tier=row["service_tier"], billing_basis=row["billing_basis"], currency=row["currency"],
            input_rate_per_million=row["input_rate_per_million"],
            cached_input_rate_per_million=row["cached_input_rate_per_million"],
            output_rate_per_million=row["output_rate_per_million"],
            request_fee_usd=row["customer_request_fee_usd"],
            request_fee_applicable=row["request_fee_applicable"], fee_basis_verified=row["fee_basis_verified"],
            source_id=row["source_id"], source_version=row["source_version"],
            evidence_reference=row["evidence_reference"], evidence_digest=hexdigest(row["evidence_digest"]),
            evidence_type=CommercialEvidenceType(row["evidence_type"]),
            approved=row["approval_status"] == "APPROVED", approved_by=row["approved_by"],
            approved_at=row["approved_at"], effective_from=row["effective_from"],
            valid_until=row["valid_until"], created_at=row["created_at"],
            authority_digest=hexdigest(row["authority_digest"]),
        ) for row in prices)
        events_rows = (await self.session.execute(text("""SELECT
            e.event_id,e.authority_id,e.authority_version,e.authority_digest,e.event_kind,e.occurred_at,
            e.replacement_authority_id,e.replacement_authority_version,e.replacement_authority_digest,
            e.effective_boundary,e.dispatch_honor_until,e.evidence_reference,e.evidence_digest
          FROM public.customer_commercial_price_events e
          JOIN public.customer_commercial_price_versions v
            ON v.authority_id=e.authority_id AND v.authority_version=e.authority_version
          WHERE v.organization_id=:organization_id AND v.logical_model_id=:logical_model_id
            AND v.logical_model_version=:logical_model_version AND v.supplier_id=:supplier_id
            AND v.route_id=:route_id AND v.route_version=:route_version
            AND (v.project_id IS NULL OR v.project_id=:project_id)"""), {
              "organization_id": organization_id, "logical_model_id": logical_model_id,
              "logical_model_version": logical_model_version, "supplier_id": supplier_id,
              "route_id": route_id, "route_version": route_version, "project_id": project_id,
          })).mappings().all()
        events = tuple(PriceAuthorityEvent(
            event_id=str(row["event_id"]), kind=PriceEventKind(row["event_kind"]),
            authority_id=str(row["authority_id"]), authority_version=row["authority_version"],
            authority_digest=hexdigest(row["authority_digest"]), occurred_at=row["occurred_at"],
            evidence_reference=row["evidence_reference"], evidence_digest=hexdigest(row["evidence_digest"]),
            replacement_id=None if row["replacement_authority_id"] is None else str(row["replacement_authority_id"]),
            replacement_version=row["replacement_authority_version"],
            replacement_digest=None if row["replacement_authority_digest"] is None else hexdigest(row["replacement_authority_digest"]),
            effective_boundary=row["effective_boundary"], dispatch_honor_until=row["dispatch_honor_until"],
        ) for row in events_rows)
        return versions, events

    async def dispatch_context(self, task):
        """Read the exact persisted decision and bound non-secret authority in the auth transaction."""
        result = await self.session.execute(text("""SELECT
            d.task_id,d.organization_id,d.project_id,d.actor_user_id,d.dispatch_claim_id,
           d.logical_model_id,d.logical_model_version,d.selected_route_id,d.selected_route_version,
           d.pricing_version_id,d.funding_authority_id,d.funding_authority_version,d.funding_authority_digest,
           d.decision_snapshot,d.snapshot_sha256,
            p.pricing_version_id AS pricing_authority_id,p.route_id AS pricing_route_id,
            p.route_version AS pricing_route_version,p.pricing_status,
            EXISTS (SELECT 1 FROM public.route_pricing_revocations x
                    WHERE x.pricing_version_id=d.pricing_version_id) AS pricing_is_revoked,
            a.scope AS authority_scope,a.organization_id AS authority_organization_id,
            a.supplier_id AS authority_supplier_id,a.route_id AS authority_route_id,
            a.route_version AS authority_route_version,a.credential_authority_ref,
            a.authority_digest AS authority_digest
          FROM public.route_decisions d
          LEFT JOIN public.supplier_funding_authorities a
            ON a.funding_authority_id=d.funding_authority_id
           AND a.authority_version=d.funding_authority_version
          LEFT JOIN public.route_pricing_versions p
            ON p.pricing_version_id=d.pricing_version_id AND p.route_id=d.selected_route_id
           AND p.route_version=d.selected_route_version AND p.service_tier=d.service_tier
           AND p.currency=d.currency AND p.billing_basis=d.billing_basis
         WHERE d.task_id=:task_id"""), {"task_id": task.id})
        row = result.mappings().one_or_none()
        if row is None:
            return None, None
        try:
            snapshot_text = row["decision_snapshot"]
            from .auto_dispatch_continuity import verify_snapshot_digest
            snapshot = verify_snapshot_digest(snapshot_text, row["snapshot_sha256"])
            task_evidence = task.request_parameters.get("admission_authority")
            task_digest = None if task_evidence is None else task_evidence.get("evidence_sha256")
            decision_digest = snapshot.get("admission_evidence_sha256")
            if (task_digest is None) != (decision_digest is None) or task_digest != decision_digest:
                return None, None
            from .auto_dispatch_continuity import validate_provenance
            auto_provenance = validate_provenance(task.request_parameters, snapshot)
        except (AttributeError, TypeError, ValueError, UnicodeError):
            return None, None
        decision = {name: row[name] for name in (
            "task_id","organization_id","project_id","actor_user_id","dispatch_claim_id",
            "logical_model_id","logical_model_version","selected_route_id","selected_route_version",
            "pricing_version_id","funding_authority_id","funding_authority_version","funding_authority_digest")}
        decision.update({name: row[name] for name in (
            "pricing_authority_id","pricing_route_id","pricing_route_version","pricing_status","pricing_is_revoked")})
        if auto_provenance is not None:
            decision["auto_continuity"] = auto_provenance[0]
            decision["auto_member"] = auto_provenance[1]
        authority = None
        if row["funding_authority_id"] is not None:
            authority = {
                "funding_authority_id": row["funding_authority_id"],
                "authority_version": row["funding_authority_version"],
                "authority_digest": row["authority_digest"],
                "scope": row["authority_scope"],
                "organization_id": row["authority_organization_id"],
                "supplier_id": row["authority_supplier_id"],
                "route_id": row["authority_route_id"],
                "route_version": row["authority_route_version"],
                "credential_authority_ref": row["credential_authority_ref"],
            }
        return decision, authority

    async def claim(self, values):
        validate_claim(values)
        for name, maximum in [('context_package',32768),('request_parameters',8192),('token_bound_evidence',8192)]:
            bounded(values[name], maximum)
        result = await self.session.scalar(insert(Task).values(**values).on_conflict_do_nothing(
            constraint='uq_tasks_request').returning(Task.id))
        if result is None:
            return await self.existing(values['client_request_id']), False
        return await self.task(result), True

    async def finalize(self, task, outcome):
        from dataclasses import asdict
        values = asdict(outcome)
        if values['usage'] is not None: bounded(values['usage'],8192)
        if outcome.request_started_at is not None and not task.created_at <= outcome.request_started_at < task.dispatch_deadline_at:
            raise ValueError('Invalid dispatch timestamp')
        row = Execution(id=uuid4(), task_id=task.id, organization_id=task.organization_id,
            project_id=task.project_id, actor_user_id=self.actor, dispatch_claim_id=task.dispatch_claim_id, **values)
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        decision_row = (await self.session.execute(text("""SELECT task_id,organization_id,project_id,
            actor_user_id,dispatch_claim_id,logical_model_id,logical_model_version,
            selected_route_id,selected_route_version FROM public.route_decisions WHERE task_id=:task_id"""),
            {"task_id": task.id})).mappings().one_or_none()
        decision = SimpleNamespace(**decision_row) if decision_row is not None else None
        dispatch_route = None
        if decision is not None:
            from jous_supply.registry import resolve
            dispatch_route = resolve(task.logical_model_id, decision.selected_route_id)
        event = normalize_execution(task, row, route_decision=decision, dispatch_route=dispatch_route)
        await persist_usage_event(self.session, event)
        return event.usage_event_id

    async def page(self, limit, after):
        stmt = select(Task).where(*self.scope())
        if after:
            anchor = await self.task(after)
            stmt = stmt.where(tuple_(Task.created_at,Task.id) > tuple_(anchor.created_at,anchor.id))
        rows = (await self.session.scalars(stmt.order_by(Task.created_at,Task.id).limit(limit+1))).all()
        result = []
        for t in rows[:limit]:
            outcome = await self.outcome(t)
            result.append(TaskSummaryDTO(id=str(t.id),project_id=str(t.project_id),prompt_preview=t.prompt[:256],
                status=outcome.status if outcome else ('unknown' if datetime.now(timezone.utc)>=t.dispatch_deadline_at else 'claimed'),
                created_at=t.created_at.isoformat()))
        return {'tasks':result,'next_cursor': str(rows[limit-1].id) if len(rows)>limit else None}
