"""US ETF research ingestion. Only research_* tables; never legacy holdings/signals.
Issuer dates, complete-file weight audit, atomic publication, dry-run by default.
"""
import argparse, csv, io, json, math, os, re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from bs4 import BeautifulSoup

ISHARES = {'IVV':'239726','IWM':'239710','ITOT':'239724','IWF':'239706','IWD':'239707','DGRO':'264623','SOXX':'239705'}
FUNDS = list(ISHARES) + ['DFAC','DFAU','SPY','QQQ']
ALLOWED = ('ishares.com','dimensional.com','ssga.com','invesco.com')

def get(url, **kwargs):
    if urlparse(url).scheme != 'https' or not any((urlparse(url).hostname or '').endswith('.'+h) or urlparse(url).hostname == h for h in ALLOWED):
        raise ValueError('Unapproved issuer URL')
    r = requests.get(url, timeout=35, headers={'User-Agent':'Mozilla/5.0 (AlphaRadar holdings research)'}, **kwargs)
    r.raise_for_status()
    if not any((urlparse(r.url).hostname or '').endswith('.'+h) or urlparse(r.url).hostname == h for h in ALLOWED):
        raise ValueError('Unapproved redirect')
    return r

def number(value):
    try:
        n = float(str(value).replace(',','').replace('%','').strip())
        return n if math.isfinite(n) else None
    except (ValueError, TypeError): return None

def ymd(value):
    value = str(value).strip().replace('As of ','').replace('as of ','')
    for fmt in ('%Y-%m-%d','%m/%d/%Y','%b %d, %Y','%d-%b-%Y','%d %b %Y','%Y%m%d'):
        try: return datetime.strptime(value,fmt).date().isoformat()
        except ValueError: pass
    raise ValueError('No verified issuer date: '+value[:60])

def audit(etf, day, url, holdings, total):
    day = ymd(day)
    if date.fromisoformat(day) > date.today(): raise ValueError('Future issuer date')
    if not 98 <= total <= 102: raise ValueError(f'Incomplete source weight: {total:.3f}%')
    merged = {}
    for h in holdings:
        if not re.fullmatch(r'[A-Z][A-Z0-9.-]{0,14}', h['ticker']): raise ValueError('Unresolved equity ticker')
        if h['weight'] < 0 or not math.isfinite(h['weight']): raise ValueError('Invalid equity weight')
        if h['weight'] == 0: continue
        t = h['ticker']
        if t in merged:
            old = merged[t]; old['weight'] += h['weight']
            old['shares'] = old['shares']+h['shares'] if old.get('shares') is not None and h.get('shares') is not None else None
        else: merged[t] = dict(h)
    holdings = sorted(merged.values(),key=lambda h:-h['weight'])
    if len(holdings)<20 or not 70 <= sum(h['weight'] for h in holdings) <= 102: raise ValueError('Incomplete equity coverage')
    return dict(p_etf=etf,p_date=day,p_source_url=url,p_holdings=holdings,p_source_weight_total=total)

def parse_ishares(etf, body, url):
    lines = body.lstrip('\ufeff').splitlines()
    start = next(i for i,line in enumerate(lines) if line.startswith('Ticker,'))
    day = next(next(csv.reader([line]))[1] for line in lines[:start] if 'Fund Holdings as of' in line)
    rows = list(csv.DictReader(lines[start:])); total=0; holdings=[]
    for r in rows:
        weight = number(r.get('Market Weight',r.get('Weight (%)')))
        if weight is None: continue
        total += weight
        if (r.get('Asset Class') or '').lower() != 'equity': continue
        ticker=r['Ticker'].strip().replace(' ','-')
        if not re.fullmatch(r'[A-Z][A-Z0-9.-]{0,14}',ticker):
            if weight > 0.05: raise ValueError('Material unresolved equity identity')
            continue
        holdings.append(dict(ticker=r['Ticker'].strip().replace(' ','-'),company=r['Name'],weight=weight,
                             shares=number(r.get('Quantity',r.get('Shares'))),sector=r.get('Sector')))
    return audit(etf,ymd(day),url,holdings,total)

def find_csv(x):
    if isinstance(x,dict):
        if x.get('fullHoldingsCsvUrl'): return x['fullHoldingsCsvUrl']
        for v in x.values():
            found=find_csv(v)
            if found:return found
    if isinstance(x,list):
        for v in x:
            found=find_csv(v)
            if found:return found

def parse_dimensional(etf, body, url):
    rows=list(csv.DictReader(body.lstrip('\ufeff').splitlines()))
    days={r['date'] for r in rows}; tickers={r['etf_ticker'] for r in rows}
    if len(days)!=1 or tickers!={etf}:raise ValueError('Mixed date or fund identity')
    total=0; holdings=[]
    for r in rows:
        w=number(r['weight'])
        if w is None: raise ValueError('Invalid issuer weight')
        total+=100*w
        raw=r['ticker'].strip()
        # Bloomberg US listing suffix separates securities from cash/derivatives.
        if r.get('maturity_date') or (number(r.get('coupon_rate')) or 0)!=0:continue
        if raw in ('USD','CASH','') or any(x in r['description'].upper() for x in ('MONEY MARKET','TREASURY','CASH COLLATERAL')):continue
        raw = raw[:-3] if raw.endswith(' US') else raw
        if not re.fullmatch(r'[A-Z][A-Z0-9./-]{0,14}',raw):continue
        holdings.append(dict(ticker=raw.replace('/','.'),company=r['description'],weight=100*w,shares=number(r['shares']),sector=None))
    return audit(etf,days.pop(),url,holdings,total)

