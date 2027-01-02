"""Isolated primary accounts. Candidate and shadow stops retain pinned semantics."""
from dataclasses import dataclass, field, asdict
from .source import SWITCH
from advisor import engine as e, v3


def breached(value, peak):
    # Compare equity to the boundary directly. 1 - 80/100 rounds below 0.20.
    return value <= peak*(1.0-e.MAX_DRAWDOWN)


@dataclass
class Ledger:
    policy: str = 'fixed'
    cost: float = e.COST
    delayed: bool = False
    a: dict = field(default_factory=e.account)
    events: list = field(default_factory=list)
    lifetime_peak: float = e.START
    peak_day: str = ''
    worst: float = 0.
    worst_day: str = ''
    turnover: float = 0.
    wait: int | None = None
    last: str = ''
    pending: object = e.CASH
    reason: str = 'selection'
    days: dict = field(default_factory=lambda:dict(invested=0,halt=0,selection=0,no_entry=0))
    under: int = 0
    longest: int = 0
    exposure: float = 0.
    total: int = 0
    gap_overrides: int = 0

    def __post_init__(self):
        if self.policy not in ('A','fixed','B','C'):
            raise ValueError(self.policy)
        if not 0 <= self.cost < 1:
            raise ValueError(self.cost)

    def order(self, target, strategy=''):
        self.pending=e.CASH if self.a['halted'] else target
        self.reason='selection' if strategy.startswith('cash:') else 'no_entry'

    def settle(self, h, i, *, trim_only=False):
        a=self.a
        day=h[e.BENCHMARK][i]['date']
        if i<=0 or (self.last and h[e.BENCHMARK][i-1]['date']!=self.last) or day<=self.last:
            raise ValueError('Repeated or skipped settlement')
        self.last=day
        self.total+=1
        marks=[]
        new_event=None

        def mark(account):
            nonlocal new_event
            val=e.equity(account)
            phase='open' if not marks else 'close'
            if val>self.lifetime_peak:
                self.lifetime_peak=val
                self.peak_day=day+' '+phase
            loss=1-val/self.lifetime_peak
            if loss>self.worst:
                self.worst=loss
                self.worst_day=day+' '+phase
            prior=account['halted']
            e.mark(account)
            crossed=account['halted'] if self.policy=='A' else breached(val,account['peak'])
            if self.policy=='C':
                account['halted']=False
            else:
                if not prior and crossed and new_event is None:
                    new_event=dict(trigger=day,phase=phase,peak=account['peak'],equity=val,
                                   flat=None,eligible=None,reentry=None,recovered=None)
                    self.events.append(new_event)
                    if phase=='open' and self.pending not in (e.CASH,{},None):
                        self.gap_overrides+=1
                account['halted']=prior or (new_event is not None and (phase=='close' or not self.delayed))
            marks.append(val)
        if isinstance(self.pending,dict) or 'positions' in a:
            fills=v3.portfolio_step(a,h,i,self.pending,cost_rate=self.cost,marker=mark,trim_only=trim_only)
        else:
            fills=e.step(a,h,i,self.pending,cost_rate=self.cost,marker=mark)
        self.turnover+=sum(f['notional'] for f in fills)
        val=e.equity(a)
        self.exposure+=a['holding']/val if val else 0.
        self.under=self.under+1 if val<self.lifetime_peak else 0
        self.longest=max(self.under,self.longest)
        invested=a['holding']>1e-9
        self.days['invested' if invested else ('halt' if a['halted'] else self.reason)]+=1
        for event in self.events:
            if event['eligible'] and event['reentry'] is None and any(f['side']=='BUY' for f in fills):
                event['reentry']=day
            if event['recovered'] is None and val>=event['peak']:
                event['recovered']=day
        if a['halted'] and not a['holding'] and a['asset']==e.CASH:
            event=self.events[-1]
            if self.wait is None:
                event['flat']=day
                self.wait=0
            else:
                self.wait+=1
            if self.policy=='B' and self.wait==SWITCH:
                event['eligible']=day
                a['halted']=False
                a['peak']=val
                self.wait=None
                self.pending=e.CASH
        return marks[0],fills

    def result(self,first):
        from datetime import date
        days=(date.fromisoformat(self.last)-date.fromisoformat(first)).days
        val=e.equity(self.a)
        return dict(end=val,net=val/e.START-1,cagr=(val/e.START)**(365.2425/days)-1,
                    drawdown=self.worst,max_underwater=self.longest,peak=self.lifetime_peak,
                    peak_day=self.peak_day,worst_day=self.worst_day,trades=self.a['trades'],
                    fees=self.a['costs'],turnover=self.turnover,days=self.days,halts=self.events,
                    average_exposure=self.exposure/self.total,gap_overrides=self.gap_overrides)
