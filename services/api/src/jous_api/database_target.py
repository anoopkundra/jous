"""Closed environment-bound database target contracts.

Database URLs are credentials and routing evidence, never target authority.
Production remains pinned to its existing reviewed target. Other managed
environments require an explicit approved contract supplied by deployment
configuration (and independently reviewed before use).
"""
import hashlib
import json
import re
from dataclasses import dataclass
from types import MappingProxyType


PRODUCTION_PROJECT = "aqcixpoorbhjgvdkdjqd"
PRODUCTION_HOST = "aws-0-ca-central-1.pooler.supabase.com"
PRODUCTION_CA_SHA256 = "807025ad50d4ed219d2c9c7d299c004f824eb00cf7f65afef607d07b72e6cafa"
PRODUCTION_STEP7_MANIFEST_SHA256 = "60efef97d11e85a0be679a32f5aa3163f35017f4bebf8d6120bdb183731734e0"
# Historical Production evidence is retained below for audit and comparison.
# The physical project has since been explicitly registered as Development;
# these values do not grant current Production target authority.
DEVELOPMENT_PROJECT = "aqcixpoorbhjgvdkdjqd"
DEVELOPMENT_HOST = "aws-0-ca-central-1.pooler.supabase.com"
DEVELOPMENT_CA_SHA256 = "807025ad50d4ed219d2c9c7d299c004f824eb00cf7f65afef607d07b72e6cafa"
_HEX = re.compile(r"^[0-9a-f]{64}$")
_PROJECT = re.compile(r"^[a-z0-9]{20}$")
_POOLER_HOST = re.compile(r"^[a-z0-9-]+\.pooler\.supabase\.com$")


class TargetContractRejected(ValueError):
    """Safe target-contract rejection; never includes supplied values."""


