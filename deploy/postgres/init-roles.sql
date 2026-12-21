-- Least-privilege PostgreSQL role separation for Complyr.
-- Run once as superuser when provisioning a new PostgreSQL instance.
-- Replace placeholder passwords via your secrets manager (never commit real passwords).

CREATE ROLE complyr_migrator WITH LOGIN PASSWORD 'CHANGE_ME_MIGRATOR';
CREATE ROLE complyr_app      WITH LOGIN PASSWORD 'CHANGE_ME_APP';

-- Migrator owns the schema and runs Alembic upgrades.
GRANT ALL PRIVILEGES ON DATABASE complyr TO complyr_migrator;
GRANT ALL PRIVILEGES ON SCHEMA public TO complyr_migrator;

-- App role gets DML only (no DROP TABLE, ALTER TABLE, or DDL).
GRANT CONNECT ON DATABASE complyr TO complyr_app;
GRANT USAGE ON SCHEMA public TO complyr_app;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO complyr_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO complyr_app;

-- Ensure future tables created by complyr_migrator inherit least-privilege grants.
ALTER DEFAULT PRIVILEGES FOR ROLE complyr_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE ON TABLES TO complyr_app;
ALTER DEFAULT PRIVILEGES FOR ROLE complyr_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO complyr_app;
