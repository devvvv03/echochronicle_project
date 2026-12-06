create extension if not exists vector;
create table documents(id uuid primary key default gen_random_uuid(), title text, doc_date date, sha256 text unique, summary text, extracted jsonb, storage_path text, access_count int default 0, last_accessed timestamptz, created_at timestamptz default now());
create table chunks(id uuid primary key default gen_random_uuid(), document_id uuid references documents on delete cascade, content text, embedding vector(1536));
create table conflicts(id uuid primary key default gen_random_uuid(), topic text, statement_a text, doc_a uuid, statement_b text, doc_b uuid, explanation text, status text default 'Unresolved');
create index on chunks using ivfflat (embedding vector_cosine_ops);
create or replace function match_chunks(query_embedding vector(1536), match_count int) returns table(document_id uuid, content text, similarity float) language sql as $$
select document_id, content, 1-(embedding <=> query_embedding) from chunks order by embedding <=> query_embedding limit match_count $$;
