"""Offline provider-connection boundary and credential-lifecycle tests."""
from datetime import datetime, timezone
import json
import io
import logging
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

from jous_api.config import Settings
from jous_api.credential_authority import (
    CredentialAuthorityUnavailable, CredentialMutation, GoogleSecretManagerAuthority,
)
from jous_api.identity import AccessDenied, RequestIdentity
from jous_api.product_app import create_product_app
from jous_api.permissions import Action, permits
from jous_api.provider_connections import ProviderConnectionService
from jous_api.provider_connections_api import connection_service, transmission_service
from test_product_api import call


SENTINEL = "JOUS_TEST_SECRET_DO_NOT_USE_A1b2C3d4"
CONNECTION_ID = UUID("8b0c9b57-28d2-45c0-9b0d-bf6d4b44ad51")


def connection(*, status="ACTIVE", version=1):
    now = datetime(2026, 1, 2, tzinfo=timezone.utc)
    return SimpleNamespace(
        id=CONNECTION_ID, organization_id=uuid4(), provider_id="openai",
        authorization_type="API_KEY", status=status, validation_status="NOT_VALIDATED",
        credential_version=version, secret_handle=uuid4(), display_label="Work account",
        created_by_user_id=uuid4(), created_at=now, updated_at=now,
        last_validated_at=None, revoked_at=now if status == "REVOKED" else None,
    )


class FakeApiConnectionService:
    def __init__(self):
        self.authorize = AsyncMock()
        self.list = AsyncMock(return_value=[])
        self.create = AsyncMock(side_effect=self.created)
        self.replace = AsyncMock(side_effect=self.replaced)
        self.revoke = AsyncMock(side_effect=self.revoked)
        self.secret_values = []
        self.row = connection()

    async def created(self, identity, secret, display_label, request_id):
        self.secret_values.append(secret)
        self.row.display_label = display_label
        return ProviderConnectionService.dto(self.row)

    async def replaced(self, identity, connection_id, secret, request_id):
        self.secret_values.append(secret)
        self.row.credential_version += 1
        return ProviderConnectionService.dto(self.row)

    async def revoked(self, identity, connection_id, request_id):
        self.row.status = "REVOKED"
        self.row.revoked_at = self.row.updated_at = datetime.now(timezone.utc)
        return ProviderConnectionService.dto(self.row)


class FakeTransmissionService:
    def __init__(self):
        self._org = AsyncMock(return_value=SimpleNamespace(organization_id=uuid4()))
        self.create = AsyncMock(return_value={"id": str(uuid4()), "purposes": ["OPENAI_INPUT_COUNT"]})
        self.list = AsyncMock(return_value=[])
        self.revoke = AsyncMock(return_value={"revoked_at": "2026-01-01T00:00:00Z"})

class ProviderConnectionApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.app = create_product_app(Settings(environment="test"))
        self.app.state.credential_verifier = SimpleNamespace(verify=AsyncMock(return_value=None))

        async def verify(token):
            if token in (None, "invalid"):
                raise AccessDenied(401)
            from jous_api.identity import VerifiedPrincipal
            return VerifiedPrincipal("approved", token)
        self.app.state.credential_verifier.verify = verify
        self.user, self.org = uuid4(), uuid4()
        from jous_api.dependencies import get_access_service
        self.access = AsyncMock()
        self.access.resolve.side_effect = lambda _: RequestIdentity(self.user)
        self.app.dependency_overrides[get_access_service] = lambda: self.access
        self.fake = FakeApiConnectionService()
        self.fake_transmission = FakeTransmissionService()
        self.app.dependency_overrides[connection_service] = lambda: self.fake
        self.app.dependency_overrides[transmission_service] = lambda: self.fake_transmission

    async def test_authentication_and_safe_metadata_contract(self):
        self.assertEqual((await call(self.app, "/api/providers/openai/connections", token=None))[0], 401)
        status, body, headers = await call(self.app, "/api/providers/openai/connections")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"connections": []})
        self.assertEqual(headers[b"cache-control"], b"private, no-store")
        log_output = io.StringIO()
        original_stream = self.app.state.logger.handlers[0].stream
        self.app.state.logger.handlers[0].stream = log_output
        status, body, _ = await call(self.app, "/api/providers/openai/connections", "POST",
                                     body={"credential": SENTINEL, "display_label": "Work account"})
        self.app.state.logger.handlers[0].stream = original_stream
        self.assertEqual(status, 201)
        serialized = json.dumps(body)
        self.assertNotIn(SENTINEL, serialized)
        for internal in ("secret_handle", "external_resource", "credential_authority_ref", "credential"):
            self.assertNotIn(internal, body)
        self.assertNotIn("credential_version", body)
        self.assertEqual(self.fake.secret_values, [SENTINEL])
        self.assertNotIn(SENTINEL, log_output.getvalue())
        args = self.fake.create.await_args.args
        self.assertEqual(args[0], RequestIdentity(self.user))
        self.assertNotIn(str(self.org), repr(args))
        self.assertEqual(body["validation_status"], "NOT_VALIDATED")
        self.assertEqual(body["status"], "ACTIVE")

    async def test_strict_input_and_no_client_authority_or_provider_endpoint(self):
        for body in (
            {"credential": SENTINEL, "organization_id": str(uuid4())},
            {"credential": SENTINEL, "provider_id": "https://evil.invalid"},
            {"credential": SENTINEL, "endpoint_url": "https://evil.invalid"},
            {"credential": "", "display_label": None},
            {"credential": SENTINEL, "authorization_type": "OAUTH"},
        ):
            self.assertEqual((await call(self.app, "/api/providers/openai/connections", "POST", body=body))[0], 422)
        self.assertEqual((await call(self.app, "/api/providers/openai/connections", query="organization_id=" + str(self.org)))[0], 422)
        self.assertEqual((await call(self.app, "/api/providers/anthropic/connections", "POST", body={"credential": SENTINEL}))[0], 404)
        self.assertEqual((await call(self.app, "/api/providers/openai/connections", "POST",
                                     body={"credential": SENTINEL}, headers=[(b"content-type", b"text/plain")]))[0], 415)
        self.fake.create.assert_not_awaited()

    async def test_write_permission_is_checked_before_secret_body_validation(self):
        self.fake.authorize.side_effect = AccessDenied()
        status, body, _ = await call(self.app, "/api/providers/openai/connections", "POST",
            body={"credential": SENTINEL}, headers=[(b"content-type", b"text/plain")])
        self.assertIn(status, (403, 404))
        self.fake.create.assert_not_awaited()
        self.assertNotIn(SENTINEL, json.dumps(body))

    async def test_rotation_revoke_and_no_general_resolve_endpoint(self):
        status, body, _ = await call(self.app, f"/api/providers/openai/connections/{CONNECTION_ID}/credential",
                                     "PUT", body={"credential": SENTINEL},
                                     headers=[(b"content-type", b"application/json")])
        self.assertEqual(status, 200)
        self.assertNotIn("credential_version", body)
        self.assertNotIn(SENTINEL, json.dumps(body))
        status, body, _ = await call(self.app, f"/api/providers/openai/connections/{CONNECTION_ID}/revoke", "POST")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "REVOKED")
        self.assertEqual((await call(self.app, f"/api/providers/openai/connections/{CONNECTION_ID}/secret"))[0], 404)
        self.assertEqual((await call(self.app, f"/api/providers/openai/connections/{CONNECTION_ID}/credential", "GET"))[0], 405)

    async def test_secret_authority_failure_and_parse_errors_are_redacted(self):
        self.fake.create.side_effect = CredentialAuthorityUnavailable(SENTINEL)
        status, body, _ = await call(self.app, "/api/providers/openai/connections", "POST",
                                     body={"credential": SENTINEL})
        self.assertEqual(status, 503)
        self.assertNotIn(SENTINEL, json.dumps(body))

    async def test_transmission_authorization_is_separate_strict_and_revocable(self):
        path = f"/api/providers/openai/connections/{CONNECTION_ID}/transmission-authorizations"
        status, body, headers = await call(self.app, path, "POST",
            body={"purposes": ["OPENAI_INPUT_COUNT"]})
        self.assertEqual(status, 201)
        self.assertEqual(body["purposes"], ["OPENAI_INPUT_COUNT"])
        self.assertEqual(headers[b"cache-control"], b"private, no-store")
        self.fake_transmission.create.assert_awaited_once()
        self.fake_transmission._org.assert_awaited()
        self.assertEqual((await call(self.app, path))[0], 200)
        authorization_id = uuid4()
        status, revoked, _ = await call(self.app,
            f"/api/providers/openai/connections/transmission-authorizations/{authorization_id}/revoke", "POST")
        self.assertEqual(status, 200)
        self.assertIn("revoked_at", revoked)
        self.assertEqual((await call(self.app, path, "POST",
            body={"purposes": ["OPENAI_INPUT_COUNT", "OPENAI_INPUT_COUNT"]}))[0], 422)
        self.assertEqual((await call(self.app, path, "POST",
            body={"purposes": ["OPENAI_INPUT_COUNT"], "organization_id": str(uuid4())}))[0], 422)
        self.fake_transmission.create.reset_mock()
        self.fake_transmission._org.side_effect = AccessDenied()
        status, body, _ = await call(self.app, path, "POST", body=b"not json",
            headers=[(b"content-type", b"text/plain")])
        self.assertIn(status, (403, 404))
        self.fake_transmission.create.assert_not_awaited()
        self.assertNotIn("not json", json.dumps(body))
        status, body, _ = await call(self.app, "/api/providers/openai/connections", "POST", body=b"invalid")
        self.assertEqual(status, 422)
        self.assertNotIn(SENTINEL, json.dumps(body))


