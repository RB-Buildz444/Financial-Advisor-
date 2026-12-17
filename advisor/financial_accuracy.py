"""Independent dollar-value shadow ledger and financial release gates."""
import math
from statistics import mean

VERSION='10.1'
INVALID_REVISIONS=('cb429f52d5dce8bda0d5ae843b47cb1ae90e34a1',)
class FinancialError(ValueError): pass

def close(a,b,label):
    if not math.isfinite(a) or not math.isfinite(b) or not math.isclose(a,b,rel_tol=2e-10,abs_tol=1e-7):
        raise FinancialError(f'{label}: {a:.12g} != {b:.12g}')

class Shadow:
    """Dollar holdings, not shares. Independently applies marks, fills and cash flows."""
    def __init__(self,capital):
        self.cash=float(capital); self.positions={}; self.prices={}; self.fees=0.
        self.market_pnl=0.; self.settlement_pnl=0.; self.interest=0.; self.capital=capital
        self.checks=0; self.max_residual=0.; self.fills=0; self.price_flags=[]
    def equity(self): return self.cash+math.fsum(self.positions.values())
    def accrue(self,rate,days):
        earned=self.cash*((1+rate)**(days/365)-1)
        self.cash+=earned; self.interest+=earned
    def mark(self,s,p,day):
        if s not in self.positions:return
        old=self.positions[s]; ratio=p/self.prices[s]
        if ratio<.5 or ratio>1.5:
            self.price_flags.append({'ticker':s,'date':day,'ratio':ratio})
        self.positions[s]=old*ratio; self.prices[s]=p
        self.market_pnl+=self.positions[s]-old
    def settle(self,s,ratio):
        old=self.positions.pop(s); self.prices.pop(s)
        self.cash+=old*ratio; self.settlement_pnl+=old*(ratio-1)
    def fill(self,s,signed,price,fee):
        if not all(math.isfinite(x) for x in (signed,price,fee)) or price<=0 or fee<0:
            raise FinancialError('Invalid transaction')
        before=self.equity()
        old=self.positions.get(s,0.)
        if s in self.prices: close(self.prices[s],price,'execution mark')
        new=old+signed
        if new< -1e-7: raise FinancialError('Unfunded sale')
        self.cash-=signed+fee
        if self.cash< -1e-7: raise FinancialError('Unfunded purchase')
        if new<1e-8:
            self.positions.pop(s,None); self.prices.pop(s,None)
        else:
            self.positions[s]=new; self.prices[s]=price
        self.fees+=fee; self.fills+=1
        close(self.equity(),before-fee,'trade conservation')
    def verify(self,cash,units,marks,fees):
        close(cash,self.cash,'cash reconciliation')
        close(fees,self.fees,'fee reconciliation')
        if set(units)!=set(self.positions): raise FinancialError('Position identity mismatch')
        for s,q in units.items():
            if q<0: raise FinancialError('Negative units')
            close(q*marks[s],self.positions[s],'position reconciliation '+s)
        actual=cash+math.fsum(q*marks[s] for s,q in units.items())
        expected=self.capital+self.market_pnl+self.settlement_pnl+self.interest-self.fees
        close(actual,expected,'lifetime P&L reconciliation')
        self.max_residual=max(self.max_residual,abs(actual-expected))
        self.checks+=1
    def report(self):
        return {'version':VERSION,'reconciliations':self.checks,'max_residual':self.max_residual,
            'market_pnl':self.market_pnl,'settlement_pnl':self.settlement_pnl,
            'interest':self.interest,'fees':self.fees,'fills':self.fills,
            'large_held_price_moves':self.price_flags,'ledger_status':'reconciled'}

def benchmark_reference(m,start,stop,capital):
    """Independent fixed 80% initial SPY allocation, no rebalancing/fees/stops."""
    return capital*(.2+.8*float(m.columns['SPY'][1][stop-1])/float(m.columns['SPY'][0][start]))

def daily_bound(m,start,stop,capital):
    """Loose mathematical upper bound for unleveraged SPY/cash trading, before fees.
    Separate overnight and intraday intervals, perfect hindsight deliberately allowed."""
    value=float(capital)
    for i in range(start,stop):
        o,c=m.columns['SPY'][:2]
        gap=float(o[i]/c[i-1]); intra=float(c[i]/o[i])
        days=(__import__('datetime').date.fromisoformat(m.days[i])-__import__('datetime').date.fromisoformat(m.days[i-1])).days
        cash=(1+max(0.,m.interest(i)))**(days/365)
        value*=max(1.,gap)*max(1.,intra)*cash
    return value

def price_row(raw_open,raw_close,adj_close,dividend=0.,split=0.):
    """Adjusted total-return units: do not pay dividends or apply splits a second time."""
    if not all(math.isfinite(x) and x>0 for x in (raw_open,raw_close,adj_close)):
        raise FinancialError('Nonpositive or nonfinite price')
    if not math.isfinite(dividend) or not math.isfinite(split) or dividend<0 or split<0:
        raise FinancialError('Invalid corporate action')
    adj_open=raw_open*adj_close/raw_close
    close(adj_close/adj_open,raw_close/raw_open,'adjustment intraday invariant')
    return adj_open,adj_close

def row_gate(row):
    audit=row.get('accounting',{})
    if audit.get('version')!=VERSION or audit.get('ledger_status')!='reconciled' or audit.get('reconciliations',0)<1:
        return 'quarantined_accounting'
    if row.get('unresolved_positions'): return 'quarantined_unresolved_exit'
    if audit.get('large_held_price_moves'): return 'quarantined_price_move_review'
    if not math.isfinite(row.get('balance',float('nan'))) or row['balance']<0:
        return 'quarantined_invalid_balance'
    return 'reconciled_diagnostic'

def release_gate(data_report,rows):
    return {'accounting_reconciled':all(r.get('accounting',{}).get('ledger_status')=='reconciled' for r in rows),
       'provider_verified':bool(data_report and data_report.get('independent_upstream_proven') and data_report.get('corporate_actions_independently_verified')),
       'quarantined_rows':sum(row_gate(r)!='reconciled_diagnostic' for r in rows),
       'status':'diagnostic_only_unverified_market_data','promotion_authorized':False}
