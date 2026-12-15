-- Read-only monitoring role for scripts/db_health.py (docs/DB_OWNER_STEPS.md, step 4).
--
-- Run once, as the database owner, connected to the application database:
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/db/db_health_role.sql
--
-- First replace <CHOOSE_A_PASSWORD> with a new random password (for example
-- `openssl rand -base64 24`). Keep it only in the GitHub secret
-- DB_HEALTH_DATABASE_URL; never commit it or paste it into an issue or chat.
--
-- What scripts/db_health.py reads, and why these grants are enough:
--   * pg_database_size(current_database())  -> needs CONNECT on the database
--   * pg_class / pg_namespace / pg_total_relation_size / pg_stat_user_tables
--                                           -> readable by every role
--   * pg_extension, pg_stat_statements      -> readable by every role; the query
--     text of OTHER roles' statements needs pg_read_all_stats
-- The role gets no privilege on any application table, so it can't read rows.
--
-- Lock impact: none on application tables (catalog changes only).
-- Rollback: see the end of this file.

-- 1. The login role. NOSUPERUSER/NOCREATEDB/NOCREATEROLE are the defaults, spelled
--    out. CONNECTION LIMIT keeps a runaway job from using up the connection slots.
CREATE ROLE qa_hub_monitor WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    CONNECTION LIMIT 3 PASSWORD '<CHOOSE_A_PASSWORD>';

-- 2. Every session starts read-only (scripts/db_health.py also opens
--    BEGIN READ ONLY). This is a guard rail, not a permission boundary: the real
--    boundary is that the role is granted nothing it could write to.
ALTER ROLE qa_hub_monitor SET default_transaction_read_only = on;
ALTER ROLE qa_hub_monitor SET statement_timeout = '30s';

-- 3. CONNECT on this database (its name is read, so nothing to edit here).
DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO qa_hub_monitor', current_database());
END
$$;

-- 4. Statistics of all roles (pg_stat_statements query texts). pg_monitor would
--    also work but grants more (pg_read_all_settings, pg_stat_scan_tables).
--    On Neon: check that the owner role may grant it. If it is refused, skip
--    this line; the report still runs and shows other roles' query texts as
--    "<insufficient privilege>".
GRANT pg_read_all_stats TO qa_hub_monitor;

-- 5. Slow-query statistics. Neon's docs say pg_stat_statements can be installed
--    on any Neon project with this statement; Neon drops the statistics when the
--    compute restarts or scales to zero. On a self-hosted server it also needs
--    shared_preload_libraries = 'pg_stat_statements' and a restart.
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- Rollback (run as the database owner; DROP EXTENSION only if nothing else uses it):
--   REVOKE pg_read_all_stats FROM qa_hub_monitor;
--   DROP OWNED BY qa_hub_monitor;   -- removes its grants in this database
--   DROP ROLE qa_hub_monitor;
--   -- DROP EXTENSION IF EXISTS pg_stat_statements;
