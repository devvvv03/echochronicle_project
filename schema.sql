create extension if not exists vector;
create table documents(id uuid primary key default gen_random_uuid(), title text, file_hash text unique not null,
  storage_path text, summary text, doc_date date, status text default 'processing', error text, created_by uuid, created_at timestamptz default now());
create table chunks(id uuid primary key default gen_random_uuid(), document_id uuid references documents on delete cascade,
  idx int, content text, embedding vector(1536));
create index on chunks using hnsw (embedding vector_cosine_ops);
create table entities(id uuid primary key default gen_random_uuid(), type text check (type in
  ('employee','project','decision','document','event','problem','solution')), name text, description text,
  metadata jsonb default '{}', document_id uuid references documents, version int default 1, supersedes uuid references entities, created_at timestamptz default now());
create table relationships(id uuid primary key default gen_random_uuid(), source_id uuid references entities on delete cascade,
  target_id uuid references entities on delete cascade, type text, explanation text, document_id uuid references documents);
create table conflicts(id uuid primary key default gen_random_uuid(), statement_a text, statement_b text,
  doc_a uuid references documents, doc_b uuid references documents, explanation text, outdated_doc uuid,
  status text default 'unresolved' check (status in ('unresolved','under_review','resolved')), resolution_note text, created_at timestamptz default now());
create or replace function match_chunks(q vector(1536), n int default 6, exclude_doc uuid default null)
returns table(document_id uuid, title text, doc_date date, content text, similarity float) language sql stable as $$
 select c.document_id, d.title, d.doc_date, c.content, 1-(c.embedding <=> q) from chunks c join documents d on d.id=c.document_id
 where exclude_doc is null or c.document_id<>exclude_doc order by c.embedding <=> q limit n $$;
