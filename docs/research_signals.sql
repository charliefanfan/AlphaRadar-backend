
create function public.research_stock_signals(p_tickers text[])
returns table(etf text,ticker text,date text,previous_date text,direction text,change_pct double precision)
language sql stable security invoker set search_path=public set statement_timeout='15s' as $$
with allowed as (
 select unnest(array['ARKK','ARKQ','ARKG','AVLV','AVUV','BAI','BALI','BCHP','BMED','BGRO','CANC','CGCV','CGDV','CGGR','CGUS','DISK','DYNF','HLTH','HRTS','IDYN','INRO','JAVA','JEPI','JEPQ','JGRO','JMID','JPEF','JPSV','JUSA','JXX','LAZR','MFSG','MFSV','NASA','OAKM','PCLG','TCAF','TEK','TGRT','THRO','TOLL','TVAL','VOLT','WELD']) as fund
), full_days as (
 select h.etf,h.date from holdings h join allowed a on a.fund=h.etf
 where h.date between current_date-45 and current_date
 group by h.etf,h.date
 having sum(h.weight) between 98 and 102 and count(*)>=20
), ranked as (
 select f.*,row_number() over(partition by f.etf order by f.date desc) as rn from full_days f
), dates as (
 select r.etf,r.date,lag(r.date) over(partition by r.etf order by r.date) as previous_date
 from ranked r where rn<=7
), ratios as (
 select d.etf,d.date,d.previous_date,
 percentile_cont(0.5) within group(order by h.shares/nullif(p.shares,0)) as median_ratio,
 count(*) as comparable_count
 from dates d join holdings h on h.etf=d.etf and h.date=d.date
 join holdings p on p.etf=d.etf and p.date=d.previous_date and p.ticker=h.ticker
 where h.shares>0 and p.shares>0
 group by d.etf,d.date,d.previous_date
), scale_flags as (
 select r.etf,r.date,
 (abs(r.median_ratio-1)>0.01 and r.comparable_count>=10 and
 avg(case when abs(h.shares/nullif(p.shares,0)-r.median_ratio)<=0.005 then 1.0 else 0 end)>=0.8) as scaled
 from ratios r join holdings h on h.etf=r.etf and h.date=r.date
 join holdings p on p.etf=r.etf and p.date=r.previous_date and p.ticker=h.ticker
 where h.shares>0 and p.shares>0
 group by r.etf,r.date,r.median_ratio,r.comparable_count
), picked as (
 select d.etf,t as ticker,d.date,d.previous_date,h.shares as current_shares,p.shares as previous_shares,
 h.ticker is not null as present_now,p.ticker is not null as present_before,
 coalesce(s.scaled,true) as scaled
 from dates d cross join unnest(p_tickers[1:100]) t
 left join holdings h on h.etf=d.etf and h.date=d.date and h.ticker=t
 left join holdings p on p.etf=d.etf and p.date=d.previous_date and p.ticker=t
 left join scale_flags s on s.etf=d.etf and s.date=d.date
 where d.previous_date is not null and d.date-d.previous_date<=5 and (h.ticker is not null or p.ticker is not null)
)
select etf,ticker,date::text,previous_date::text,
case when scaled then 'unavailable'
 when not present_before and current_shares>0 then 'new'
 when not present_now and previous_shares>0 then 'exit'
 when current_shares is null or previous_shares is null or previous_shares<=0 then 'unavailable'
 when (current_shares/previous_shares-1)*100>0.1 then 'increased'
 when (current_shares/previous_shares-1)*100< -0.1 then 'decreased'
 else 'unchanged' end,
case when not scaled and previous_shares>0 and current_shares>=0 then ((current_shares/previous_shares-1)*100)::double precision else null end
from picked order by date desc,etf,ticker;
$$;
revoke all on function public.research_stock_signals(text[]) from public;
grant execute on function public.research_stock_signals(text[]) to anon,authenticated,service_role;

