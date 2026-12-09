"""Environment-only configuration; constructing settings never connects services."""

import os
import re
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlsplit, unquote

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, model_validator

from .database_target import (DEVELOPMENT_TARGET_IDENTITY, DatabaseTargetIdentity,
                              TargetContractRejected, approved_target, is_loopback_host)
from .development_bootstrap import BootstrapRejected, resolve_bootstrap_target
from .development_migration_authority import (
    ControlledDevelopmentMigrationAuthority,
    DevelopmentMigrationRejected,
    validate_requested_target,
)


class ConfigurationError(ValueError):
    """Safe configuration failure containing no supplied values."""


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    environment: Literal["development", "test", "production"] = "development"
    service_name: str = Field(default="jous-api", pattern=r"^[A-Za-z0-9_-]{1,64}$")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    api_host: str = Field(default="127.0.0.1", pattern=r"^[A-Za-z0-9.:-]{1,253}$")
    api_port: int = Field(default=8000, ge=1, le=65535)
    database_url: SecretStr | None = Field(default=None, repr=False)
    economic_processor_database_url: SecretStr | None = Field(default=None, repr=False)
    hf_inference_token: SecretStr | None = Field(default=None, repr=False)
    hf_credential_authority_ref: str | None = Field(default=None, max_length=255, repr=False)
    openrouter_api_key: SecretStr | None = Field(default=None, repr=False)
    openrouter_credential_authority_ref: str | None = Field(default=None, max_length=255, repr=False)
    vercel_ai_gateway_api_key: SecretStr | None = Field(default=None, repr=False)
    vercel_gateway_credential_authority_ref: str | None = Field(default=None, max_length=255, repr=False)
    deepinfra_api_key: SecretStr | None = Field(default=None, repr=False)
    deepinfra_credential_authority_ref: str | None = Field(default=None, max_length=255, repr=False)
    google_cloud_project_id: str | None = Field(default=None, max_length=30)
    database_timeout_seconds: float = Field(default=5.0, ge=0.1, le=30, allow_inf_nan=False)
    database_security_validation_timeout_seconds: float = Field(default=20.0, ge=0.1, le=30, allow_inf_nan=False)
    database_ca_file: str | None = Field(default=None, max_length=1024)
    database_target_contract: str | None = Field(default=None, max_length=4096, repr=False)
    auth_issuer: str | None = Field(default=None, max_length=255)
    auth_audience: str = "authenticated"
    auth_jwks_url: str | None = Field(default=None, max_length=512)

    @model_validator(mode="after")
    def validate_authentication(self):
        if self.auth_issuer is None and self.auth_jwks_url is None:
            # An unconfigured adapter rejects all credentials, including in production.
            return self
        if not self.auth_issuer or not self.auth_jwks_url or self.auth_audience != "authenticated":
            raise ValueError("Incomplete authentication configuration")
        parsed = urlsplit(self.auth_issuer)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment or parsed.port not in (None, 443)
                or parsed.path != "/auth/v1"
                or self.auth_jwks_url != self.auth_issuer + "/.well-known/jwks.json"):
            raise ValueError("Invalid authentication configuration")
        return self

    @model_validator(mode="after")
    def validate_database(self):
        if self.environment == "production" and self.database_url is None:
            raise ValueError("Production requires JOUS_DATABASE_URL")
        if self.database_url is not None:
            try:
                parsed = urlsplit(self.database_url.get_secret_value())
                valid = parsed.scheme in {"postgresql", "postgres"} and bool(parsed.hostname)
                valid = valid and bool(parsed.path.strip("/"))
                if parsed.port is not None:
                    valid = valid and 1 <= parsed.port <= 65535
            except ValueError:
                valid = False
            if not valid:
                raise ValueError("JOUS_DATABASE_URL must be a PostgreSQL URL")
        if self.economic_processor_database_url is not None:
            try:
                parsed = urlsplit(self.economic_processor_database_url.get_secret_value())
                valid = (parsed.scheme in {"postgresql", "postgres"} and bool(parsed.hostname)
                         and bool(parsed.path.strip("/")) and 1 <= (parsed.port or 5432) <= 65535
                         and not parsed.query and not parsed.fragment
                         and unquote(parsed.username or "").split(".", 1)[0] == "jous_economic_processor"
                         and bool(parsed.password))
            except ValueError:
                valid = False
            if not valid:
                raise ValueError("JOUS_ECONOMIC_PROCESSOR_DATABASE_URL is invalid")
        urls = [value.get_secret_value() for value in
                (self.database_url, self.economic_processor_database_url) if value is not None]
        requires_target = self.environment == "production" and bool(urls)
        requires_target = requires_target or (self.environment == "development" and any(
            not is_loopback_host(urlsplit(value).hostname) for value in urls))
        if requires_target:
            try:
                if (isinstance(self, MigrationSettings) and
                        self.migration_purpose == "development_bootstrap"):
                    resolve_bootstrap_target(self.environment, self.database_target_contract)
                else:
                    approved_target(self.environment, self.database_target_contract)
            except (TargetContractRejected, BootstrapRejected):
                raise ValueError("Invalid JOUS_DATABASE_TARGET_CONTRACT") from None
        return self

    @model_validator(mode="after")
    def validate_huggingface_credential(self):
        if (self.hf_inference_token is None) != (self.hf_credential_authority_ref is None):
            raise ValueError("Hugging Face credential configuration is incomplete")
        if self.hf_inference_token is not None:
            token = self.hf_inference_token.get_secret_value()
            if (not token or len(token) > 4096 or
                    any(ord(char) < 33 or ord(char) > 126 for char in token) or
                    not self.hf_credential_authority_ref or
                    not self.hf_credential_authority_ref.strip()):
                raise ValueError("Hugging Face credential configuration is invalid")
        return self

    @model_validator(mode="after")
    def validate_openrouter_credential(self):
        if (self.openrouter_api_key is None) != (self.openrouter_credential_authority_ref is None):
            raise ValueError("OpenRouter credential configuration is incomplete")
        if self.openrouter_api_key is not None:
            token = self.openrouter_api_key.get_secret_value()
            if (not token or len(token) > 4096 or
                    any(ord(char) < 33 or ord(char) > 126 for char in token) or
                    not self.openrouter_credential_authority_ref or
                    not self.openrouter_credential_authority_ref.strip()):
                raise ValueError("OpenRouter credential configuration is invalid")
        return self

    @model_validator(mode="after")
    def validate_vercel_gateway_credential(self):
        if (self.vercel_ai_gateway_api_key is None) != (self.vercel_gateway_credential_authority_ref is None):
            raise ValueError("Vercel AI Gateway credential configuration is incomplete")
        if self.vercel_ai_gateway_api_key is not None:
            token = self.vercel_ai_gateway_api_key.get_secret_value()
            if (not token or len(token) > 4096 or
                    any(ord(char) < 33 or ord(char) > 126 for char in token) or
                    not self.vercel_gateway_credential_authority_ref or
                    not self.vercel_gateway_credential_authority_ref.strip()):
                raise ValueError("Vercel AI Gateway credential configuration is invalid")
        return self

    @model_validator(mode="after")
    def validate_deepinfra_credential(self):
        if (self.deepinfra_api_key is None) != (self.deepinfra_credential_authority_ref is None):
            raise ValueError("DeepInfra credential configuration is incomplete")
        if self.deepinfra_api_key is not None:
            token = self.deepinfra_api_key.get_secret_value()
            if (not token or len(token) > 4096 or
                    any(ord(char) < 33 or ord(char) > 126 for char in token) or
                    not self.deepinfra_credential_authority_ref or
                    not self.deepinfra_credential_authority_ref.strip()):
                raise ValueError("DeepInfra credential configuration is invalid")
        return self

    @model_validator(mode="after")
    def validate_google_cloud_project(self):
        if self.google_cloud_project_id is not None and not re.fullmatch(
                r"[a-z][a-z0-9-]{4,28}[a-z0-9]", self.google_cloud_project_id):
            raise ValueError("Invalid Google Cloud Secret Manager configuration")
        return self


