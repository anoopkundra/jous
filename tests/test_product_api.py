"""Product HTTP boundary tests with deterministic identity and persistence doubles."""
from datetime import datetime, timezone
from decimal import Decimal
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock
from uuid import uuid4

from jous_api.config import Settings
from jous_api.dependencies import get_access_service
from jous_api.identity import AccessDenied, RequestIdentity, VerifiedPrincipal
from jous_api.product_api import service
from jous_api.product_app import create_product_app


async def call(app, path="/api/me", method="GET", token="valid", body=None, headers=(), query=""):
    raw = json.dumps(body).encode() if body is not None and not isinstance(body, bytes) else body or b""
    request_headers = list(headers)
    if token is not None: request_headers.append((b"authorization", ("Bearer " + token).encode()))
    if method == "POST" and not any(k == b"content-type" for k, _ in headers):
        request_headers.append((b"content-type", b"application/json"))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
             "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": query.encode(),
             "headers": request_headers, "server": ("test", 80), "client": ("test", 1)}
    messages = []; delivered = False
    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": raw, "more_body": False}
        return {"type": "http.disconnect"}
    async def send(message): messages.append(message)
    await app(scope, receive, send)
    start = next(m for m in messages if m["type"] == "http.response.start")
    response = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return start["status"], json.loads(response) if response else None, dict(start["headers"])


class ProductApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.app = create_product_app(Settings(environment="test"))
        self.user, self.org, self.project_id = uuid4(), uuid4(), uuid4()
        async def verify(token):
            if token in ("invalid", "expired"): raise AccessDenied(401)
            return VerifiedPrincipal("approved", token)
        self.app.state.credential_verifier = SimpleNamespace(verify=verify)
        self.access = AsyncMock()
        async def resolve(principal):
            if principal.subject in ("unknown", "inactive"): raise AccessDenied(401)
            return RequestIdentity(self.user)
        self.access.resolve.side_effect = resolve
        self.app.dependency_overrides[get_access_service] = lambda: self.access
        self.projects = AsyncMock()
        self.projects.me.return_value = {"user_id": self.user, "organization": {"id": self.org, "name": "My organization"}}
        now = datetime.now(timezone.utc)
        self.project = dict(id=self.project_id, organization_id=self.org, name="My First Project", description=None, status="active", created_at=now, updated_at=now)
        self.projects.create.return_value = self.project
        self.projects.read.return_value = self.project
        self.projects.list.return_value = {"projects": [self.project], "next_cursor": None}
        self.app.dependency_overrides[service] = lambda: self.projects
        self.usage_id = uuid4()
        self.source_rows = [{
            "task_id": uuid4(), "execution_id": uuid4(), "execution_status": "succeeded",
            "dispatch_started_at": datetime.now(timezone.utc),
            "usage_event_id": self.usage_id, "usage_status": "AVAILABLE",
            "input_tokens": 12, "output_tokens": 4, "total_tokens": 16,
            "logical_model_id": "jous.text.general.v1", "supplier_id": "supplier",
            "underlying_provider": "provider", "reported_provider_id": None, "route_id": "route",
        }]
        self.projects.session = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(
            mappings=lambda: SimpleNamespace(all=lambda: self.source_rows))))
        self.processor = AsyncMock()
        self.processor.read_project_economics.return_value = [{
            "usage_event_id": self.usage_id, "assessment_status": "COMPUTED",
            "computed_usage_cost_usd": Decimal("0.000012"), "cost_bearer": "JOUS_BORNE",
        }]
        self.app.state.economic_post_execution_processor = self.processor

    async def test_valid_mapped_identity(self):
        status, value, headers = await call(self.app)
        self.assertEqual(status, 200)
        self.assertEqual(value["user_id"], str(self.user))
        self.assertEqual(headers[b"cache-control"], b"private, no-store")
        self.access.resolve.assert_awaited_once()

    async def test_invalid_expired_unknown_inactive_identity(self):
        for token in (None, "invalid", "expired", "unknown", "inactive"):
            with self.subTest(token=token): self.assertEqual((await call(self.app, token=token))[0], 401)
        self.projects.me.assert_not_awaited()

    async def test_list_create_read_and_no_tenant_header_authority(self):
        self.assertEqual((await call(self.app, "/api/projects"))[0], 200)
        status, value, _ = await call(self.app, "/api/projects", "POST", body={"name": " My First Project "},
                                      headers=[(b"x-organization-id", str(uuid4()).encode())])
        self.assertEqual(status, 201)
        self.assertEqual(value["id"], str(self.project_id))
        identity, data = self.projects.create.call_args.args
        self.assertEqual(identity.user_id, self.user)
        self.assertEqual(data.name, "My First Project")
        self.assertFalse(hasattr(data, "organization_id"))
        self.assertEqual((await call(self.app, "/api/projects/" + str(self.project_id)))[0], 200)

    async def test_invalid_input_and_unknown_fields(self):
        for data in ({"name": ""}, {"name": "x", "organization_id": str(self.org)},
                     {"name": "x", "description": "x" * 2001}, {"name": "x\n"}, {"name": "x", "owner": "me"}):
            self.assertEqual((await call(self.app, "/api/projects", "POST", body=data))[0], 422)
        self.assertEqual((await call(self.app, "/api/projects", "POST", body=b"x" * 16385))[0], 413)
        self.assertEqual((await call(self.app, "/api/projects", "POST", body=b"bad"))[0], 422)
        self.assertEqual((await call(self.app, "/api/projects", "POST", body={}, headers=[(b"content-type", b"text/plain")]))[0], 415)
        self.projects.create.assert_not_awaited()

    async def test_query_pagination_and_tenant_spoof_rejection(self):
        for query in ("limit=0", "limit=101", "after=bad", "organization_id=" + str(self.org)):
            self.assertEqual((await call(self.app, "/api/projects", query=query))[0], 422)
        self.assertEqual((await call(self.app, "/api/projects", query="limit=1&after=" + str(uuid4())))[0], 200)

    async def test_project_denial_does_not_reveal_existence(self):
        self.projects.read.side_effect = AccessDenied()
        values = [(await call(self.app, "/api/projects/" + str(uuid4())))[:2] for _ in range(2)]
        self.assertEqual(values[0][0], 404)
        self.assertEqual(values[0][1]["error"], values[1][1]["error"])

    async def test_project_economics_uses_authorized_server_scope_and_strict_dto(self):
        self.projects.read.return_value = SimpleNamespace(id=self.project_id, organization_id=self.org)
        status, value, _ = await call(self.app, f"/api/projects/{self.project_id}/economics",
                                      headers=[(b"x-organization-id", str(uuid4()).encode())])
        self.assertEqual(status, 200)
        self.processor.read_project_economics.assert_awaited_once_with(self.org, self.project_id, [self.usage_id])
        self.assertEqual(value["computed_cost_usd"], "0.000012")
        self.assertNotIn("credential_authority_ref", value)
        self.assertNotIn("pricing_snapshot_canonical", value)
        self.assertNotIn("funding_authority_digest", value)
        sql, params = self.projects.session.execute.await_args.args
        self.assertEqual(params, {"organization_id": self.org, "project_id": self.project_id})
        self.assertIn("t.organization_id=:organization_id AND t.project_id=:project_id", str(sql))

    async def test_unauthorized_or_cross_tenant_economics_never_reaches_processor(self):
        self.projects.read.side_effect = AccessDenied()
        status, value, _ = await call(self.app, f"/api/projects/{self.project_id}/economics")
        self.assertEqual(status, 404)
        self.assertEqual(value["error"]["code"], "resource_unavailable")
        self.processor.read_project_economics.assert_not_awaited()
        self.projects.session.execute.assert_not_awaited()

    async def test_client_cannot_select_economic_tenant_or_add_query_parameters(self):
        status, _, _ = await call(self.app, f"/api/projects/{self.project_id}/economics",
                                  query="organization_id=" + str(uuid4()))
        self.assertEqual(status, 422)
        self.projects.read.assert_not_awaited()
        self.processor.read_project_economics.assert_not_awaited()

    async def test_overview_uses_server_organization_and_bounded_scoped_processor_pairs(self):
        from jous_api.organization_overview import (
            OVERVIEW_COUNTS_SQL, OVERVIEW_EVIDENCE_SQL, OVERVIEW_PROJECTS_SQL,
        )
        project = uuid4()
        row = {**self.source_rows[0], "project_id": project}
        created = datetime.now(timezone.utc)
        self.projects.organization.return_value = SimpleNamespace(organization_id=self.org)
        self.projects.permissions = SimpleNamespace(authorize=AsyncMock())
        self.processor.read_organization_economics.return_value = [{
            "project_id": project, "usage_event_id": self.usage_id,
            "assessment_status": "COMPUTED", "computed_usage_cost_usd": Decimal("0.25"),
            "cost_bearer": "CUSTOMER_DIRECT",
        }]

        async def execute(statement, params):
            sql = str(statement)
            if statement is OVERVIEW_COUNTS_SQL:
                return SimpleNamespace(mappings=lambda: SimpleNamespace(one=lambda: {
                    "project_count": 1, "task_count": 1, "execution_count": 1}))
            if statement is OVERVIEW_PROJECTS_SQL:
                return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: [{
                    "project_id": project, "project_name": "Project One", "created_at": created,
                }]))
            if statement is OVERVIEW_EVIDENCE_SQL:
                return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: [row]))
            raise AssertionError(sql)

        self.projects.session.execute = AsyncMock(side_effect=execute)
        status, value, _ = await call(self.app, "/api/overview",
                                      headers=[(b"x-organization-id", str(uuid4()).encode())])
        self.assertEqual(status, 200)
        self.assertEqual(value["project_count"], 1)
        self.assertEqual(value["computed_cost_usd"], "0.25")
        self.assertEqual(value["cost_bearer"], "CUSTOMER_DIRECT")
        self.assertEqual(value["recent_projects"][0]["project_name"], "Project One")
        self.assertNotIn("organization_id", value)
        self.assertNotIn("credential_authority_ref", value)
        self.assertNotIn("pricing_snapshot_canonical", value)
        self.projects.permissions.authorize.assert_awaited_once()
        self.assertEqual(self.projects.permissions.authorize.await_args.args[0].organization_id, self.org)
        self.processor.read_organization_economics.assert_awaited_once_with(
            self.org, [(project, self.usage_id)])
        query_calls = self.projects.session.execute.await_args_list
        self.assertEqual(len(query_calls), 3)
        self.assertEqual(query_calls[0].args[1], {
            "organization_id": self.org, "project_limit": 101,
            "task_limit": 501, "execution_limit": 501,
        })
        self.assertEqual(query_calls[1].args[1], {"organization_id": self.org, "limit": 101})
        self.assertEqual(query_calls[2].args[1], {
            "organization_id": self.org, "project_ids": [project], "limit": 1001,
        })

    async def test_unauthorized_overview_never_reaches_processor_and_tenant_query_is_rejected(self):
        self.projects.organization.side_effect = AccessDenied()
        status, value, _ = await call(self.app, "/api/overview")
        self.assertEqual(status, 404)
        self.processor.read_organization_economics.assert_not_awaited()
        self.projects.session.execute.assert_not_awaited()
        status, _, _ = await call(self.app, "/api/overview", query="organization_id=" + str(uuid4()))
        self.assertEqual(status, 422)
        self.projects.organization.assert_awaited_once()
        self.processor.read_organization_economics.assert_not_awaited()

    async def test_overview_requires_verified_identity(self):
        status, _, _ = await call(self.app, "/api/overview", token=None)
        self.assertEqual(status, 401)
        self.projects.organization.assert_not_awaited()
        self.processor.read_organization_economics.assert_not_awaited()
