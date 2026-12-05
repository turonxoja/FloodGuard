# FloodGuard pitch plan (presenter)

Numbers below come from `outputs/summary_metrics.csv` and `outputs/validation_summary.csv` (final run, 5 Dec 2026).

## Timing rules

- **Stage 1:** 3-min video + 2-min Q&A. The jury reviews GitHub before or during.
- **Stage 2:** up to 5 min pitch (the same video must be shown at some point) + 2-min Q&A **with a live demo**. The live demo path is the viewer's **▶ 60-second tour**.

## Slides (maximum 10)

1. **FloodGuard: where did the Sardoba water go, and what did it reach?** Team, Challenge 1, one-line value proposition.
2. **The problem.** Sardoba dam breach, 1 May 2020: tens of thousands of hectares flooded. Ground reports were slow and partial. Responders need *where* and *what is exposed*.
3. **Data.** Sentinel-1A SAR (same orbit 151, 23 Apr vs 5 May 2020; sees through clouds), JRC GSW + ESA WorldCover 2020 permanent water, WorldCover 2020 cropland, OSM roads. All EU Copernicus / ESA where possible.
4. **Method in one picture.** Six step images: pre, post, change, threshold, permanent water removed, final. Rule: `post VV < T_water AND (ΔVV < T OR ΔVH < T) AND NOT permanent water`. Directional decrease only, so reservoir drawdown is never counted.
5. **Why these thresholds.** Otsu on post VV + dev points only. DEV-01 shows why VH is needed. Sensitivity chart: area stays within 11,680–15,626 ha (±1 dB) across plausible thresholds.
6. **Results.** 13,467 ha likely newly flooded · 7,368 ha cropland potentially exposed · 49.1 km drivable roads (indicative) · 109.9 km all roads. Roads by class.
7. **Validation (36 points).** 5-category table. Error examples: FP on wet irrigated fields, FN where there is no SAR water signal. Caveat: sample counts only, not area-wide accuracy.
8. **Priority locations.** Top 15 ranked places to inspect first and why (trunk road crossings, largest flooded cropland blocks, settlement edges, uncertain high-impact zones).
9. **Live product.** 3D viewer screenshot + GitHub Pages URL + QR code. Limitations in one line each.
10. **Team, reproducibility, AI disclosure.** One command `python -m src.run_all`. Who owns which module. What AI assisted with and what the team verified.

## 3-minute video script (target 2:50)

| Time | Screen | Voice-over (English) |
|---|---|---|
| 0:00–0:15 | Title, then 3D overview of Sardoba | "On 1 May 2020 the Sardoba dam failed. FloodGuard shows where the water went and what it reached, using free Copernicus radar." |
| 0:15–0:45 | Pre/post SAR crossfade with date chips | "Radar sees through clouds. We compare Sentinel-1 from 23 April and 5 May, same orbit and geometry. Water is smooth and dark to radar." |
| 0:45–1:15 | Method step carousel | "We keep only pixels that became dark: a directional decrease, never an absolute difference. So the reservoir drawdown is never counted. Permanent water is removed. Thresholds come from Otsu and the 10 development points only." |
| 1:15–1:45 | KPI tiles + exposed roads/cropland layers | "Result: 13,467 hectares likely newly flooded, 7,368 hectares of cropland and 49.1 km of drivable roads potentially exposed. Road totals are indicative because OSM is newer than 2020." |
| 1:45–2:15 | Validation panel + point colours | "On 36 independent points from Sentinel-2 we get 11 correct flood, 0 false positives, 3 missed, 14 correct non-flood and 8 uncertain. Errors come from wet irrigated fields and flooded vegetation." |
| 2:15–2:45 | Priority #1 fly-to + card | "Responders get a ranked list of where to check first, with the reason and confidence for each place." |
| 2:45–2:55 | GitHub + URL | "Everything is open and reproducible with one command. FloodGuard." |

## Q&A preparation (answers to rehearse)

- **Why −3 dB / your thresholds?** Literature default for SAR flood change. Otsu gives the water threshold. Checked on the 10 dev points only. The sensitivity analysis shows how the area changes.
- **Why not an absolute difference?** Reservoir drawdown and drying fields *increase* backscatter. An absolute difference would count them as flood. The brief requires a directional decrease.
- **How did you handle the reservoir?** `permanent_water_mask == 1` is excluded, and the change rule is directional. We checked the drained margins explicitly (figure `drawdown_check.png`).
- **Why VV and VH?** DEV-01 is flooded but changed only −2.3 dB in VV and −6.4 dB in VH. Cross-pol catches it.
- **What are your false positives?** Wet irrigated cotton/wheat in May, and smooth surfaces. **False negatives?** Flooded vegetation and buildings (double-bounce), shallow or receding water, and the 1-day gap to the optical reference.
- **Is your accuracy X%?** No. 36 points describe the sample only. We report counts, not an area-wide accuracy.
- **Why are roads indicative?** OSM geometry postdates May 2020.
- **What is the 3D for?** Flat terrain needs exaggeration to read flow paths. The 3D view makes the evidence inspectable for non-specialists.
- **What did AI do?** See README §7. Each module has a named team owner who reviewed and can explain it.
- **What next?** Copernicus DEM / HAND filter, a GFM comparison, and Galileo HAS/OSNMA-authenticated field photos for ground checks.
