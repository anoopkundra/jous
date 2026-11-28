"""Allow truthful provider-count evidence alongside frozen Qwen evidence.

No route is admitted by this schema change. Existing Qwen rows retain their
original field requirements; OpenAI count evidence has a disjoint contract and
does not populate a tokenizer manifest.
"""
from alembic import op


revision = "0014_openai_input_count"
down_revision = "0013_provider_neutral_admission"
branch_labels = None
depends_on = None


UPGRADE_SQL = (
    "SET LOCAL search_path = pg_catalog",
    "SET LOCAL lock_timeout = '3s'",
    "SET LOCAL statement_timeout = '20s'",
    "ALTER TABLE public.tasks ALTER COLUMN tokenizer_manifest_sha256 DROP NOT NULL",
    "ALTER TABLE public.tasks DROP CONSTRAINT ck_tasks_hash_lengths",
    "ALTER TABLE public.tasks ADD CONSTRAINT ck_tasks_hash_lengths CHECK "
    "(octet_length(request_sha256)=32 AND octet_length(context_sha256)=32 AND "
    "((token_bound_method='LOCAL_PROVISIONAL' AND octet_length(tokenizer_manifest_sha256)=32) OR "
    "(token_bound_method='OPENAI_RESPONSES_INPUT_COUNT_V1' AND tokenizer_manifest_sha256 IS NULL)))",
    "ALTER TABLE public.tasks DROP CONSTRAINT ck_tasks_json_shapes",
    "ALTER TABLE public.tasks ADD CONSTRAINT ck_tasks_json_shapes CHECK "
    "(jsonb_typeof(context_package)='object' AND context_package ? 'schema_version' AND context_package->'schema_version'='1'::jsonb AND "
    "jsonb_typeof(request_parameters)='object' AND request_parameters ? 'schema_version' AND request_parameters->'schema_version'='1'::jsonb AND "
    "jsonb_typeof(token_bound_evidence)='object' AND token_bound_evidence ? 'schema_version' AND token_bound_evidence->'schema_version'='1'::jsonb AND "
    "context_package ?& ARRAY['snapshot','instruction','provenance'] AND jsonb_typeof(context_package->'snapshot')='object' AND "
    "jsonb_typeof(context_package->'instruction')='object' AND jsonb_typeof(context_package->'provenance')='object' AND "
    "request_parameters ?& ARRAY['route_id','catalog_digest','route_snapshot','limits','execution'] AND "
    "jsonb_typeof(request_parameters->'route_id')='string' AND jsonb_typeof(request_parameters->'catalog_digest')='string' AND "
    "jsonb_typeof(request_parameters->'route_snapshot')='object' AND jsonb_typeof(request_parameters->'limits')='object' AND "
    "jsonb_typeof(request_parameters->'execution')='object' AND "
    "((token_bound_method='LOCAL_PROVISIONAL' AND token_bound_evidence ?& ARRAY['asset_revision','asset_hashes','method','template_branch','input_token_upper_bound','context_capacity','output_allowance','safety_margin','hosted_authority_state'] AND "
    "jsonb_typeof(token_bound_evidence->'asset_hashes')='object' AND jsonb_typeof(token_bound_evidence->'context_capacity')='number' AND "
    "jsonb_typeof(token_bound_evidence->'method')='string' AND jsonb_typeof(token_bound_evidence->'hosted_authority_state')='string') OR "
    "(token_bound_method='OPENAI_RESPONSES_INPUT_COUNT_V1' AND token_bound_evidence ?& ARRAY['schema_version','operation','model_id','request_sha256','context_sha256','provider_count','response_object','connection_id','credential_version','preflight_expires_at','preflight_authorization_sha256','verification_status','output_allowance','context_capacity'] AND "
    "jsonb_typeof(token_bound_evidence->'provider_count')='number' AND "
    "jsonb_typeof(token_bound_evidence->'output_allowance')='number' AND jsonb_typeof(token_bound_evidence->'context_capacity')='number' AND "
    "token_bound_evidence->>'operation'='OPENAI_INPUT_COUNT' AND "
    "token_bound_evidence->>'response_object'='response.input_tokens' AND token_bound_evidence->>'verification_status'='VERIFIED'))) ",
    "ALTER TABLE public.tasks DROP CONSTRAINT ck_tasks_token_bounds",
    "ALTER TABLE public.tasks ADD CONSTRAINT ck_tasks_token_bounds CHECK "
    "(((token_bound_method='LOCAL_PROVISIONAL' AND input_token_upper_bound BETWEEN 0 AND 28467 AND output_allowance=1024 AND "
    "safety_margin=3277 AND input_token_upper_bound+output_allowance+safety_margin<=32768) OR "
    "(token_bound_method='OPENAI_RESPONSES_INPUT_COUNT_V1' AND input_token_upper_bound>=0 AND output_allowance BETWEEN 1 AND 32768 AND "
    "safety_margin=0 AND token_bound_evidence->'output_allowance'=to_jsonb(output_allowance) AND "
    "CASE WHEN jsonb_typeof(token_bound_evidence->'provider_count')='number' AND "
    "token_bound_evidence->>'provider_count' ~ '^(0|[1-9][0-9]{0,9})$' AND "
    "jsonb_typeof(token_bound_evidence->'context_capacity')='number' AND "
    "token_bound_evidence->>'context_capacity' ~ '^[1-9][0-9]{0,9}$' THEN "
    "(token_bound_evidence->>'provider_count')::numeric<=2147483647 AND "
    "input_token_upper_bound::numeric=(token_bound_evidence->>'provider_count')::numeric AND "
    "input_token_upper_bound::numeric+output_allowance<=(token_bound_evidence->>'context_capacity')::numeric ELSE false END)))",
)

