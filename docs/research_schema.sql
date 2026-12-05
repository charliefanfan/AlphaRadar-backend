
create table public.research_etfs (
 ticker text primary key check (ticker ~ '^[A-Z]{2,5}$'),
 name text not null, management_style text not null check (management_style in ('active','passive')),
 investment_scope text not null default 'US Equity' check (investment_scope='US Equity')
);
create table public.research_snapshots (
 etf text not null references public.research_etfs(ticker),
 date date not null, source_url text not null check (source_url like 'https://%'),
 holdings jsonb not null check (jsonb_typeof(holdings)='array' and jsonb_array_length(holdings)>=20),
 source_weight_total numeric not null check (source_weight_total between 98 and 102),
 created_at timestamptz not null default now(), primary key(etf,date)
);
alter table public.research_etfs enable row level security;
alter table public.research_snapshots enable row level security;
create policy research_catalog_read on public.research_etfs for select to anon,authenticated using (true);
create policy research_snapshots_read on public.research_snapshots for select to anon,authenticated using (true);
grant select on public.research_etfs,public.research_snapshots to anon,authenticated;
grant all on public.research_etfs,public.research_snapshots to service_role;
create function public.publish_research_snapshot(p_etf text,p_date date,p_source_url text,p_holdings jsonb,p_source_weight_total numeric)
returns void language plpgsql security invoker set search_path=public as $$
begin
 if p_date > (now() at time zone 'America/New_York')::date or p_date < '2020-01-01' then raise exception 'Invalid issuer date'; end if;
 if exists(select 1 from jsonb_array_elements(p_holdings) h where
   coalesce(h->>'ticker','') !~ '^[A-Z][A-Z0-9.-]{0,14}$'
   or h->>'company' is null or h->>'weight' is null
   or not ((h->>'weight')::numeric between 0 and 100)
   or (h->>'shares' is not null and (h->>'shares')::numeric < 0)) then raise exception 'Invalid holding'; end if;
 if (select count(*) from jsonb_array_elements(p_holdings)) !=
    (select count(distinct h->>'ticker') from jsonb_array_elements(p_holdings) h) then raise exception 'Duplicate identities'; end if;
 if (select sum((h->>'weight')::numeric) from jsonb_array_elements(p_holdings) h) not between 70 and 102 then raise exception 'Incomplete equity coverage'; end if;
 insert into public.research_snapshots(etf,date,source_url,holdings,source_weight_total)
 values(p_etf,p_date,p_source_url,p_holdings,p_source_weight_total)
 on conflict(etf,date) do update set source_url=excluded.source_url,holdings=excluded.holdings,source_weight_total=excluded.source_weight_total;
end $$;
revoke all on function public.publish_research_snapshot(text,date,text,jsonb,numeric) from public,anon,authenticated;
grant execute on function public.publish_research_snapshot(text,date,text,jsonb,numeric) to service_role;
insert into public.research_etfs(ticker,name,management_style) values
('DFAC','Dimensional US Core Equity 2 ETF','active'),('DFAU','Dimensional US Core Equity Market ETF','active'),
('IVV','iShares Core S&P 500 ETF','passive'),('QQQ','Invesco QQQ','passive'),
('SPY','SPDR S&P 500 ETF Trust','passive'),('IWM','iShares Russell 2000 ETF','passive'),
('ITOT','iShares Core S&P Total U.S. Stock Market ETF','passive'),
('IWF','iShares Russell 1000 Growth ETF','passive'),('IWD','iShares Russell 1000 Value ETF','passive'),
('DGRO','iShares Core Dividend Growth ETF','passive'),('SOXX','iShares Semiconductor ETF','passive');

