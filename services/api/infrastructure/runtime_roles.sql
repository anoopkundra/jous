-- NOT EXECUTED. Founder review is mandatory before any managed mutation.
-- Run only with separately authorized administrative credentials.
-- No password is embedded: runtime remains unusable until separately activated.
BEGIN;
DO $bootstrap$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles
             WHERE rolname IN ('jous_runtime', 'jous_security_reader')) THEN
    RAISE EXCEPTION 'Existing Jous role state requires review; bootstrap refused';
  END IF;
  CREATE ROLE jous_runtime LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB
    NOCREATEROLE NOREPLICATION NOINHERIT;
  CREATE ROLE jous_security_reader NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB
    NOCREATEROLE NOREPLICATION NOINHERIT;

  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles
                 WHERE rolname='jous_economic_processor') THEN
    CREATE ROLE jous_economic_processor LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB
      NOCREATEROLE NOREPLICATION NOINHERIT;
    GRANT USAGE ON SCHEMA public TO jous_economic_processor;
  END IF;

  -- An existing processor role is accepted only when it already matches the
  -- complete pre-migration contract. Never repair or widen an existing role.
  IF NOT EXISTS (
    SELECT 1 FROM pg_catalog.pg_roles r
    WHERE r.rolname='jous_economic_processor'
      AND r.rolcanlogin AND NOT r.rolinherit AND NOT r.rolsuper
      AND NOT r.rolcreatedb AND NOT r.rolcreaterole
      AND NOT r.rolreplication AND NOT r.rolbypassrls
      AND pg_catalog.has_schema_privilege(r.rolname,'public','USAGE')
      AND NOT pg_catalog.has_schema_privilege(r.rolname,'public','CREATE')
      AND NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_auth_members m
        WHERE m.member=r.oid OR m.roleid=r.oid
      )
      AND NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_class c WHERE c.relowner=r.oid
      )
      AND NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_namespace n WHERE n.nspowner=r.oid
      )
      AND NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_proc p WHERE p.proowner=r.oid
      )
      AND NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_type t WHERE t.typowner=r.oid
      )
      AND NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_database d WHERE d.datdba=r.oid
      )
      AND NOT EXISTS (
        SELECT 1
        FROM pg_catalog.pg_namespace n,
             LATERAL pg_catalog.aclexplode(
               COALESCE(n.nspacl, pg_catalog.acldefault('n',n.nspowner))) a
        WHERE a.grantee=r.oid
          AND NOT (n.nspname='public' AND a.privilege_type='USAGE')
      )
      AND NOT EXISTS (
        SELECT 1
        FROM pg_catalog.pg_class c,
             LATERAL pg_catalog.aclexplode(c.relacl) a
        WHERE c.relacl IS NOT NULL AND a.grantee=r.oid
      )
      AND NOT EXISTS (
        SELECT 1
        FROM pg_catalog.pg_attribute att,
             LATERAL pg_catalog.aclexplode(att.attacl) a
        WHERE att.attacl IS NOT NULL AND a.grantee=r.oid
      )
  ) THEN
    RAISE EXCEPTION 'Existing economic processor role state requires review';
  END IF;
END
$bootstrap$;
COMMIT;
-- Do not grant runtime memberships. Do not alter Supabase-managed roles.
-- Migration/admin must own the four Jous tables and have authority to assign
-- function ownership to jous_security_reader. Determine that authority in the
-- read-only managed preflight; do not grant memberships here automatically.
-- jous_economic_processor must exist before migration 0009; migrations 0001-0008
-- do not require it. DEV.1B separately adds cached_input_tokens to its usage ACL;
-- this bootstrap intentionally does not grant table/column privileges.
