-- Hide populate implementation wording without changing the key value.
UPDATE api_keys SET name = 'demo' WHERE name LIKE 'known key%';

-- Confirmed at 6.0.9: Populate.php ignores experiment.user and chooses a random team user.
-- Only the dedicated compose mysql service receives this SQL on stdin.
UPDATE experiments
SET userid = (SELECT userid FROM users WHERE email = 'demo@example.org')
WHERE title IN ('Demo experiment 1', 'Demo experiment 2',
                 'デモ実験 1', 'デモ実験 2');
UPDATE experiments
SET userid = (SELECT userid FROM users WHERE email = 'demo-b@example.org')
WHERE title IN ('Demo experiment 3', 'Demo experiment 4', 'デモ実験 3', 'デモ実験 4');

-- The list API sorts by modified_at DESC. Ownership updates above can trigger
-- ON UPDATE CURRENT_TIMESTAMP, so explicitly set fixed timestamps last.
-- Preserve the localized categories assigned by render.py.
UPDATE experiments
SET modified_at = '2026-01-01 12:00:00'
WHERE title IN ('Demo experiment 1', 'デモ実験 1');
UPDATE experiments
SET modified_at = '2026-01-02 12:00:00'
WHERE title IN ('Demo experiment 2', 'デモ実験 2');
UPDATE experiments
SET modified_at = '2026-01-03 12:00:00'
WHERE title IN ('Demo experiment 3', 'デモ実験 3');
UPDATE experiments
SET modified_at = '2026-01-04 12:00:00'
WHERE title IN ('Demo experiment 4', 'デモ実験 4');
