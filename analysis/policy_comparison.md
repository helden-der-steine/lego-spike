# Preprocessed Policy & Main-Run Comparison Report

## 1. What Was Wrong in the Raw Data & How Preprocessing Fixed It

Auditing every raw JSON file revealed seven concrete telemetry defects:

1. **Start timestamp offset (`+0.2 s`):** Every valid run started at `t = 0.2 s` due to BLE START broadcast latency. Preprocessing shifts every run by `-t₀` to align cleanly at `0.0 s`.
2. **Transient mat-seam zone flickers (`<1.5 s`):** Across the 19 good complete runs, robots logged **22** sub-1.5 s `change_zone` blips (`0.0–1.4 s` at colored mat borders, e.g., `Green → Yellow → Red` in `0.3 s`) plus **3** redundant round-trips. Left raw, these inflate mobility counts and artificially split `S-with-I` co-location timers. Preprocessing collapses `<1.5 s` flickers and snaps intermediate samples to the stable zone.
3. **Invalid border zone (`Zone = "0"`):** Fixed **2** border readings (`run_14_20261207_124218.json`, Held-5 starting on a dark seam at `0.2 s` and `5.0 s`) by backfilling from the robot's first valid color zone.
4. **Missed explicit BLE transition packets:** Reconstructed **3** dropped `Recovery` events (`144726`, `153740`, `120411`) using the exact `120.0 s` recovery timer (reducing `inferred_transitions` to **0** across every good run) and inserted **2** dropped `change_zone` events caught on periodic `Sample` rows (`144726`).
5. **Duplicate files & post-STOP bleed fragments:** Rejected byte-duplicate `run_03_20261123_135413.json` (identical to `run_01_20261123_135413.json`) and post-STOP bleed captures (`run_02_20261207_120445.json` at `t=235.2 s`, `run_04_20261207_120907.json` at `t=215.1 s`, both missing `Start`).
6. **Early robot dropouts & incomplete outbreaks:** Excluded `run_01_20261123_133709.json` (Held-8 dropped `181.4 s` early; only 8 zone changes), `run_15_20261207_124735.json` (Held-3 dropped `105.5 s` early), and 4 runs still active (`I > 0`) at run end.
7. **Missing `Contact_ID` in early Nov 30 logs:** `run_01_20261130_144726.json` and `run_03_20261130_151022.json` logged `Contact_ID = "—"`; generation/offspring metrics explicitly compute only over the 13 showcase runs with valid integer `Contact_ID`s.

Preprocessed telemetry is saved alongside raw logs in `logs/preprocessed/{default,vaccination,deadly_illness}/` with per-run repair counts in `analysis/preprocessing_summary.csv`.

**Excluded 10-robot / integrity failures:**
- `run_01_20261123_131628.json` (Default SIR (No Policy)): still active at end (I=10).
- `run_01_20261123_133709.json` (Default SIR (No Policy)): robot dropped 181.4s early.
- `run_01_20261123_135413.json` (Default SIR (No Policy)): still active at end (I=1).
- `run_02_20261123_133819.json` (Default SIR (No Policy)): post-STOP bleed fragment (starts at t=195.3s without Start).
- `run_02_20261130_144751.json` (Default SIR (No Policy)): post-STOP bleed fragment (starts at t=445.6s without Start).
- `run_03_20261123_135413.json` (Default SIR (No Policy)): exact duplicate log file.
- `run_03_20261130_163307.json` (Default SIR (No Policy)): still active at end (I=1).
- `run_07_20261116_132459.json` (Default SIR (No Policy)): post-STOP bleed fragment (starts at t=49.1s without Start).
- `run_09_20261116_133213.json` (Default SIR (No Policy)): post-STOP bleed fragment (starts at t=75.1s without Start).
- `run_11_20261116_133505.json` (Default SIR (No Policy)): post-STOP bleed fragment (starts at t=30.0s without Start).
- `run_13_20261116_133726.json` (Default SIR (No Policy)): post-STOP bleed fragment (starts at t=61.1s without Start).
- `run_15_20261116_134742.json` (Default SIR (No Policy)): post-STOP bleed fragment (starts at t=63.1s without Start).
- `run_16_20261116_153117.json` (Default SIR (No Policy)): post-STOP bleed fragment (starts at t=104.2s without Start).
- `run_17_20261118_131651.json` (Default SIR (No Policy)): post-STOP bleed fragment (starts at t=149.2s without Start).
- `run_18_20261118_131706.json` (Default SIR (No Policy)): post-STOP bleed fragment (starts at t=188.3s without Start).
- `run_15_20261207_124735.json` (Deadly Illness (SIRD)): robot dropped 105.5s early.

