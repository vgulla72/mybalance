# How the sample data stays physiologically realistic

The sample persona is fabricated, but its metrics are linked the way they are in real
people. Every number below lives in `PHYSIOLOGY` and `EFFECTS` in
`mybalance/generator/core.py`, is written to `ground_truth.json`, and is checked by
`tests/validation/test_physiology.py`.

No real person's data is in this repository. The links are calibrated to published
results from large anonymized datasets. Blood pressure and glucose are also checked
against the NHANES 2017–18 files directly (see "Checked against NHANES" below).

## The chain

1. **Schedule → bedtime.** A late workday pushes bedtime later (last meeting + ~75 min).
   Travel and the 3 days after a move add 1–3 h of shift (jet lag).
2. **Sleep score → hours asleep → wake time.** A score of 80 ≈ 7.5 h asleep. Each hour
   less is ~8 points lower, as in consumer sleep scores that are mostly duration.
   Wake time = bedtime + hours asleep, so bedtime, wake time and score always agree.
3. **Sleep → resting heart rate.** A worse night than usual comes with a higher resting
   HR the next morning (day-to-day correlation about −0.35 to −0.45). The nights that
   late workdays and travel disturb also raise resting HR (+1 bpm and +2 bpm). Day-to-day
   spread is ~2–3 bpm. Quer et al. found an average within-person SD of 3.0 bpm, and the
   lowest resting HR at 7–7.5 h of sleep, in 92,457 Fitbit users.
4. **Sleep, resting HR and activity → blood pressure.** Each home reading (2–3 a week)
   is 122/78 mmHg plus:
   - +2.0 / +1.5 mmHg for each hour of sleep below 7.5 h the night before
   - +0.12 / +0.12 mmHg for each bpm of resting HR above 60
   - −0.8 / −0.5 mmHg for each 1,000 steps a day (7-day average) above 8,000
   - +2 / +1.5 mmHg over the last 6 weeks, alongside the resting HR drift

   Systolic and diastolic share most of their day-to-day variation (correlation about
   0.7). A second reading minutes later differs by ~3.5 mmHg, with no lower average. Lost sleep raises next-day
   BP. A 24 h sleep loss raised SBP by 5.7 and DBP by 6.3 mmHg in one study (Makarem et al.).
5. **HbA1c → fasting glucose.** HbA1c reflects about 3 months of glucose, so it moves
   smoothly between quarterly tests. Fasting glucose = 99 mg/dL at HbA1c 5.4%, +12 mg/dL
   per HbA1c point (sd 5). So the persona's HbA1c rise from 5.4% to 5.8% brings fasting
   glucose from ~99 to ~104 mg/dL, which matches the NHANES medians. A few
   nights of short sleep are *not* made to raise fasting glucose: Wang et al. saw lower
   insulin sensitivity but no fasting-glucose change after 3 restricted nights.
6. **Resting HR and steps → VO2 max.** The monthly estimate scales with 1 / resting HR
   (Uth et al.'s HRmax/HRrest method): 42 at a 30-day resting HR of 60, +0.3 per 1,000
   daily steps. When resting HR drifts up in the last 6 weeks, VO2 max dips.
7. **Meals fit the waking day.** The first meal comes at least 20 min after waking, and
   the last meal at least 45 min before that night's bedtime.

## Checked against NHANES 2017–18

Run `python scripts/calibrate_nhanes.py <folder with DEMO_J, BPX_J, GLU_J, GHB_J .XPT>`.
The files stay on your Mac (`myBalance/real-data/nhanes`), never in this repo. Results for
adults 35–55:

| Measure | NHANES | Generator |
|---|---|---|
| Fasting glucose by HbA1c, non-diabetic (median) | 100 at 5.4–5.6%, 103 at 5.6–5.8%, 105 at 5.8–6.0% | 99 + 12 × (A1c − 5.4) → 101 at 5.6, 104 at 5.8 |
| Blood pressure, men 35–55 | 124/79 mmHg | 122/78 baseline, ~124/79 average |
| Systolic–diastolic correlation | 0.68 | ~0.7 |
| Pulse pressure (1st–99th pct) | 26–86 mmHg | inside that range |
| Second reading vs first | −0.2 / +0.2 mmHg | 0 / 0 |
| Reading-to-reading sd, one sitting | 3.5 / 3.4 mmHg | 3.5 |
| BP per 1 bpm higher pulse | +0.11 / +0.12 mmHg | +0.12 / +0.12 |

These are differences *between* people at one visit. Day-to-day changes in one person
(sleep, activity) come from the studies above.

## What stays the same

- The planted patterns P1–P9 keep their exact sizes, so the insight engine checks still
  hold. Random noise is balanced against the calendar so chance can't create patterns,
  now also for blood pressure and glucose. The control dataset still shows no patterns.
- Values stay inside the registry's plausible ranges and import with no skipped rows.

## Not modelled (yet)

Seasonal resting HR changes (~2 bpm a year, highest in January in Quer et al.), illness,
alcohol, caffeine, menstrual cycle, and blood-pressure time of day.

## Sources

- Quer G, et al. Inter- and intraindividual variability in daily resting heart rate…
  92,457 adults. *PLOS ONE* 2020. https://pmc.ncbi.nlm.nih.gov/articles/PMC7001906
- Makarem N, et al. The effect of sleep disturbances on blood pressure. *Hypertension*
  2021. https://pmc.ncbi.nlm.nih.gov/articles/PMC7946733
- NHANES 2017–2018 (CDC/NCHS) public files DEMO_J, BPX_J, GLU_J, GHB_J.
  https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2017/DataFiles/GLU_J.htm
- NHANES 1999–2008 HbA1c vs fasting plasma glucose (HbA1c = 0.017 × FPG + 3.7).
  https://pmc.ncbi.nlm.nih.gov/articles/PMC4454807
- Wang X, et al. Short sleep and insulin sensitivity (3 nights restricted). *Sleep Health*
  2016. https://pmc.ncbi.nlm.nih.gov/articles/PMC5557027/
- Uth N, et al. Estimation of VO2max from the ratio between HRmax and HRrest.
  *Eur J Appl Physiol* 2004.
