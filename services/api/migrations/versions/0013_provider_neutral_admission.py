"""Require the additive server-owned admission envelope for new tasks.

The NOT VALID check preserves historic Qwen rows while PostgreSQL enforces
the envelope shape on new claims. Application validation remains responsible
for authority-specific deterministic verification.
"""
from alembic import op


revision = "0013_provider_neutral_admission"
down_revision = "0012_provider_connections"
branch_labels = None
depends_on = None


UPGRADE_SQL = (
    "SET LOCAL search_path = pg_catalog",
    "SET LOCAL lock_timeout = '3s'",
    "SET LOCAL statement_timeout = '20s'",
    "ALTER TABLE public.tasks ADD CONSTRAINT ck_tasks_admission_authority "
    "CHECK (request_parameters ? 'admission_authority' AND "
    "jsonb_typeof(request_parameters->'admission_authority')='object' AND "
    "request_parameters->'admission_authority' ?& ARRAY["
    "'schema_version','authority_type','authority_id','authority_version','compatibility',"
    "'context_sha256','request_context_sha256','context_bound','economic_quantity',"
    "'evidence_provenance','evidence_sha256'] AND "
    "octet_length((request_parameters->'admission_authority')::text)<=8192) NOT VALID",
)

DOWNGRADE_SQL = (
    "SET LOCAL search_path = pg_catalog",
    "SET LOCAL lock_timeout = '3s'",
    "SET LOCAL statement_timeout = '20s'",
    "ALTER TABLE public.tasks DROP CONSTRAINT ck_tasks_admission_authority",
)


def upgrade():
    for statement in UPGRADE_SQL:
        op.execute(statement)


def downgrade():
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