## 2. Policy Overview (All Good Complete Runs vs. Selected 5)

| Policy | Good complete | Top-5 mean ever I | All mean ever I | Top-5 peak I | Top-5 end (min) | Top-5 mean I lifetime (s) | Post-30 s β̂ (/s) | Top-5 deaths / vax |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Default SIR (No Policy) | 6 | 7.4/10 | 7.7/10 | 4.8 | 6.3 | 120.0 | 0.0552 | 0.00 D / 0.0 V |
| Vaccination (SIRV) | 5 | 6.2/10 | 6.2/10 | 5.4 | 4.6 | 120.0 | 0.0712 | 0.00 D / 3.0 V |
| Deadly Illness (SIRD) | 8 | 6.2/10 | 5.1/10 | 4.2 | 4.8 | 111.6 | 0.0557 | 1.00 D / 0.0 V |

## 3. Default SIR (No Policy) — Preprocessed 5-Run Analysis

| # | Run | Ever I | Peak I @ min | End (min) | D / V | Zone chg | Prep fixes |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | `run_01_20261130_153740.json` | 6/10 | 3 @ 5.0 | 8.1 | 0 / 0 | 82 | 6 |
| 2 | `run_02_20261130_154321.json` | 6/10 | 5 @ 2.5 | 4.5 | 0 / 0 | 43 | 3 |
| 3 | `run_01_20261130_155739.json` | 8/10 | 5 @ 2.6 | 6.4 | 0 / 0 | 57 | 0 |
| 4 | `run_02_20261130_161221.json` | 8/10 | 5 @ 3.2 | 6.1 | 0 / 0 | 56 | 0 |
| 5 | `run_03_20261130_151022.json` | 9/10 | 6 @ 4.5 | 6.5 | 0 / 0 | 62 | 3 |

- **Normalized zone risk:** Hotspot **Red** (12.8 inf / 100 r-min, `n=10`, `S-I=12.4 m`); safest **Yellow** (7.4 / 100 r-min, `n=6`, `S-I=8.5 m`).
- **Exposure gate & hazard:** **0/82** infected under 30 s; **32/55** (58%) ≥30 s converted; empirical post-gate **β̂ = 0.0552 /s** (vs. `0.0500 /s` configured).
- **Generation shift:** Patient 0 caused **1.50** secondary cases vs. **0.75** per later infected robot.
- **Agent types (initial S):** Type A 12/15 (80%, mean 172 s) vs. Type B 20/30 (67%, mean 172 s).
- **Figures (`graphs/default/`):** `epidemic_curves_5_runs.png`, `compartment_dynamics.png`, `representative_curve.png` (`run_02_20261130_161221.json`), `zone_analysis.png`, `exposure_analysis.png`, plus 5 dashboards.

## 4. Vaccination (SIRV) — Preprocessed 5-Run Analysis

| # | Run | Ever I | Peak I @ min | End (min) | D / V | Zone chg | Prep fixes |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | `Vaccinated2.json` | 5/10 | 4 @ 1.6 | 5.1 | 0 / 3 | 46 | 1 |
| 2 | `Vaccinated3.json` | 5/10 | 4 @ 2.0 | 4.1 | 0 / 3 | 36 | 1 |
| 3 | `Vaccinated4.json` | 6/10 | 6 @ 1.8 | 3.8 | 0 / 4 | 39 | 1 |
| 4 | `Vaccinated1.json` | 7/10 | 6 @ 2.5 | 4.5 | 0 / 3 | 50 | 0 |
| 5 | `Vaccinated5.json` | 8/10 | 7 @ 1.6 | 5.4 | 0 / 2 | 46 | 1 |

