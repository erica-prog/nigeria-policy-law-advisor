-- One-time links for invitations and password reset (docs/43; docs/39 D5).
--
-- Only the SHA-256 of a token is stored. A link is single-use and expires;
-- completing one sets users.password_changed_at, which ends older sessions.
-- The table is global like `users`: whoever opens a link is not logged in, so
-- there is no tenant to scope the lookup by. The firm is recorded per link.
ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL;
ALTER TABLE users ADD COLUMN IF NOT EXISTS password_changed_at TIMESTAMPTZ;

CREATE TABLE one_time_links (
    token_hash TEXT PRIMARY KEY,
    username TEXT NOT NULL REFERENCES users (username) ON DELETE CASCADE,
    tenant_id TEXT NOT NULL REFERENCES tenants (tenant_id),
    purpose TEXT NOT NULL CHECK (purpose IN ('invite', 'reset')),
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    used_at TIMESTAMPTZ
);
CREATE INDEX one_time_links_open_by_user ON one_time_links (username) WHERE used_at IS NULL;

GRANT SELECT, INSERT, UPDATE ON one_time_links TO policy_advisor_app;
ALTER TABLE one_time_links ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS app_all ON one_time_links;
CREATE POLICY app_all ON one_time_links FOR ALL TO policy_advisor_app USING (true) WITH CHECK (true);
DO $$
DECLARE
    api_role TEXT;
BEGIN
    FOREACH api_role IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT FROM pg_roles WHERE rolname = api_role) THEN
            EXECUTE format('REVOKE ALL ON one_time_links FROM %I', api_role);
        END IF;
    END LOOP;
END
$$;
