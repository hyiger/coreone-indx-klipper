import math
KZ = -273.15
class T:
    def __init__(self,pullup,inline): self.pullup=pullup; self.inline=inline; self.c1=self.c2=self.c3=0.
    def coef(self,t1,r1,t2,r2,t3,r3):
        i1,i2,i3=1/(t1-KZ),1/(t2-KZ),1/(t3-KZ)
        l1,l2,l3=math.log(r1),math.log(r2),math.log(r3)
        L1,L2,L3=l1**3,l2**3,l3**3
        i12,i13=i1-i2,i1-i3; l12,l13=l1-l2,l1-l3; m12,m13=L1-L2,L1-L3
        self.c3=((i12-i13*l12/l13)/(m12-m13*l12/l13))
        self.c2=(i12-self.c3*m12)/l12
        self.c1=i1-self.c2*l1-self.c3*L1
    def temp(self,adc):
        adc=max(.00001,min(.99999,adc)); r=self.pullup*adc/(1-adc)
        if r-self.inline<=0: return float('inf')
        ln=math.log(r-self.inline); it=self.c1+self.c2*ln+self.c3*ln**3
        return 1/it+KZ
    def adc(self,temp):
        it=1/(temp-KZ)
        y=(self.c1-it)/(2*self.c3); x=math.sqrt((self.c2/(3*self.c3))**3+y**2)
        ln=(x-y)**(1/3)-(x+y)**(1/3); r=math.exp(ln)+self.inline
        return r/(self.pullup+r)
    def Rintr(self,temp):  # intrinsic thermistor R at temp (inline-independent SH inverse)
        it=1/(temp-KZ)
        y=(self.c1-it)/(2*self.c3); x=math.sqrt((self.c2/(3*self.c3))**3+y**2)
        ln=(x-y)**(1/3)-(x+y)**(1/3); return math.exp(ln)

# The cold observation is a 33.3 C reading at 25 C. At each candidate
# hot anchor we assume that the original model is accurate.
COLD_TRUE = 25.
COLD_READING = 33.3
BASE_PULLUP = 430.


def fit(baseline, hot):
    # Solve pullup * adc/(1-adc) - inline = intrinsic resistance at
    # each anchor. Keep the inputs so the check replays the same ADCs.
    cold_adc = baseline.adc(COLD_READING)
    hot_adc = baseline.adc(hot)
    cold_ratio = cold_adc / (1. - cold_adc)
    hot_ratio = hot_adc / (1. - hot_adc)
    cold_r = baseline.Rintr(COLD_TRUE)
    hot_r = baseline.Rintr(hot)
    pullup = (cold_r - hot_r) / (cold_ratio - hot_ratio)
    inline = pullup * cold_ratio - cold_r
    model = T(pullup, inline)
    model.c1, model.c2, model.c3 = baseline.c1, baseline.c2, baseline.c3
    return model, ((COLD_TRUE, cold_adc), (hot, hot_adc))


def reading(reported, target):
    if not math.isfinite(reported):
        return "CEIL  (err N/A)"
    return f"{reported:7.1f}C  (err {reported - target:+6.1f})"


def main():
    baseline = T(BASE_PULLUP, 0.)
    baseline.coef(25, 100000, 50, 31230, 125, 2066)
    for temp in (25, 33.3, 50, 125, 150, 215, 250, 290):
        print(f"  R_intrinsic({temp:>5}C) = {baseline.Rintr(temp):>10.1f} ohm")

    for hot in (150, 250):
        model, anchors = fit(baseline, hot)
        print(f"\nfit(25,{hot}): pullup={model.pullup:.1f} inline={model.inline:.1f}")
        if model.inline < 0:
            print("  Negative inline resistance cannot be configured.")
        print("  Anchor check (observed cold reading, assumed accurate hot reading)")
        for target, adc in anchors:
            reported = model.temp(adc)
            print(f"    target {target:5.1f}C, baseline {baseline.temp(adc):5.1f}C"
                  f" -> reads {reading(reported, target)}")
            if not math.isclose(reported, target, abs_tol=1.e-6):
                raise ValueError(f"Fit failed to recover the {target}C anchor")

        print("  Ideal baseline sweep (430 ohm pullup, no cold offset)")
        for temp in (25, 150, 215, 250, 290):
            adc = baseline.adc(temp)
            resistance = model.pullup * adc / (1. - adc) - model.inline
            reported = model.temp(adc)
            print(f"    true {temp:4}C -> computed Rth={resistance:9.1f} ohm"
                  f" -> reads {reading(reported, temp)}")


if __name__ == '__main__':
    main()