class FakeAuthority:
    def __init__(self):
        self.store = AsyncMock(return_value=1)
        self.replace = AsyncMock(return_value=2)
        self.retire = AsyncMock()
        self.revoke = AsyncMock()


class ProviderConnectionServiceTests(unittest.IsolatedAsyncioTestCase):
    def make_service(self, row=None):
        session = SimpleNamespace(info={}, add=Mock(), flush=AsyncMock(), scalar=AsyncMock(return_value=row),
                                  execute=AsyncMock())
        access = SimpleNamespace(session=session)
        authority = FakeAuthority()
        service = ProviderConnectionService(access, authority, Mock(spec=logging.Logger))
        service._organization = AsyncMock(return_value=SimpleNamespace(organization_id=uuid4()))
        service.permissions.authorize = AsyncMock()
        service._audit = AsyncMock()
        return service, authority, session

    async def test_create_persists_no_secret_and_safe_repr(self):
        service, authority, session = self.make_service()
        dto = await service.create(RequestIdentity(uuid4()), SENTINEL, "Work", "req-1")
        row = session.add.call_args.args[0]
        self.assertEqual(dto["status"], "ACTIVE")
        self.assertEqual(dto["validation_status"], "NOT_VALIDATED")
        self.assertFalse(hasattr(row, "credential"))
        self.assertNotIn(SENTINEL, repr(row))
        self.assertNotIn("secret_handle", dto)
        self.assertIsInstance(row.secret_handle, UUID)
        self.assertEqual(authority.store.await_args.args, (row.secret_handle, SENTINEL))

    async def test_create_partial_failure_compensates_external_secret(self):
        service, authority, session = self.make_service()
        session.flush.side_effect = RuntimeError(SENTINEL)
        with self.assertRaisesRegex(RuntimeError, SENTINEL):
            await service.create(RequestIdentity(uuid4()), SENTINEL, None)
        handle = session.add.call_args.args[0].secret_handle
        authority.revoke.assert_awaited_once_with(handle, 1)

    async def test_rotation_activates_new_version_then_retires_old_after_commit(self):
        row = connection(version=1)
        service, authority, session = self.make_service(row)
        dto = await service.replace(RequestIdentity(uuid4()), CONNECTION_ID, SENTINEL, "req-2")
        self.assertEqual(row.credential_version, 2)
        authority.retire.assert_not_awaited()
        callbacks = session.info["jous_after_commit"]
        await callbacks[0]()
        authority.retire.assert_awaited_once_with(row.secret_handle, 1)
        self.assertNotIn(SENTINEL, repr(CredentialMutation(row.secret_handle, SENTINEL)))

    async def test_failed_rotation_preserves_current_metadata(self):
        row = connection(version=1)
        service, authority, session = self.make_service(row)
        authority.replace.side_effect = CredentialAuthorityUnavailable(SENTINEL)
        with self.assertRaises(CredentialAuthorityUnavailable):
            await service.replace(RequestIdentity(uuid4()), CONNECTION_ID, SENTINEL)
        self.assertEqual(row.credential_version, 1)
        self.assertFalse(session.info.get("jous_after_commit"))

    async def test_nonmonotonic_rotation_never_retires_current_version(self):
        row = connection(version=2)
        service, authority, session = self.make_service(row)
        authority.replace.return_value = 2
        with self.assertRaises(CredentialAuthorityUnavailable):
            await service.replace(RequestIdentity(uuid4()), CONNECTION_ID, SENTINEL)
        authority.retire.assert_not_awaited()
        self.assertFalse(session.info.get("jous_after_rollback"))
        self.assertEqual(row.credential_version, 2)

    async def test_rotation_database_failure_retires_only_new_version_after_rollback(self):
        row = connection(version=1)
        service, authority, session = self.make_service(row)
        session.flush.side_effect = RuntimeError("database write failed")
        with self.assertRaisesRegex(RuntimeError, "database write failed"):
            await service.replace(RequestIdentity(uuid4()), CONNECTION_ID, SENTINEL)
        rollback_cleanup = session.info["jous_after_rollback"][0]
        await rollback_cleanup()
        authority.retire.assert_awaited_once_with(row.secret_handle, 2)
        self.assertEqual(authority.retire.await_args.args[1], 2)
        self.assertFalse(session.info.get("jous_after_commit"))

    async def test_cross_tenant_connection_denied_before_secret_authority(self):
        service, authority, _ = self.make_service(row=None)
        with self.assertRaises(AccessDenied):
            await service.replace(RequestIdentity(uuid4()), CONNECTION_ID, SENTINEL)
        authority.replace.assert_not_awaited()

    async def test_revoke_commits_durable_state_before_external_retirement(self):
        row = connection(version=1)
        service, authority, session = self.make_service(row)
        dto = await service.revoke(RequestIdentity(uuid4()), CONNECTION_ID, "req-3")
        self.assertEqual(dto["status"], "REVOKED")
        self.assertIsNotNone(dto["revoked_at"])
        authority.revoke.assert_not_awaited()
        await session.info["jous_after_commit"][0]()
        authority.revoke.assert_awaited_once_with(row.secret_handle, 1)

    async def test_revoked_connection_cannot_be_rotated(self):
        row = connection(status="REVOKED")
        service, authority, _ = self.make_service(row)
        with self.assertRaises(AccessDenied):
            await service.replace(RequestIdentity(uuid4()), CONNECTION_ID, SENTINEL)
        authority.replace.assert_not_awaited()


