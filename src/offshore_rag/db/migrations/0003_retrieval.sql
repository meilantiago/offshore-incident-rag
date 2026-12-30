-- The extension goes to `public` on purpose: a schema of its own search_path (each integration test) must not own it,
-- so queries name it as `public.vector` and `OPERATOR(public.<=>)`.
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

-- The one definition of the searchable text (full-text index, embedding and reranking). The excluded labels are
-- markers of the chunker, not words of the report.
CREATE FUNCTION chunk_search_text(section text, body text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT CASE
        WHEN section IS NULL OR section IN ('preamble', 'alert', 'structure_not_recognized') THEN body
        ELSE section || ' ' || body
    END
$$;

-- For full-text search only, in the index and in the query. The Postgres parser reads "galley/diner" as a file path
-- and "fell.The" as a host name, each one word. Single letters stay together ("A/C", "p.m.", "U.S."), because a loose
-- letter matches unrelated chunks. Numbers, dates and codes ("3.5", "5/8", "H2S/15MIN") do not change.
CREATE FUNCTION split_joined_words(body text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT regexp_replace(body,
        '(?<=[[:alpha:]]{2})[/.]+(?=[[:alpha:]])'      -- galley/diner, fell.A
        || '|(?<=[[:alpha:]])[/.]+(?=[[:alpha:]]{2})'  -- a.m.The
        || '|(?<=[[:digit:]])[.]+(?=[[:alpha:]]{2})'   -- 3.Rosebud
        || '|(?<![[:alnum:]])/(?=[[:alpha:]]{2})',     -- REPRESENTATIVE /SUPERVISOR
        ' ', 'g')
$$;

ALTER TABLE chunks ADD COLUMN search_vector tsvector
    GENERATED ALWAYS AS (to_tsvector('english', split_joined_words(chunk_search_text(section, text)))) STORED;
CREATE INDEX chunks_search_vector ON chunks USING gin (search_vector);

CREATE TABLE embedding_configs (
    id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    model     text NOT NULL,
    revision  text NOT NULL,
    text_form text NOT NULL,
    dimension int  NOT NULL CHECK (dimension > 0),
    UNIQUE (model, revision, text_form)
);

CREATE TABLE chunk_embeddings (
    chunk_id  bigint NOT NULL REFERENCES chunks (id) ON DELETE CASCADE,
    config_id bigint NOT NULL REFERENCES embedding_configs (id),
    embedding public.vector NOT NULL,
    truncated boolean NOT NULL,
    PRIMARY KEY (chunk_id, config_id)
);
