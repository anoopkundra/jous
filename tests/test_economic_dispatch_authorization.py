import unittest
from uuid import uuid4

from jous_api.config import Settings
from jous_api.economic_dispatch_authorization import (
    DispatchAuthorizationRequest,
    EconomicDispatchAuthorizer,
    _valid_request,
)
from jous_api.economic_processor_transport import TransportRejected, validate_target


def request(**changes):
    values = dict(
        task_id=uuid4(), organization_id=uuid4(), project_id=uuid4(),
        actor_user_id=uuid4(), dispatch_claim_id=uuid4(),
        funding_authority_id=uuid4(), funding_authority_version=1,
        funding_authority_digest=b"d" * 32, route_id="hf-qwen3-32b-deepinfra-v1",
        route_version=1, supplier_id="huggingface", underlying_provider="deepinfra",
    )
    values.update(changes)
    return DispatchAuthorizationRequest(**values)


class EconomicDispatchAuthorizationTests(unittest.IsolatedAsyncioTestCase):
    def test_request_requires_exact_binding_types_and_digest(self):
        self.assertTrue(_valid_request(request()))
        self.assertFalse(_valid_request(request(funding_authority_digest=b"short")))
        self.assertFalse(_valid_request(request(funding_authority_version=0)))
        self.assertFalse(_valid_request(request(route_version=True)))

    def test_claim_capability_is_not_in_request_repr(self):
        item = request()
        self.assertNotIn(str(item.dispatch_claim_id), repr(item))

    async def test_missing_processor_connection_fails_closed(self):
        authorizer = EconomicDispatchAuthorizer(Settings())
        result = await authorizer.authorize(request())
        self.assertFalse(result.authorized)
        self.assertEqual(result.reason, "processor_unavailable")
        self.assertIsNone(result.credential_authority_ref)
        await authorizer.dispose()

    async def test_invalid_request_fails_closed_without_connection(self):
        authorizer = EconomicDispatchAuthorizer(Settings())
        result = await authorizer.authorize(request(funding_authority_digest=b"x"))
        self.assertFalse(result.authorized)
        self.assertEqual(result.reason, "processor_unavailable")

    def test_sql_never_returns_bearer_or_unrelated_funding_data(self):
        from jous_api.economic_dispatch_authorization import _AUTHORIZE_SQL
        sql = str(_AUTHORIZE_SQL).lower()
        self.assertIn("a.cost_bearer='jous_borne'", sql)
        self.assertIn("a.account_owner='jous'", sql)
        self.assertIn("a.credential_authority_ref", sql)
        self.assertNotIn("select a.cost_bearer", sql)
        self.assertNotIn("select a.account_owner", sql)

    def test_processor_transport_is_local_only_outside_production(self):
        validate_target("postgresql://jous_economic_processor:local-only@127.0.0.1:55432/jous_e1c1",
                        environment="development")
        for target in (
            "postgresql://jous_economic_processor:secret@example.invalid:5432/jous_e1c1",
            "postgresql://other:secret@127.0.0.1:55432/jous_e1c1",
            "postgresql://jous_economic_processor:secret@127.0.0.1:55432/jous_e1c1?sslmode=disable",
        ):
            with self.subTest(target=target), self.assertRaises(TransportRejected):
                validate_target(target, environment="development")

    def test_processor_url_requires_processor_login_identity(self):
        from pydantic import ValidationError
        Settings(economic_processor_database_url=(
            "postgresql://jous_economic_processor:local-only@127.0.0.1:55432/jous_e1c1"))
        with self.assertRaises(ValidationError):
            Settings(economic_processor_database_url=(
                "postgresql://jous_runtime:local-only@127.0.0.1:55432/jous_e1c1"))


if __name__ == "__main__":
    unittest.main()
