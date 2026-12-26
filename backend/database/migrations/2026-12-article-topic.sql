-- Stop repeat topics (launch plan L29): records what each article is about, as the title of the Wikipedia page it was
-- written from, so the pipeline never picks it again. Run it before the pipeline, a published draft, a reprocess or an
-- image backfill next saves an article: every save needs the column. Safe to run twice.

ALTER TABLE articles ADD COLUMN IF NOT EXISTS topic TEXT NOT NULL DEFAULT '';

-- The articles written before this column existed, from their own Wikipedia citations
UPDATE articles SET topic = written.topic
FROM (VALUES
    ('art_20260705_001', 'Rani of Jhansi'),
    ('art_20260705_002', 'Battle of Haldighati'),
    ('art_20260709_001', 'Iron pillar of Delhi'),
    ('art_20260709_002', 'Chauri Chaura incident'),
    ('art_20260709_003', 'Nalanda mahavihara'),
    ('art_20260923_001', 'Mohenjo-daro'),
    ('art_20261005_001', 'Ashoka'),
    ('art_20261226_001', 'Battle of Plassey')
) AS written (id, topic)
WHERE articles.id = written.id AND articles.topic = '';
