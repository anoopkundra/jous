import unittest

from pydantic import SecretStr

from jous_api.config import ConfigurationError, load_settings
from jous_api.hf_credential_resolver import HuggingFaceCredentialResolver
from jous_supply.contracts import RouteUnavailable
from jous_supply.registry import HF_ROUTE


class HuggingFaceCredentialResolverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.binding = {
            "credential_authority_ref": "fixture:hf-account",
            "route_id": HF_ROUTE.route_id,
            "route_version": 1,
            "supplier_id": HF_ROUTE.supplier_id,
            "underlying_provider": HF_ROUTE.underlying_provider,
        }

    async def test_resolves_only_exact_authorized_hf_binding(self):
        token = "hf_fake_test_token_123"
        resolver = HuggingFaceCredentialResolver(SecretStr(token), "fixture:hf-account")
        credential = await resolver.resolve(self.binding)
        self.assertEqual(credential.secret, token)
        self.assertEqual(credential.credential_authority_ref, "fixture:hf-account")
        self.assertEqual(credential.supplier_id, HF_ROUTE.supplier_id)
        self.assertEqual(credential.underlying_provider, HF_ROUTE.underlying_provider)
        self.assertNotIn(token, repr(credential))
        self.assertNotIn(token, repr(resolver))

    async def test_missing_secret_or_authority_reference_fails_closed(self):
        for resolver in (HuggingFaceCredentialResolver(None, "fixture:hf-account"),
                         HuggingFaceCredentialResolver(SecretStr("hf_fake_test_token_123"), None)):
            with self.assertRaises(RouteUnavailable):
                await resolver.resolve(self.binding)

    async def test_route_supplier_provider_version_and_reference_mismatches_fail_closed(self):
        resolver = HuggingFaceCredentialResolver(SecretStr("hf_fake_test_token_123"), "fixture:hf-account")
        for name, value in (("route_id", "other-route"), ("route_version", 2),
                            ("supplier_id", "other-supplier"),
                            ("underlying_provider", "OtherProvider"),
                            ("credential_authority_ref", "other-account")):
            with self.subTest(name=name), self.assertRaises(RouteUnavailable):
                await resolver.resolve({**self.binding, name: value})

    def test_server_secret_configuration_is_paired_and_redacted(self):
        values = {"JOUS_HF_INFERENCE_TOKEN": "hf_fake_test_token_123",
                  "JOUS_HF_CREDENTIAL_AUTHORITY_REF": "fixture:hf-account"}
        settings = load_settings(values)
        self.assertNotIn("hf_fake_test_token_123", repr(settings))
        self.assertNotIn("hf_fake_test_token_123", settings.model_dump_json())
        with self.assertRaises(ConfigurationError) as error:
            load_settings({"JOUS_HF_INFERENCE_TOKEN": "hf_fake_test_token_123"})
        self.assertNotIn("hf_fake_test_token_123", str(error.exception))