class FakeGoogleClient:
    def __init__(self): self.calls = []
    def create_secret(self, request): self.calls.append(("create", request)); return SimpleNamespace(name="not-returned")
    def add_secret_version(self, request):
        self.calls.append(("add", request))
        return SimpleNamespace(name=request["parent"] + "/versions/4")
    def disable_secret_version(self, request): self.calls.append(("disable", request))
    def delete_secret(self, request): self.calls.append(("delete", request))


class GoogleSecretManagerAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_resource_names_stay_inside_adapter_and_versions_are_pinned(self):
        client, handle = FakeGoogleClient(), uuid4()
        adapter = GoogleSecretManagerAuthority("jous-secrets-prod", client)
        version = await adapter.store(handle, SENTINEL)
        self.assertEqual(version, 4)
        self.assertNotIn("projects/", repr(version))
        self.assertIn(SENTINEL.encode(), client.calls[1][1]["payload"]["data"])
        await adapter.replace(handle, SENTINEL)
        await adapter.retire(handle, 4)
        await adapter.revoke(handle, 4)
        self.assertEqual([name for name, _ in client.calls], ["create", "add", "add", "disable", "disable"])
        self.assertNotIn(SENTINEL, repr(CredentialMutation(handle, SENTINEL)))

    async def test_adapter_sanitizes_upstream_errors(self):
        class Broken(FakeGoogleClient):
            def create_secret(self, request): raise RuntimeError(SENTINEL)
        adapter = GoogleSecretManagerAuthority("jous-secrets-prod", Broken())
        with self.assertRaises(CredentialAuthorityUnavailable) as error:
            await adapter.store(uuid4(), SENTINEL)
        self.assertNotIn(SENTINEL, str(error.exception))
        self.assertIsNone(error.exception.__cause__)


