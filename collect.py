"""Free market feed. Source timestamps are never replaced by collection time."""
import argparse
import concurrent.futures
import csv
from datetime import datetime, timezone, timedelta
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.request

CST = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
INDEXES = {'sh000001': '上证指数', 'sz399001': '深证成指', 'sz399006': '创业板指',
           'sh000300': '沪深300', 'sh000905': '中证500'}
ETFS = {'sh510300': '沪深300ETF', 'sh510500': '中证500ETF', 'sz159915': '创业板ETF',
        'sh512480': '半导体ETF', 'sh512660': '军工ETF', 'sh512010': '医药ETF',
        'sh515790': '光伏ETF', 'sh515180': '红利ETF', 'sh518880': '黄金ETF'}

def now():
    return datetime.now(timezone.utc)

def iso(value):
    return value.astimezone(CST).isoformat(timespec='seconds')

def positive(value):
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError('non-positive or non-finite price')
    return value

def fetch(url, encoding='utf-8'):
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={
                'User-Agent': 'Mozilla/5.0', 'Referer': 'https://finance.sina.com.cn/'})
            with urllib.request.urlopen(request, timeout=18) as response:
                raw = response.read()
            return raw.decode(encoding).lstrip('\ufeff'), hashlib.sha256(raw).hexdigest()
        except Exception:
            if attempt == 2:
                raise
            time.sleep(attempt + 1)

def quote(symbol, name, price, stamp, source, source_url, kind, digest=None, **extra):
    collected = now()
    if stamp.tzinfo is None:
        raise ValueError('quote timestamp must carry timezone')
    age = (collected - stamp).total_seconds()
    if age < -300:
        raise ValueError('source quote timestamp is in the future')
    return dict(symbol=symbol, name=name, price=positive(price), quote_at=iso(stamp),
                fetched_at=iso(collected), source=source, source_url=source_url,
                instrument_type=kind, age_seconds=round(age),
                freshness='within_30_minutes' if age <= 1800 else 'older_than_30_minutes',
                raw_sha256=digest, **extra)

def parse_tencent(text, url, digest):
    records = []
    for symbol, body in re.findall(r'v_(\w+)="([^"]*)"', text):
        if symbol not in INDEXES and symbol not in ETFS:
            continue
        fields = body.split('~')
        stamp = datetime.strptime(fields[30], '%Y%m%d%H%M%S').replace(tzinfo=CST)
        prev = positive(fields[4])
        records.append(quote(symbol, fields[1], fields[3], stamp, '腾讯财经', url,
                             'index' if symbol in INDEXES else 'exchange_traded_fund', digest,
                             previous_close=prev, change_pct=round((float(fields[3])/prev-1)*100, 4),
                             currency='CNY', unit='index_points' if symbol in INDEXES else 'CNY/share',
                             timezone_basis='source local market time: Asia/Shanghai',
                             timestamp_kind='provider_update_time',
                             timestamp_note='源站更新时间可能晚于收市，不代表最后成交时间；需另查交易日与交易时段'))
    expected = set(INDEXES) | set(ETFS)
    if {q['symbol'] for q in records} != expected:
        raise ValueError('missing A-share index or ETF quotes')
    return records

def china():
    url = 'https://qt.gtimg.cn/q=' + ','.join([*INDEXES, *ETFS])
    text, digest = fetch(url, 'gb18030')
    return parse_tencent(text, url, digest)

def gold():
    url = 'https://hq.sinajs.cn/list=hf_XAU'
    text, digest = fetch(url, 'gb18030')
    match = re.search(r'hq_str_hf_XAU="([^"]+)"', text)
    if not match:
        raise ValueError('empty XAU quote')
    fields = match[1].split(',')
    stamp = datetime.strptime(fields[12]+' '+fields[6], '%Y-%m-%d %H:%M:%S').replace(tzinfo=CST)
    prev = positive(fields[7])
    return [quote('XAU/USD', fields[13], fields[0], stamp, '新浪财经：伦敦金现货参考/CFD报价', url,
                  'spot_gold_reference', digest, currency='USD', unit='USD/troy_ounce',
                  previous_close=prev, change_pct=round((float(fields[0])/prev-1)*100,4),
                  delay_minutes=None, delay_note='免费场外参考报价，非集中交易所成交价；延迟时长未披露',
                  timezone_basis='Sina displayed Beijing time; not an exchange timestamp',
                  source_page='https://finance.sina.com.cn/futures/quotes/XAU.shtml')]