def fetch(etf):
    if etf in ISHARES:
        page=get(f'https://www.ishares.com/us/products/{ISHARES[etf]}/holdings')
        soup=BeautifulSoup(page.text,'html.parser')
        link=soup.select_one('a[data-id="holdings-csv-link"]')
        if not link: raise ValueError('Issuer full CSV link unavailable')
        url=urljoin(page.url,link['href']); r=get(url)
        return parse_ishares(etf,r.text,url)
    if etf in ('DFAC','DFAU'):
        page=get(f'https://www.dimensional.com/us-en/funds/{etf.lower()}/')
        portfolio=re.search(r'var portfolioNumber\s*=\s*(\d+)',page.text)
        if not portfolio: raise ValueError('Issuer portfolio ID unavailable')
        endpoint='https://etf.dimensional.com/public/v2/fundcenter/funddetail'
        r=requests.post(endpoint,params={'allowMorningstarFixedIncome':'true'},json={'portfolioNumber':portfolio[1]},headers={'x-selected-country':'US'},timeout=35)
        r.raise_for_status(); url=find_csv(r.json())
        if not url: raise ValueError('Issuer full holdings not available')
        return parse_dimensional(etf,get(url).text,url)
    if etf=='SPY':
        import pandas as pd
        page=get('https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-500-etf-trust-spy')
        links=BeautifulSoup(page.text,'html.parser').find_all('a',href=True)
        urls=[urljoin(page.url,a['href']) for a in links if 'holdings' in a['href'].lower() and '.xlsx' in a['href'].lower()]
        if not urls: raise ValueError('Issuer holdings XLSX not available')
        url=urls[0]; df=pd.read_excel(io.BytesIO(get(url).content),header=None)
        matrix=df.fillna('').values.tolist()
        start=next(i for i,row in enumerate(matrix) if 'Ticker' in row and 'Weight' in row)
        day=next(str(cell) for row in matrix[:start] for cell in row if re.search(r'\d{1,2}[-/ ]\w+[-/ ]\d{4}',str(cell)))
        header=matrix[start]; rows=[dict(zip(header,row)) for row in matrix[start+1:]]
        holdings=[];total=0
        for row in rows:
            w=number(row.get('Weight'))
            if w is None:continue
            total+=w; t=str(row.get('Ticker','')).strip()
            if not t or t in ('USD','CASH','-') or any(x in str(row.get('Name','')).upper() for x in ('FUTURE','CONTRA ')):continue
            holdings.append(dict(ticker=t.replace(' ','-'),company=str(row.get('Name',t)),weight=w,shares=number(row.get('Shares Held')),sector=None if row.get('Sector') in ('-',None,'') else row.get('Sector')))
        return audit(etf,ymd(day),url,holdings,total)
    if etf=='QQQ':
        page=get('https://www.invesco.com/qqq-etf/en/about.html')
        element=BeautifulSoup(page.text,'html.parser').select_one('[data-holding-api]')
        if not element: raise ValueError('Full holdings endpoint unavailable')
        url=element['data-holding-api']; data=get(url).json()
        rows=data['holdings']
        if len(rows)!=data['totalNumberOfHoldings']:raise ValueError('Truncated QQQ holdings')
        total=sum(number(r['percentageOfTotalNetAssets']) or 0 for r in rows)
        holdings=[]
        for r in rows:
            if r.get('securityTypeCode') not in ('COM','REIT'):continue
            holdings.append(dict(ticker=r['ticker'].replace(' ','-'),company=r['issuerName'],weight=number(r['percentageOfTotalNetAssets']),shares=number(r.get('units')),sector=None))
        return audit(etf,data['effectiveBusinessDate'],url,holdings,total)
    raise ValueError('Fund not in approved US catalog')

def main():
    p=argparse.ArgumentParser();p.add_argument('--write',action='store_true');p.add_argument('--funds',default=','.join(FUNDS));p.add_argument('--output',default='research-output');a=p.parse_args()
    out=Path(a.output);out.mkdir(exist_ok=True); report=[]
    requested=a.funds.split(',')
    if not set(requested)<=set(FUNDS):raise ValueError('Unknown US fund')
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs={pool.submit(fetch,t):t for t in requested}
        for future in as_completed(jobs):
            t=jobs[future]
            try:
                payload=future.result();(out/(t+'.json')).write_text(json.dumps(payload,allow_nan=False))
                if a.write:
                    url=os.environ['SUPABASE_URL'].rstrip('/')+'/rest/v1/rpc/publish_research_snapshot'
                    key=os.environ['SUPABASE_KEY']
                    r=requests.post(url,headers={'apikey':key,'Authorization':'Bearer '+key},json=payload,timeout=60);r.raise_for_status()
                report.append(dict(etf=t,status='published' if a.write else 'validated',date=payload['p_date'],count=len(payload['p_holdings'])))
            except Exception as e:report.append(dict(etf=t,status='unavailable',reason=str(e)[:180]))
    (out/'report.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
    if not any(r['status'] in ('published','validated') for r in report):raise SystemExit(1)
if __name__=='__main__':main()
