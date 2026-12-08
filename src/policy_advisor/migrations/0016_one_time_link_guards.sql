-- Guards on one-time links found in the F4 security review (docs/43).
--
-- `outcome` says whether a closed link set the password ('completed') or was
-- replaced ('voided'); `used_at` alone could not tell the two apart. Links
-- closed before this migration keep a NULL outcome: their history is unknown.
--
-- At most one open link per user. The application already locks the user's
-- row while it voids and issues, so this index is the backstop: two issues
-- that somehow ran side by side would fail rather than leave two live links.
ALTER TABLE one_time_links ADD COLUMN IF NOT EXISTS outcome TEXT
    CHECK (outcome IN ('completed', 'voided'));
ALTER TABLE one_time_links ADD CONSTRAINT one_time_links_outcome_when_closed
    CHECK (outcome IS NULL OR used_at IS NOT NULL);

UPDATE one_time_links AS older SET used_at = now(), outcome = 'voided'
WHERE older.used_at IS NULL
  AND EXISTS (
      SELECT 1 FROM one_time_links AS newer
      WHERE newer.username = older.username
        AND newer.used_at IS NULL
        AND (newer.created_at, newer.token_hash) > (older.created_at, older.token_hash)
  );

DROP INDEX IF EXISTS one_time_links_open_by_user;
CREATE UNIQUE INDEX one_time_links_one_open_per_user ON one_time_links (username)
    WHERE used_at IS NULL;
