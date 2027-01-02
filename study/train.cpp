// Batched copy of the pinned engine training loop. No changed risk limits.
// Inputs are row-major doubles. Columns are in ascending ticker order.
// Build without fast-math or FMA to match Python's intermediate rounding.
#include <algorithm>
#include <cstdint>
#include <vector>
#include <cmath>

extern "C" int train(int ns, int nd, int start, int stop, int count, int spy,
                     const double* opens, const double* closes,
                     const double* params, double* out, uint8_t* targets) {
    if (ns<1 || ns>=255 || spy<0 || spy>=ns || start<121 || stop>nd || stop<=start) return 1;
    const int span=stop-start, stride=ns*span;
    std::vector<double> sums(ns*(nd+1)), ma(121*stride), change(121*stride);
    for(int t=0;t<nd;t++) for(int j=0;j<ns;j++)
        sums[(t+1)*ns+j]=sums[t*ns+j]+closes[t*ns+j];
    for(int n=1;n<=120;n++) for(int k=0;k<stride;k++) {
        int p=(start-1)*ns+k;
        ma[n*stride+k]=(sums[p+ns]-sums[p+ns-n*ns])/n;
        change[n*stride+k]=closes[p]/closes[p-n*ns]-1.0;
    }
    constexpr double rate=.0015, limit=.80;
    for(int r=0;r<count;r++) {
        const int kind=params[4*r], n=params[4*r+1], m=params[4*r+2];
        if (n<1 || n>120 || m<1 || m>120 || kind<0 || kind>4) return 2;
        const double threshold=params[4*r+3];
        double cash=100, hold=0, peak=100, worst=0, costs=0;
        int old=-1, trades=0;
        bool halted=false;
        auto mark=[&](){
            const double eq=cash+hold;
            peak=std::max(peak,eq);
            const double dd=1.-eq/peak;
            worst=std::max(worst,dd);
            if (dd>=.20) halted=true;
        };
        for(int t=start;t<stop;t++){
            int p=t*ns, k=(t-start)*ns;
            int desired=kind==1?spy:-1;
            if(kind>=2) {
                const double* slow=&ma[m*stride+k];
                const double* fast=kind==4?&ma[n*stride+k]:&change[n*stride+k];
                double best=-1.;
                for(int j=0;j<ns;j++){
                    if (closes[p-ns+j]<slow[j]) continue;
                    double score=fast[j];
                    if(kind==4){
                        if (score<=slow[j]) continue;
                        score=score/slow[j]-1.;
                    } else {
                        if(kind==3) score=-score;
                        if(score<=threshold) continue;
                    }
                    if(score>=best) { best=score; desired=j; }
                }
            }
            targets[r*span+t-start]=uint8_t(desired+1);
            if(halted && old<0) continue;
            if(old>=0) hold*=opens[p+old]/closes[p-ns+old];
            mark();
            if(halted) desired=-1;
            if(desired!=old || (old>=0 && hold>(cash+hold)*limit+1.e-9)){
                if(old>=0 && old!=desired){
                    double fee=hold*rate;
                    cash+=hold-fee; hold=0.; costs+=fee; ++trades;
                }
                if(desired>=0){
                    const double delta=limit*(cash+hold)-hold;
                    if(delta>0 && desired!=old){
                        double gross=std::min(delta/(1+limit*rate),cash/(1+rate)), fee=gross*rate;
                        cash-=gross+fee; hold+=gross; costs+=fee; ++trades;
                    } else if(delta < -1.e-9){
                        double gross=-delta/(1-limit*rate),fee=gross*rate;
                        hold-=gross; cash+=gross-fee; costs+=fee; ++trades;
                    }
                }
            }
            old=desired;
            if(old>=0) hold*=closes[p+old]/opens[p+old];
            mark();
        }
        double ret=(cash+hold)/100.-1.;
        out[5*r]=ret; out[5*r+1]=worst; out[5*r+2]=trades;
        out[5*r+3]=ret-worst; out[5*r+4]=costs;
    }
    return 0;
}
