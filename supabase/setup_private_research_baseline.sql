-- Schema only. Private document content is never committed here.
create schema if not exists scheme_intel_private;
revoke all on schema scheme_intel_private from public, anon, authenticated;
grant usage on schema scheme_intel_private to service_role;

create table if not exists scheme_intel_private.research_documents (
  document_key text primary key,
  title text not null,
  as_of_label text not null,
  extracted_lines jsonb not null check (jsonb_typeof(extracted_lines) = 'array'),
  added_at timestamptz not null default now()
);
create table if not exists scheme_intel_private.cdmo_baseline_profiles (
  ticker text primary key check (ticker ~ '^[A-Z0-9][A-Z0-9&-]{0,24}$'),
  document_key text not null references scheme_intel_private.research_documents(document_key),
  as_of_label text not null,
  profile jsonb not null check (jsonb_typeof(profile) = 'object')
);
alter table scheme_intel_private.research_documents enable row level security;
alter table scheme_intel_private.cdmo_baseline_profiles enable row level security;
revoke all on scheme_intel_private.research_documents, scheme_intel_private.cdmo_baseline_profiles from public, anon, authenticated, service_role;
grant select on scheme_intel_private.cdmo_baseline_profiles to service_role;

create or replace function public.scheme_intel_read_cdmo_baseline(p_ticker text)
returns table (ticker text, as_of_label text, profile jsonb)
language sql stable security invoker set search_path = ''
as $$
  select p.ticker, p.as_of_label, p.profile
  from scheme_intel_private.cdmo_baseline_profiles p
  where p.ticker = pg_catalog.upper(pg_catalog.btrim(p_ticker))
  limit 1
$$;
revoke all on function public.scheme_intel_read_cdmo_baseline(text) from public, anon, authenticated;
grant execute on function public.scheme_intel_read_cdmo_baseline(text) to service_role;