class MigrationSettings(Settings):
    """Explicit admin-only settings type; never produced by runtime loading."""

    migration_purpose: Literal["standard", "development_bootstrap"] = "standard"


@dataclass(frozen=True, repr=False)
class ControlledDevelopmentMigrationSettings:
    """Runner-only settings; the URL is secret and the authority is sealed."""
    environment: str
    database_url: SecretStr = field(repr=False)
    database_target_contract: str = field(repr=False)
    database_ca_file: str = field(repr=False)
    authority: ControlledDevelopmentMigrationAuthority = field(repr=False, compare=False)
    database_timeout_seconds: float = 5.0

    def __repr__(self):
        return "<ControlledDevelopmentMigrationSettings redacted>"


def load_controlled_development_migration_settings(
        authority: ControlledDevelopmentMigrationAuthority,
        environ: Mapping[str, str] | None = None) -> ControlledDevelopmentMigrationSettings:
    """Load settings only when the operator runner already holds the sealed capability."""
    source = os.environ if environ is None else environ
    try:
        validate_requested_target(authority, authority.target_revision)
        if source.get("JOUS_ENVIRONMENT") != "development":
            raise DevelopmentMigrationRejected("DEVELOPMENT_MIGRATION_ENVIRONMENT_REJECTED")
        url = source.get("JOUS_MIGRATION_DATABASE_URL")
        contract_json = source.get("JOUS_DATABASE_TARGET_CONTRACT")
        ca_file = source.get("JOUS_DATABASE_CA_FILE")
        if not url or not contract_json or not ca_file:
            raise ValueError
        configured = DatabaseTargetIdentity.from_identity_json(contract_json)
        if configured != DEVELOPMENT_TARGET_IDENTITY or configured != authority.target_identity:
            raise ValueError
        parsed = urlsplit(url)
        if (parsed.scheme not in {"postgresql", "postgres"} or
                not parsed.hostname or not parsed.path.strip("/") or
                parsed.username is None or parsed.password is None or
                parsed.query or parsed.fragment):
            raise ValueError
        timeout = float(source.get("JOUS_DATABASE_TIMEOUT_SECONDS", "5"))
        if not math.isfinite(timeout) or not 0.1 <= timeout <= 30:
            raise ValueError
        return ControlledDevelopmentMigrationSettings(
            environment="development", database_url=SecretStr(url),
            database_target_contract=contract_json, database_ca_file=ca_file,
            database_timeout_seconds=timeout,
            authority=authority)
    except Exception:
        raise ConfigurationError("Controlled Development migration configuration rejected") from None


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    """Explicit mappings make tests independent of the process environment."""
    source = os.environ if environ is None else environ
    # A remote URL cannot select an environment by relying on Settings' local
    # development default. Require the operator to bind it explicitly first.
    if "JOUS_ENVIRONMENT" not in source:
        for variable in ("JOUS_DATABASE_URL", "JOUS_ECONOMIC_PROCESSOR_DATABASE_URL"):
            raw = source.get(variable)
            if raw:
                try:
                    host = urlsplit(raw).hostname
                except ValueError:
                    host = None
                if host and not is_loopback_host(host):
                    raise ConfigurationError("Managed database configuration requires JOUS_ENVIRONMENT")
    names = {
        "environment": "JOUS_ENVIRONMENT",
        "service_name": "JOUS_SERVICE_NAME",
        "log_level": "JOUS_LOG_LEVEL",
        "api_host": "JOUS_API_HOST",
        "api_port": "JOUS_API_PORT",
        "database_url": "JOUS_DATABASE_URL",
        "economic_processor_database_url": "JOUS_ECONOMIC_PROCESSOR_DATABASE_URL",
        "hf_inference_token": "JOUS_HF_INFERENCE_TOKEN",
        "hf_credential_authority_ref": "JOUS_HF_CREDENTIAL_AUTHORITY_REF",
        "openrouter_api_key": "JOUS_OPENROUTER_API_KEY",
        "openrouter_credential_authority_ref": "JOUS_OPENROUTER_CREDENTIAL_AUTHORITY_REF",
        "vercel_ai_gateway_api_key": "JOUS_VERCEL_AI_GATEWAY_API_KEY",
        "vercel_gateway_credential_authority_ref": "JOUS_VERCEL_GATEWAY_CREDENTIAL_AUTHORITY_REF",
        "deepinfra_api_key": "JOUS_DEEPINFRA_API_KEY",
        "deepinfra_credential_authority_ref": "JOUS_DEEPINFRA_CREDENTIAL_AUTHORITY_REF",
        "google_cloud_project_id": "JOUS_GOOGLE_CLOUD_PROJECT_ID",
        "database_timeout_seconds": "JOUS_DATABASE_TIMEOUT_SECONDS",
        "database_security_validation_timeout_seconds": "JOUS_DATABASE_SECURITY_VALIDATION_TIMEOUT_SECONDS",
        "database_ca_file": "JOUS_DATABASE_CA_FILE",
        "database_target_contract": "JOUS_DATABASE_TARGET_CONTRACT",
        "auth_issuer": "JOUS_AUTH_ISSUER",
        "auth_audience": "JOUS_AUTH_AUDIENCE",
        "auth_jwks_url": "JOUS_AUTH_JWKS_URL",
    }
    values = {field: source[name] for field, name in names.items() if name in source}
    try:
        return Settings.model_validate(values)
    except ValidationError as exc:
        fields = sorted({names.get(str(e["loc"][0]), "JOUS_DATABASE_URL")
                         if e["loc"] else "JOUS_DATABASE_URL"
                         for e in exc.errors(include_input=False, include_context=False)})
        raise ConfigurationError("Invalid Jous configuration: " + ", ".join(fields)) from None


