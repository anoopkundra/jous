"""Foundational identity and ownership records only; no workflows or vendor coupling."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index,
                        String, Text, UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from .persistence import Base, Record


class User(Record, Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("auth_issuer", "auth_subject", name="uq_users_auth_identity"),
        CheckConstraint("(auth_issuer IS NULL AND auth_subject IS NULL) OR "
                        "(auth_issuer IS NOT NULL AND auth_subject IS NOT NULL AND "
                        "length(btrim(auth_issuer)) > 0 AND length(btrim(auth_subject)) > 0)",
                        name="auth_identity_pair"),
        CheckConstraint("length(btrim(status)) > 0", name="status_nonblank"),
    )
    auth_issuer: Mapped[str | None] = mapped_column(String(255))
    auth_subject: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), server_default="active")


class Organization(Record, Base):
    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint("length(btrim(name)) > 0", name="name_nonblank"),
        CheckConstraint("length(btrim(status)) > 0", name="status_nonblank"),
    )
    name: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), server_default="active")


class OrganizationMembership(Record, Base):
    __tablename__ = "organization_memberships"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_organization_memberships_organization_user"),
        Index("ix_organization_memberships_user_id", "user_id"),
        CheckConstraint("length(btrim(role)) > 0", name="role_nonblank"),
        CheckConstraint("length(btrim(status)) > 0", name="status_nonblank"),
    )
    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    role: Mapped[str] = mapped_column(String(32), server_default="member")
    status: Mapped[str] = mapped_column(String(32), server_default="active")


class Project(Record, Base):
    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_projects_organization_id_id"),
        Index("ix_projects_organization_id", "organization_id"),
        CheckConstraint("length(btrim(name)) > 0", name="name_nonblank"),
        CheckConstraint("length(btrim(status)) > 0", name="status_nonblank"),
    )
    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), server_default="active")


class ProviderConnection(Record, Base):
    """Safe connection metadata. Secret material and external resource names never live here."""
    __tablename__ = "provider_connections"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_provider_connections_org_id"),
        Index("ix_provider_connections_org_provider_status", "organization_id", "provider_id", "status"),
        CheckConstraint("provider_id IN ('openai')", name="provider_registered"),
        CheckConstraint("authorization_type IN ('API_KEY','SERVICE_ACCOUNT','OAUTH',"
                        "'DELEGATED_AUTHORIZATION','DELEGATED_BILLING','CLOUD_IAM','WORKLOAD_IDENTITY')",
                        name="authorization_type_registered"),
        CheckConstraint("status IN ('ACTIVE','INVALID','REVOKED')", name="lifecycle_status"),
        CheckConstraint("validation_status IN ('NOT_VALIDATED','VALIDATION_FAILED')",
                        name="validation_status"),
        CheckConstraint("credential_version >= 1", name="credential_version_positive"),
        CheckConstraint("display_label IS NULL OR (length(btrim(display_label)) BETWEEN 1 AND 120 AND "
                        "display_label !~ '[[:cntrl:]]')", name="display_label_safe"),
        CheckConstraint("(status='REVOKED') = (revoked_at IS NOT NULL)", name="revocation_timestamp"),
    )
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"))
    provider_id: Mapped[str] = mapped_column(String(32))
    authorization_type: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), server_default="ACTIVE")
    validation_status: Mapped[str] = mapped_column(String(24), server_default="NOT_VALIDATED")
    credential_version: Mapped[int]
    secret_handle: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, default=uuid4)
    display_label: Mapped[str | None] = mapped_column(String(120))
    created_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    last_validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProviderConnectionEvent(Base):
    """Append-only, secret-free lifecycle evidence."""
    __tablename__ = "provider_connection_events"
    __table_args__ = (
        CheckConstraint("operation IN ('CONNECT','ROTATE','REVOKE')", name="operation_registered"),
        CheckConstraint("result_category IN ('SUCCEEDED','AUTHORITY_CLEANUP_PENDING')",
                        name="result_registered"),
        CheckConstraint("credential_version >= 1", name="credential_version_positive"),
    )
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    connection_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    credential_version: Mapped[int] = mapped_column(nullable=False)
    actor_user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    operation: Mapped[str] = mapped_column(String(16), nullable=False)
    result_category: Mapped[str] = mapped_column(String(32), nullable=False)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
                                                 server_default=func.now())


class ProviderDataTransmissionAuthorization(Record, Base):
    """Auditable purpose grant; contains no credential or provider payload."""
    __tablename__ = "provider_data_transmission_authorizations"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_provider_transmission_org_id"),
        UniqueConstraint("organization_id", "connection_id", "authorization_version",
                         name="uq_provider_transmission_connection_version"),
        Index("ix_provider_transmission_org_connection", "organization_id", "connection_id"),
        CheckConstraint("provider_id = 'openai'", name="provider_registered"),
        CheckConstraint("authorization_version >= 1", name="version_positive"),
        CheckConstraint("policy_version = 'jous.openai.data-transmission.v1'", name="policy_registered"),
        CheckConstraint("allow_input_count OR allow_responses_execution", name="purpose_nonempty"),
        CheckConstraint("(revoked_at IS NULL) = (revoked_by_user_id IS NULL)", name="revocation_pair"),
        ForeignKeyConstraint(
            ["organization_id", "connection_id"],
            ["provider_connections.organization_id", "provider_connections.id"],
            name="fk_provider_transmission_connection", ondelete="RESTRICT"),
    )
    organization_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    connection_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    provider_id: Mapped[str] = mapped_column(String(32), nullable=False)
    authorization_version: Mapped[int] = mapped_column(nullable=False)
    allow_input_count: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
    allow_responses_execution: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    revoked_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def purposes(self):
        from .provider_data_transmission import OPENAI_INPUT_COUNT, OPENAI_RESPONSES_EXECUTION
        return frozenset(p for p, allowed in ((OPENAI_INPUT_COUNT, self.allow_input_count),
                                               (OPENAI_RESPONSES_EXECUTION, self.allow_responses_execution))
                         if allowed)
