"""Only private, frozen files from the January 1 replay. No network access."""
import bisect, datetime as dt, hashlib, json, math, os, zipfile, gzip, tempfile
from pathlib import Path
from advisor.data import ET, SYMBOLS

ROOT = Path(__file__).resolve().parent
FIRST = 498
SEED = 20270101
WIDTH = 20000
SWITCH = 126
ID = 'b4c8583fd8d6131632a6c5b048df19b6f4fc5cc2'


def session_list():
    """US equity trading dates for 2005-2026 including special closures."""
    from dateutil.easter import easter
    closed = {dt.date.fromisoformat(d) for d in
              ('2007-01-02','2012-10-29','2012-10-30','2018-12-05','2025-01-09')}
    sessions = []
    for yr in range(2005, 2027):
        day = dt.date(yr,1,1)
        closed.add(easter(yr)-dt.timedelta(days=2))
        for m,d in [(1,1),(7,4),(12,25)] + ([(6,19)] if yr >= 2022 else []):
            holiday = dt.date(yr,m,d)
            offset = -1 if holiday.weekday()==5 and m!=1 else int(holiday.weekday()==6)
            closed.add(holiday+dt.timedelta(days=offset))
        for m,lo,wd in [(1,15,0),(2,15,0),(5,25,0),(9,1,0),(11,22,3)]:
            closed.update(dt.date(yr,m,d) for d in range(lo,lo+7) if dt.date(yr,m,d).weekday()==wd)
        while day.year==yr:
            if day.weekday()<5 and day not in closed:
                sessions.append(day.isoformat())
            day += dt.timedelta(days=1)
    return sessions


def atomic(file, data):
    file = Path(file)
    file.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, file)


def save(file, obj):
    data = json.dumps(obj, separators=(',',':'), allow_nan=False).encode()
    atomic(file, gzip.compress(data, compresslevel=2, mtime=0) if str(file).endswith('.gz') else data)


def read(file):
    with (gzip.open if str(file).endswith('.gz') else open)(file,'rt') as f:
        return json.load(f)


class Source:
    def __init__(self, path, expected=None):
        self.h = {}
        if expected is not None and set(expected) != set(SYMBOLS):
            raise ValueError('Expected one digest for every symbol')
        self.d = session_list()
        self.start = []
        self.week = []
        self.special = []
        with zipfile.ZipFile(path) as z:
            for sym in SYMBOLS:
                name = 'raw/yahoo_'+sym+'.json'
                if z.namelist().count(name)!=1 or z.getinfo(name).file_size > 2000000:
                    raise ValueError('Unexpected snapshot member '+name)
                b = z.read(name)
                if expected is not None and hashlib.sha256(b).hexdigest()!=expected[sym]:
                    raise ValueError('Unrecognized price file '+sym)
                r = json.loads(b)['chart']['result'][0]
                if r['meta']['symbol'] != sym:
                    raise ValueError('Symbol mismatch '+sym)
                q = r['indicators']['quote'][0]
                adj = r['indicators']['adjclose'][0]['adjclose']
                rows = []
                for i,t in enumerate(r['timestamp']):
                    day = dt.datetime.fromtimestamp(t,ET).date().isoformat()
                    if day<'2005-01-01':
                        continue
                    f = adj[i]/q['close'][i]
                    row = dict(date=day,c=adj[i],v=float(q['volume'][i]),
                               o=q['open'][i]*f,h=q['high'][i]*f,l=q['low'][i]*f)
                    if not all(math.isfinite(row[k]) and row[k]>0 for k in 'ohlcv'):
                        raise ValueError((day,sym))
                    if row['l']>min(row['c'],row['o'])+1e-7 or row['h']<max(row['c'],row['o'])-1e-7:
                        self.special.append((sym,day))
                    rows.append(row)
                if [r['date'] for r in rows] != self.d:
                    raise ValueError('Exchange session mismatch '+sym)
                self.h[sym] = rows
        for day in self.d:
            d = dt.date.fromisoformat(day)
            self.week.append(d.isocalendar()[:2])
            self.start.append(bisect.bisect_left(self.d,(d-dt.timedelta(days=1100)).isoformat()))
        self.select = [i for i in range(FIRST,len(self.d)) if i==FIRST or
                       self.week[i]!=self.week[i-1] or self.d[i][:4]!=self.d[i-1][:4]]

    def window(self,i):
        return {s:bars[self.start[i]:i+1] for s,bars in self.h.items()}

    def jobs(self):
        yield 'continuous',FIRST,len(self.d)-1
        for duration in (1,3):
            for y in range(2007,2028-duration):
                first = bisect.bisect_left(self.d,str(y))
                stop = bisect.bisect_left(self.d,str(y+duration))
                yield f'{duration}y-{y}',first,stop-1