class ProviderConnectionMigrationTests(unittest.TestCase):
    def test_migration_is_additive_rls_protected_and_contains_no_raw_secret_storage(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        source = (root / "services/api/migrations/versions/0012_provider_connections.py").read_text()
        validator = (root / "services/api/src/jous_api/provider_connection_validation.py").read_text()
        self.assertIn('REVISION = "0017_processor_cached_input_acl"', validator)
        self.assertIn("if revisions != [REVISION]", validator)
        self.assertIn("down_revision = \"0011_pre_dispatch_auth\"", source)
        self.assertIn("CREATE TABLE public.provider_connections", source)
        self.assertIn("CREATE TABLE public.provider_connection_events", source)
        self.assertEqual(source.count("ENABLE ROW LEVEL SECURITY"), 2)
        self.assertEqual(source.count("FORCE ROW LEVEL SECURITY"), 2)
        self.assertIn("provider_id IN ('openai')", source)
        self.assertIn("authorization_type IN", source)
        self.assertIn("status IN ('ACTIVE','INVALID','REVOKED')", source)
        self.assertIn("secret_handle uuid NOT NULL", source)
        self.assertNotIn("raw_secret", source.lower())
        self.assertNotIn("api_key varchar", source.lower())
        self.assertIn("REVOKE ALL ON TABLE public.provider_connections", source)
        self.assertIn("jous_economic_processor", source)
        self.assertIn("TO jous_runtime USING", source)
        self.assertIn("role='owner'", source)
        self.assertIn("GRANT SELECT (id,organization_id,provider_id", source)
        self.assertIn("GRANT INSERT (id,organization_id,provider_id", source)
        self.assertIn("GRANT UPDATE (status,validation_status,credential_version", source)
        self.assertIn("_CONNECTION_COLUMNS =", validator)
        self.assertIn("_EVENT_COLUMNS =", validator)
        self.assertIn("validate_provider_connection_catalog", validator)
        self.assertIn("has_column_privilege", validator)
        self.assertIn("unsafe_acl", validator)
        self.assertNotIn("SECURITY DEFINER", source.upper())

    def test_transmission_authorization_is_revocable_org_scoped_and_not_execution(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        migration = (root / "services/api/migrations/versions/0015_openai_data_transmission.py").read_text()
        validator = (root / "services/api/src/jous_api/provider_connection_validation.py").read_text()
        self.assertIn('revision = "0015_openai_data_transmission"', migration)
        self.assertIn('down_revision = "0014_openai_input_count"', migration)
        self.assertIn("provider_data_transmission_authorizations", migration)
        self.assertIn("ENABLE ROW LEVEL SECURITY", migration)
        self.assertIn("FORCE ROW LEVEL SECURITY", migration)
        self.assertIn("REVOKE ALL ON TABLE public.provider_data_transmission_authorizations", migration)
        self.assertIn("TO jous_runtime", migration)
        self.assertIn("allow_input_count", migration)
        self.assertIn("allow_responses_execution", migration)
        self.assertIn("revoked_at", migration)
        self.assertIn("NOT VALID", migration)
        self.assertNotIn("jous_economic_processor TO", migration)
        self.assertNotIn("secret_handle", migration)
        self.assertNotIn("SECURITY DEFINER", migration.upper())
        self.assertIn("_TRANSMISSION_COLUMNS", validator)
        self.assertIn("_TRANSMISSION_INSERT", validator)
        self.assertIn("provider_data_transmission_authorizations", validator)

    def test_connection_write_path_cannot_create_economic_or_execution_records(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        service_source = (root / "services/api/src/jous_api/provider_connections.py").read_text()
        api_source = (root / "services/api/src/jous_api/provider_connections_api.py").read_text()
        for forbidden in ("RouteDecision", "Execution(", "UsageEvent", "EconomicReceipt", "LedgerTransaction"):
            self.assertNotIn(forbidden, service_source)
        self.assertNotIn("/execute", api_source)
        self.assertNotIn("/resolve", api_source)

    def test_provider_connection_mutations_are_owner_only(self):
        self.assertTrue(permits("owner", Action.CREATE_PROVIDER_CONNECTION))
        self.assertTrue(permits("owner", Action.ROTATE_PROVIDER_CONNECTION))
        self.assertTrue(permits("owner", Action.REVOKE_PROVIDER_CONNECTION))
        self.assertTrue(permits("member", Action.LIST_PROVIDER_CONNECTIONS))
        self.assertFalse(permits("member", Action.CREATE_PROVIDER_CONNECTION))
        self.assertFalse(permits("member", Action.ROTATE_PROVIDER_CONNECTION))
        self.assertFalse(permits("member", Action.REVOKE_PROVIDER_CONNECTION))


if __name__ == "__main__":
    unittest.main()