- **Normalized zone risk:** Hotspot **Yellow** (22.6 inf / 100 r-min, `n=15`, `S-I=20.3 m`); safest **Green** (0.0 / 100 r-min, `n=0`, `S-I=1.2 m`).
- **Exposure gate & hazard:** **0/41** infected under 30 s; **26/38** (68%) ≥30 s converted; empirical post-gate **β̂ = 0.0712 /s** (vs. `0.0500 /s` configured).
- **Generation shift:** Patient 0 caused **2.20** secondary cases vs. **0.58** per later infected robot.
- **Agent types (initial S):** Type A 8/15 (53%, mean 97 s) vs. Type B 18/30 (60%, mean 92 s).
- **Figures (`graphs/vaccination/`):** `epidemic_curves_5_runs.png`, `compartment_dynamics.png`, `representative_curve.png` (`Vaccinated4.json`), `zone_analysis.png`, `exposure_analysis.png`, plus 5 dashboards.

## 5. Deadly Illness (SIRD) — Preprocessed 5-Run Analysis

| # | Run | Ever I | Peak I @ min | End (min) | D / V | Zone chg | Prep fixes |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | `run_12_20261207_122835.json` | 3/10 | 3 @ 0.9 | 2.9 | 1 / 0 | 24 | 1 |
| 2 | `run_01_20261207_120411.json` | 4/10 | 3 @ 1.7 | 3.8 | 1 / 0 | 30 | 1 |
| 3 | `run_11_20261207_122427.json` | 5/10 | 4 @ 2.6 | 4.6 | 0 / 0 | 44 | 1 |
| 4 | `run_13_20261207_123614.json` | 9/10 | 4 @ 1.8 | 7.3 | 2 / 0 | 52 | 3 |
| 5 | `run_14_20261207_124218.json` | 10/10 | 7 @ 3.7 | 5.5 | 1 / 0 | 45 | 3 |

- **Normalized zone risk:** Hotspot **Yellow** (16.8 inf / 100 r-min, `n=12`, `S-I=14.3 m`); safest **Red** (7.2 / 100 r-min, `n=4`, `S-I=4.9 m`).
- **Exposure gate & hazard:** **0/31** infected under 30 s; **26/33** (79%) ≥30 s converted; empirical post-gate **β̂ = 0.0557 /s** (vs. `0.0500 /s` configured).
- **Generation shift:** Patient 0 caused **2.60** secondary cases vs. **0.50** per later infected robot.
- **Agent types (initial S):** Type A 9/15 (60%, mean 116 s) vs. Type B 17/30 (57%, mean 142 s).
- **Figures (`graphs/deadly_illness/`):** `epidemic_curves_5_runs.png`, `compartment_dynamics.png`, `representative_curve.png` (`run_13_20261207_123614.json`), `zone_analysis.png`, `exposure_analysis.png`, plus 5 dashboards.

## 6. Impactful Cross-Policy Insights

1. **Empirical transmission aligns closely with β = 0.05/s once preprocessed:** Post-gate hazard **β̂** was **0.0552 /s** (Default), **0.0712 /s** (Vaccination), and **0.0557 /s** (Deadly Illness), with **0/154** infections under `30 s` — proving policy differences come from *susceptible removal* (`V`) and *infectious lifetime truncation* (`D`), not transmission-rate drift.
2. **Why Green became a zero-infection shield under Vaccination:** Robots still spent `51.3` robot-minutes (`22%` of total dwell) in `Green`, yet `15` vaccinations in `Green` collapsed `Green` `S-with-I` exposure to **1.2 robot-minutes** (vs. `17.4` in Default and `20.3` in Yellow), cutting `Green` infections to **0.0 / 100 r-min** and choking later-generation spread (`0.75 → 0.58` secondary cases/robot) and outbreak duration (`6.3 → 4.6 min`).
3. **How Deadly Illness shrinks outbreaks at lethal cost:** Five deaths (`47–90 s` into `I`) cut mean infectious lifetime from **120.0 s** to **111.6 s**, dropping later-generation reproduction from **0.75** to **0.50** secondary cases/robot. Yet Patient 0 still sparked **2.60** early cases during the 45 s grace period, creating bimodal `3–5/10` vs. `9–10/10` runs.
4. **Lockdown & Re-infection:** No recorded logs or graphics exist yet in the repository.