def load_migration_settings(environ: Mapping[str, str] | None = None) -> MigrationSettings:
    """Admin tooling only. Runtime settings never ingest this secret; no fallback."""
    source = os.environ if environ is None else environ
    value = source.get("JOUS_MIGRATION_DATABASE_URL")
    if not value:
        raise ConfigurationError("Migrations require JOUS_MIGRATION_DATABASE_URL")
    environment = source.get("JOUS_ENVIRONMENT")
    if environment not in {"production", "development"}:
        raise ConfigurationError("Migrations require an explicit JOUS_ENVIRONMENT")
    purpose = source.get("JOUS_MIGRATION_PURPOSE", "standard")
    if environment == "development":
        if purpose != "development_bootstrap":
            raise ConfigurationError("Development migrations require bootstrap authority")
        try:
            return MigrationSettings.model_validate({
                "environment": environment,
                "database_url": value,
                "database_target_contract": source.get("JOUS_DATABASE_TARGET_CONTRACT"),
                "database_ca_file": source.get("JOUS_DATABASE_CA_FILE"),
                "database_timeout_seconds": source.get("JOUS_DATABASE_TIMEOUT_SECONDS", "5"),
                "database_security_validation_timeout_seconds": source.get(
                    "JOUS_DATABASE_SECURITY_VALIDATION_TIMEOUT_SECONDS", "20"),
                "migration_purpose": purpose,
            })
        except (ValidationError, ValueError):
            raise ConfigurationError("Invalid development bootstrap configuration") from None
    if purpose != "standard":
        raise ConfigurationError("Migration purpose is not approved for this environment")
    # Reuse PostgreSQL validation without ingesting runtime/authentication settings.
    try:
        settings = load_settings({"JOUS_DATABASE_URL": value,
            "JOUS_ENVIRONMENT": environment,
            "JOUS_DATABASE_TIMEOUT_SECONDS": source.get("JOUS_DATABASE_TIMEOUT_SECONDS", "5"),
            "JOUS_DATABASE_SECURITY_VALIDATION_TIMEOUT_SECONDS": source.get(
                "JOUS_DATABASE_SECURITY_VALIDATION_TIMEOUT_SECONDS", "20"),
            "JOUS_DATABASE_CA_FILE": source.get("JOUS_DATABASE_CA_FILE", ""),
            **({"JOUS_DATABASE_TARGET_CONTRACT": source["JOUS_DATABASE_TARGET_CONTRACT"]}
               if "JOUS_DATABASE_TARGET_CONTRACT" in source else {})})
        return MigrationSettings.model_validate({**settings.model_dump(),
                                                  "migration_purpose": "standard"})
    except ConfigurationError:
        raise ConfigurationError("Invalid migration configuration") from None