@dataclass(frozen=True)
class DatabaseTargetIdentity:
    """Environment-bound database identity, independent of Step 7 evidence."""

    environment: str
    project_ref: str
    host: str
    port: int
    database: str
    transport_mode: str
    runtime_role: str
    migration_role: str
    economic_processor_role: str
    ca_sha256: str

    def validate_identity(self):
        if self.environment not in {"production", "development"}:
            raise TargetContractRejected("TARGET_ENVIRONMENT")
        if (not _PROJECT.fullmatch(self.project_ref) or
                not _POOLER_HOST.fullmatch(self.host) or
                type(self.port) is not int or self.port != 5432 or
                self.database != "postgres" or
                self.transport_mode != "supabase_session_pooler" or
                self.runtime_role != "jous_runtime" or
                self.migration_role != "postgres" or
                self.economic_processor_role != "jous_economic_processor" or
                not _HEX.fullmatch(self.ca_sha256)):
            raise TargetContractRejected("TARGET_CONTRACT_SHAPE")
        return self

    @classmethod
    def from_identity_json(cls, raw):
        fields = {
            "environment", "project_ref", "host", "port", "database",
            "transport_mode", "runtime_role", "migration_role",
            "economic_processor_role", "ca_sha256",
        }
        try:
            if type(raw) is not str or len(raw) > 4096:
                raise TargetContractRejected("TARGET_CONTRACT_SIZE")
            def unique_pairs(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise TargetContractRejected("TARGET_CONTRACT_DUPLICATE")
                    result[key] = value
                return result
            value = json.loads(raw, object_pairs_hook=unique_pairs)
            if type(value) is not dict or set(value) != fields:
                raise TargetContractRejected("TARGET_CONTRACT_FIELDS")
            if any(type(value[key]) is not str for key in fields - {"port"}) or type(value["port"]) is not int:
                raise TargetContractRejected("TARGET_CONTRACT_TYPES")
            return cls(**value).validate_identity()
        except TargetContractRejected:
            raise
        except Exception:
            raise TargetContractRejected("TARGET_CONTRACT_INVALID") from None


@dataclass(frozen=True)
class DatabaseTargetContract(DatabaseTargetIdentity):
    """Canonical database identity bound to reviewed Step 7 evidence."""

    step7_manifest_sha256: str

    def validate(self):
        self.validate_identity()
        if not _HEX.fullmatch(self.step7_manifest_sha256):
            raise TargetContractRejected("TARGET_CONTRACT_SHAPE")
        if (self.environment == "development" and
                self.step7_manifest_sha256 == PRODUCTION_STEP7_MANIFEST_SHA256):
            raise TargetContractRejected("CROSS_ENVIRONMENT_TARGET")
        return self

    @classmethod
    def from_json(cls, raw):
        fields = {"environment", "project_ref", "host", "port", "database",
                  "transport_mode", "runtime_role", "migration_role",
                  "economic_processor_role", "ca_sha256", "step7_manifest_sha256"}
        try:
            if type(raw) is not str or len(raw) > 4096:
                raise TargetContractRejected("TARGET_CONTRACT_SIZE")
            def unique_pairs(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise TargetContractRejected("TARGET_CONTRACT_DUPLICATE")
                    result[key] = value
                return result
            value = json.loads(raw, object_pairs_hook=unique_pairs)
            if type(value) is not dict or set(value) != fields:
                raise TargetContractRejected("TARGET_CONTRACT_FIELDS")
            if any(type(value[key]) is not str for key in fields - {"port"}) or type(value["port"]) is not int:
                raise TargetContractRejected("TARGET_CONTRACT_TYPES")
            return cls(**value).validate()
        except TargetContractRejected:
            raise
        except Exception:
            raise TargetContractRejected("TARGET_CONTRACT_INVALID") from None

    def canonical_sha256(self) -> str:
        body = json.dumps(self.__dict__, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(body.encode("ascii")).hexdigest()


PRODUCTION_TARGET = DatabaseTargetContract(
    environment="production", project_ref=PRODUCTION_PROJECT,
    host=PRODUCTION_HOST, port=5432, database="postgres",
    transport_mode="supabase_session_pooler", runtime_role="jous_runtime",
    migration_role="postgres", economic_processor_role="jous_economic_processor",
    ca_sha256=PRODUCTION_CA_SHA256,
    step7_manifest_sha256=PRODUCTION_STEP7_MANIFEST_SHA256,
)

# Closed current target-identity registration. PRODUCTION_TARGET above remains
# a historical contract value only; it is deliberately absent from this map.
DEVELOPMENT_TARGET_IDENTITY = DatabaseTargetIdentity(
    environment="development", project_ref=DEVELOPMENT_PROJECT,
    host=DEVELOPMENT_HOST, port=5432, database="postgres",
    transport_mode="supabase_session_pooler", runtime_role="jous_runtime",
    migration_role="postgres", economic_processor_role="jous_economic_processor",
    ca_sha256=DEVELOPMENT_CA_SHA256,
).validate_identity()

_REGISTERED_TARGET_IDENTITIES = MappingProxyType({
    "development": DEVELOPMENT_TARGET_IDENTITY,
})


def _require_unique_registered_projects(registrations):
    refs = [identity.project_ref for identity in registrations.values()]
    if len(refs) != len(set(refs)):
        raise TargetContractRejected("TARGET_PROJECT_CROSS_ENVIRONMENT")


_require_unique_registered_projects(_REGISTERED_TARGET_IDENTITIES)


def registered_target_identities():
    """Return the immutable current identity registration for audit/tests."""
    return _REGISTERED_TARGET_IDENTITIES


def approved_identity(environment: str | None, configured: str | None = None) -> DatabaseTargetIdentity:
    """Resolve identity only; configuration can confirm but cannot create authority."""
    if environment == "production":
        raise TargetContractRejected("NO_APPROVED_PRODUCTION_DATABASE_TARGET")
    if environment != "development":
        raise TargetContractRejected("TARGET_CONTRACT_REQUIRED")
    approved = _REGISTERED_TARGET_IDENTITIES[environment]
    if configured is not None:
        candidate = DatabaseTargetIdentity.from_identity_json(configured)
        if candidate != approved:
            raise TargetContractRejected("DEVELOPMENT_TARGET_IDENTITY_MISMATCH")
    return approved


def approved_target(environment: str | None, configured: str | None = None) -> DatabaseTargetContract:
    """Resolve only a fully certified operational target, never identity alone."""
    if environment == "production":
        raise TargetContractRejected("NO_APPROVED_PRODUCTION_DATABASE_TARGET")
    if environment == "development":
        # Check any supplied identity against the closed registration, then
        # remain fail-closed until independent operational certification.
        approved_identity(environment, configured)
        raise TargetContractRejected("DEVELOPMENT_OPERATIONAL_TARGET_UNAVAILABLE")
    if environment != "development":
        raise TargetContractRejected("TARGET_CONTRACT_REQUIRED")


def production_contract_json() -> str:
    return json.dumps(PRODUCTION_TARGET.__dict__, sort_keys=True, separators=(",", ":"))


def is_loopback_host(host: str | None) -> bool:
    """The only uncontracted Development exception is an explicit loopback DB."""
    return host in {"localhost", "127.0.0.1", "::1"}