DOWNGRADE_SQL = (
    "SET LOCAL search_path = pg_catalog",
    "SET LOCAL lock_timeout = '3s'",
    "SET LOCAL statement_timeout = '20s'",
    "ALTER TABLE public.tasks DROP CONSTRAINT ck_tasks_token_bounds",
    "ALTER TABLE public.tasks ADD CONSTRAINT ck_tasks_token_bounds CHECK "
    "(input_token_upper_bound BETWEEN 0 AND 28467 AND output_allowance=1024 AND safety_margin=3277 AND "
    "input_token_upper_bound+output_allowance+safety_margin<=32768)",
    "ALTER TABLE public.tasks DROP CONSTRAINT ck_tasks_json_shapes",
    "ALTER TABLE public.tasks ADD CONSTRAINT ck_tasks_json_shapes CHECK "
    "(jsonb_typeof(context_package)='object' AND context_package ? 'schema_version' AND context_package->'schema_version'='1'::jsonb AND "
    "jsonb_typeof(request_parameters)='object' AND request_parameters ? 'schema_version' AND request_parameters->'schema_version'='1'::jsonb AND "
    "jsonb_typeof(token_bound_evidence)='object' AND token_bound_evidence ? 'schema_version' AND token_bound_evidence->'schema_version'='1'::jsonb AND "
    "context_package ?& ARRAY['snapshot','instruction','provenance'] AND jsonb_typeof(context_package->'snapshot')='object' AND "
    "jsonb_typeof(context_package->'instruction')='object' AND jsonb_typeof(context_package->'provenance')='object' AND "
    "request_parameters ?& ARRAY['route_id','catalog_digest','route_snapshot','limits','execution'] AND "
    "jsonb_typeof(request_parameters->'route_id')='string' AND jsonb_typeof(request_parameters->'catalog_digest')='string' AND "
    "jsonb_typeof(request_parameters->'route_snapshot')='object' AND jsonb_typeof(request_parameters->'limits')='object' AND "
    "jsonb_typeof(request_parameters->'execution')='object' AND token_bound_evidence ?& ARRAY['asset_revision','asset_hashes','method','template_branch','input_token_upper_bound','context_capacity','output_allowance','safety_margin','hosted_authority_state'] AND "
    "jsonb_typeof(token_bound_evidence->'asset_hashes')='object' AND jsonb_typeof(token_bound_evidence->'context_capacity')='number' AND "
    "jsonb_typeof(token_bound_evidence->'method')='string' AND jsonb_typeof(token_bound_evidence->'hosted_authority_state')='string')",
    "ALTER TABLE public.tasks DROP CONSTRAINT ck_tasks_hash_lengths",
    "ALTER TABLE public.tasks ADD CONSTRAINT ck_tasks_hash_lengths CHECK "
    "(octet_length(request_sha256)=32 AND octet_length(context_sha256)=32 AND octet_length(tokenizer_manifest_sha256)=32)",
    "ALTER TABLE public.tasks ALTER COLUMN tokenizer_manifest_sha256 SET NOT NULL",
)


def upgrade():
    for statement in UPGRADE_SQL:
        op.execute(statement)


def downgrade():
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
