-- Unpublished stories stay unread: a Storage policy let anyone holding the app's public key list the `articles` bucket,
-- and so find and open the text of a scheduled or withdrawn story. This stops everyone but the pipeline (the service
-- role) from listing, adding, changing or deleting files there and in `article-drafts`, whatever other policies allow.
-- Readers are unaffected: the bucket stays public, so a file still opens by its exact path, which the app reads from a
-- live article's row and which nobody can guess (it holds a hash of the text; not so for an article last saved before
-- 2026-10-04, whose path is only its date and id). Safe to run twice.
DO $$
BEGIN
    IF to_regclass('storage.objects') IS NOT NULL THEN  -- absent on a plain Postgres, as in tools/local-stack
        DROP POLICY IF EXISTS "Only the pipeline manages article files" ON storage.objects;
        CREATE POLICY "Only the pipeline manages article files"
            ON storage.objects AS RESTRICTIVE FOR ALL TO anon, authenticated
            USING (bucket_id NOT IN ('articles', 'article-drafts'))
            WITH CHECK (bucket_id NOT IN ('articles', 'article-drafts'));
    END IF;
END $$;
