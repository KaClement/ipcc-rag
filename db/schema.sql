-- IPCC_RAG schema: structured RAG on Postgres + pgvector.
-- {dim} is replaced by the embedding dimension of the chosen model (scripts/load_db.py).
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS documents (
  doc_id       text PRIMARY KEY,
  report       text NOT NULL,              -- SYR | WGI | WGII | WGIII
  kind         text,                       -- syr | spm | ts | chapter | ccp | atlas | annex
  title        text,
  source_path  text,
  page_start   int,
  page_end     int,
  n_pages      int,
  raw_json     text,
  processed_at text
);

CREATE TABLE IF NOT EXISTS sections (
  section_id   text PRIMARY KEY,
  doc_id       text NOT NULL REFERENCES documents ON DELETE CASCADE,
  parent_id    text REFERENCES sections ON DELETE CASCADE,
  part         text,
  kind         text,                       -- part | section | box | box_heading | heading | statement
  number       text,                       -- A.1 / 2.3.1 / TS.2 / Box 2.1
  title        text,
  level        real,
  depth        int,
  path         text[],
  page_start   int,
  seq          int
);
CREATE INDEX IF NOT EXISTS sections_doc ON sections (doc_id);
CREATE INDEX IF NOT EXISTS sections_number ON sections (number);
CREATE INDEX IF NOT EXISTS sections_parent ON sections (parent_id);

CREATE TABLE IF NOT EXISTS elements (
  element_id   text PRIMARY KEY,
  doc_id       text NOT NULL REFERENCES documents ON DELETE CASCADE,
  section_id   text REFERENCES sections ON DELETE CASCADE,
  seq          int,
  label        text,
  text         text,
  page_pdf     int,
  page_printed text,
  bbox_l real, bbox_t real, bbox_r real, bbox_b real,
  n_chars      int,
  confidence_terms text[]
);
CREATE INDEX IF NOT EXISTS elements_section ON elements (section_id, seq);

CREATE TABLE IF NOT EXISTS figures (
  figure_id    text PRIMARY KEY,
  doc_id       text NOT NULL REFERENCES documents ON DELETE CASCADE,
  section_id   text REFERENCES sections ON DELETE CASCADE,
  label        text,
  number       text,
  caption      text,
  pages        int[],
  page_printed text,
  image_paths  text[],
  n_pictures   int,
  assignment   text,
  inner_text   text[],
  figure_type  text,
  description  text,
  key_findings text[],
  variables    text[],
  regions      text[],
  scenarios    text[],
  time_period  text
);
CREATE INDEX IF NOT EXISTS figures_number ON figures (number);

CREATE TABLE IF NOT EXISTS tables (
  table_id     text PRIMARY KEY,
  doc_id       text NOT NULL REFERENCES documents ON DELETE CASCADE,
  section_id   text REFERENCES sections ON DELETE CASCADE,
  seq          int,
  kind         text,                       -- data | toc
  label        text,
  number       text,
  caption      text,
  page_pdf     int,
  page_printed text,
  n_rows       int,
  n_cols       int,
  numeric_ratio real,
  markdown     text,
  csv_path     text
);

CREATE TABLE IF NOT EXISTS table_cells (
  table_id      text NOT NULL REFERENCES tables ON DELETE CASCADE,
  "row"         int NOT NULL,
  col           int NOT NULL,
  row_span      int,
  col_span      int,
  text          text,
  is_col_header boolean,
  is_row_header boolean,
  PRIMARY KEY (table_id, "row", col)
);

-- Links: element/figure/table -> figure/table/section. dst_id is NULL until resolved
-- (target in a document not loaded yet, or not detected); dst_ref keeps the raw reference.
CREATE TABLE IF NOT EXISTS edges (
  edge_id      bigserial PRIMARY KEY,
  src_id       text NOT NULL,
  src_type     text NOT NULL,
  edge_type    text NOT NULL,              -- cites_figure | cites_table | cross_ref | cross_ref_external
  dst_type     text,
  dst_id       text,
  dst_report   text,
  dst_kind     text,
  dst_part     text,
  dst_number   text,
  dst_ref      text,
  src_doc      text NOT NULL REFERENCES documents (doc_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS edges_src ON edges (src_id);
CREATE INDEX IF NOT EXISTS edges_dst ON edges (dst_id);

-- What gets retrieved: text, figure and table chunks.
CREATE TABLE IF NOT EXISTS chunks (
  chunk_id     text PRIMARY KEY,
  doc_id       text NOT NULL REFERENCES documents ON DELETE CASCADE,
  report       text NOT NULL,
  kind         text NOT NULL,              -- text | figure | table
  section_id   text REFERENCES sections ON DELETE CASCADE,
  figure_id    text REFERENCES figures ON DELETE CASCADE,
  table_id     text REFERENCES tables ON DELETE CASCADE,
  element_ids  text[],
  seq          int,
  page_start   int,
  page_end     int,
  page_printed text,
  confidence_terms text[],
  figure_ids   text[],
  table_ids    text[],
  cross_refs   text[],
  context      text,
  text         text,
  search_text  text,
  n_chars      int,
  embedding    vector({dim})
);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks (doc_id);
CREATE INDEX IF NOT EXISTS chunks_report ON chunks (report);
CREATE INDEX IF NOT EXISTS chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops)
  WITH (m = 16, ef_construction = 128);