def parse_yahoo(payload, symbol, url, digest):
    results = payload.get('chart', {}).get('result')
    if not results:
        raise ValueError('empty Yahoo chart')
    meta = results[0]['meta']
    if meta.get('instrumentType') != 'FUTURE' or meta.get('symbol') != symbol+'=F':
        raise ValueError('provider did not identify the requested futures instrument')
    stamp = datetime.fromtimestamp(int(meta['regularMarketTime']), timezone.utc)
    # chartPreviousClose belongs to the start of the requested chart window,
    # not necessarily yesterday; using it for a daily return fabricates gains.
    prev = meta.get('previousClose') or meta.get('regularMarketPreviousClose')
    price = positive(meta['regularMarketPrice'])
    return [quote(symbol, meta.get('shortName', symbol+' futures'), price, stamp,
                  'Yahoo Finance', url, 'futures', digest,
                  currency=meta.get('currency'), unit='index_points',
                  provider_symbol=meta['symbol'], exchange=meta.get('exchangeName'),
                  contract_note='供应商近月连续代码；合约月份以供应商名称为准，换月可能产生价差',
                  previous_close=prev,
                  change_basis='provider previous session close' if prev else 'unavailable; chart-window baseline is not daily previous close',
                  change_pct=round((price/positive(prev)-1)*100,4) if prev else None,
                  delay_minutes=meta.get('exchangeDataDelayedBy'),
                  delay_note='免费延迟行情；未披露延迟分钟数时留空，age_seconds 只表示报价年龄',
                  timezone_basis='Unix epoch UTC', source_page=f'https://finance.yahoo.com/quote/{symbol}=F/')]

def futures(symbol):
    errors = []
    for host in ('query1', 'query2'):
        url = f'https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}%3DF?interval=1d&range=5d'
        try:
            text, digest = fetch(url)
            return parse_yahoo(json.loads(text), symbol, url, digest)
        except Exception as error:
            errors.append(str(error))
        try:
            from curl_cffi import requests
            response = requests.get(url, impersonate='chrome', timeout=20)
            response.raise_for_status()
            return parse_yahoo(response.json(), symbol, url, hashlib.sha256(response.content).hexdigest())
        except Exception as error:
            errors.append(str(error))
    raise RuntimeError('; '.join(errors))

def fund_worker():
    import akshare as ak
    frame = ak.fund_open_fund_info_em(symbol='016702', indicator='单位净值走势')
    records = [{'date': str(row['净值日期']), 'nav': positive(row['单位净值'])}
               for _, row in frame.iterrows()]
    print(json.dumps(records, ensure_ascii=False))

def parse_nav_js(text):
    name = re.search(r'var\s+fS_name\s*=\s*"([^"]+)"', text)
    code = re.search(r'var\s+fS_code\s*=\s*"([^"]+)"', text)
    match = re.search(r'var\s+Data_netWorthTrend\s*=\s*(\[.*?\])\s*;', text, re.S)
    if not code or code[1] != '016702' or not match:
        raise ValueError('fund code or NAV series missing')
    rows = [{'date': datetime.fromtimestamp(float(row['x'])/1000, timezone.utc).astimezone(CST).date().isoformat(),
             'nav': positive(row['y'])} for row in json.loads(match[1])]
    return name[1] if name else '016702', rows

def fund():
    url = 'https://fund.eastmoney.com/pingzhongdata/016702.js'
    text, digest = fetch(url)
    name, direct_rows = parse_nav_js(text)
    warning = None
    try:
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--fund-worker'],
                                capture_output=True, text=True, encoding='utf-8', timeout=75,
                                env={**os.environ, 'PYTHONIOENCODING':'utf-8'}, check=True)
        rows = json.loads(result.stdout.strip().splitlines()[-1])
        if not rows:
            raise ValueError('AKShare returned no NAV rows')
        source = 'AKShare fund_open_fund_info_em / 东方财富-天天基金'
    except Exception as error:
        rows = direct_rows
        source = '东方财富-天天基金（AKShare同源直接读取）'
        warning = f'AKShare failed; parsed provider JSON array without executing JavaScript: {type(error).__name__}'
    rows = sorted(rows, key=lambda row: row['date'])
    if not rows or len({r['date'] for r in rows}) != len(rows):
        raise ValueError('empty or duplicate NAV dates')
    for row in rows:
        datetime.strptime(row['date'], '%Y-%m-%d')
        positive(row['nav'])
    latest = rows[-1]
    if latest['date'] > now().astimezone(CST).date().isoformat():
        raise ValueError('future NAV date')
    direct_latest = max(direct_rows, key=lambda row: row['date'])
    if latest != direct_latest:
        raise ValueError('AKShare NAV differs from direct provider data')
    return dict(symbol='016702', name=name, instrument_type='QDII_fund',
                currency='CNY', unit='CNY/share', source=source, source_url=url,
                source_page='https://fund.eastmoney.com/016702.html',
                fetched_at=iso(now()), nav_date=latest['date'], nav=latest['nav'],
                quote_at=None, publication_at=None,
                nav_age_calendar_days=(now().astimezone(CST).date()-datetime.strptime(latest['date'],'%Y-%m-%d').date()).days,
                note='nav_date 是净值所属日；源站未提供准确公布时刻。不是盘中估值，不能当作今日收益。',
                history=rows, raw_sha256=digest, warning=warning)

def render(report):
    lines = ['# 基金市场数据快照', '', f"采集完成：{report['generated_at']}（北京时间）", '',
             f"采集状态：**{report['status']}**。运行标识：`{report['run_id']}`", '',
             '时间来自数据源；腾讯时间是源站更新时间，可能晚于收市，并非最后成交时间。采集时间不代表报价时间。报价年龄不等于交易所授权延迟。',
             '涨跌幅缺失表示未取得可核实的上一交易时段收盘基准，不使用多日图表起点代替昨收。', '',
             '| 品种 | 价格 | 单位 | 涨跌幅% | 源报价时间 | 来源 | 时效 |',
             '|---|---:|---|---:|---|---|---|']
    for q in report['quotes']:
        lines.append(f"| {q['name']} ({q['symbol']}) | {q['price']} | {q['unit']} | {q.get('change_pct')} | {q['quote_at']} | {q['source']} | {q['freshness']} |")
    if report['fund']:
        f = report['fund']
        lines += ['', f"016702：{f['name']}，单位净值 **{f['nav']}**，所属日 **{f['nav_date']}**。",
                  f"来源：{f['source']}。历史记录 {len(f['history'])} 条。", '', f['note']]
    lines += ['', 'A 股方向观察采用宽基指数与 ETF 代理，不涵盖全部 A 股或全部行业；ETF 价格不等于场外基金净值。',
              'XAU/USD 是新浪伦敦金现货参考/CFD报价，不是 COMEX 黄金期货，也不是可保证成交的价格。',
              'NQ/ES 只接受来源明确标识为 FUTURE 的数据；不会以新浪 CFD 冒充交易所期货。',
              '报告读取时还须重新检查日期和时效；非交易日或休市时旧报价不自动成为今日行情。']
    for error in report['errors']:
        lines += ['', f"采集失败 {error['component']}：{error['error']}"]
    return '\n'.join(lines)+'\n'

def main():
    DATA.mkdir(exist_ok=True)
    quotes, fund_data, errors = [], None, []
    tasks = {'a_share': china, 'gold': gold, 'NQ': lambda: futures('NQ'), 'ES': lambda: futures('ES'), 'fund': fund}
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        pending = {pool.submit(fn): key for key, fn in tasks.items()}
        for future in concurrent.futures.as_completed(pending):
            component = pending[future]
            try:
                value = future.result()
                if component == 'fund':
                    fund_data = value
                else:
                    quotes.extend(value)
            except Exception as error:
                errors.append({'component': component, 'error': f'{type(error).__name__}: {error}'[:1500]})
    report = dict(schema_version=1, generated_at=iso(now()),
                  run_id=os.environ.get('GITHUB_RUN_ID','local'), commit=os.environ.get('GITHUB_SHA'),
                  status='complete' if not errors else 'partial',
                  quotes=sorted(quotes, key=lambda q:q['symbol']), fund=fund_data, errors=errors)
    (DATA/'latest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    (DATA/'latest.md').write_text(render(report),encoding='utf-8')
    if fund_data:
        with (DATA/'016702_nav.csv').open('w',encoding='utf-8',newline='') as handle:
            writer=csv.DictWriter(handle,fieldnames=['date','nav'])
            writer.writeheader()
            writer.writerows(fund_data['history'])
    elif (DATA/'016702_nav.csv').exists():
        (DATA/'016702_nav.csv').unlink()
    snapshots=DATA/'snapshots'
    snapshots.mkdir(exist_ok=True)
    (snapshots/(now().strftime('%Y%m%dT%H%M%SZ')+'-'+str(report['run_id'])+'.json')).write_text(
        json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(render(report))
    return 1 if errors else 0

if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    if '--fund-worker' in sys.argv:
        fund_worker()
    else:
        raise SystemExit(main())
