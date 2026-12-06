# FloodGuard — Team Contributions & AI Use

This file records **who did what**, **where generative AI was used**, and **what the team contributed independently**.

> All reported figures (11,537.66 ha newly flooded, 6,049.30 ha cropland, 38.12 km drivable roads, 88.76 km all roads,
> 36-point check 10 / 0 / 4 / 14 / 8) are computed from the official Uzspace Data Pack by `scripts/run_analysis.js`.
> No AI tool generated or edited any of these numbers. Re-running the script reproduces them exactly.

---

## 1. Team

| Name | GitHub | Role | Responsibilities | Main files |
|---|---|---|---|---|
| Erkinjon Abdullayev | [@abdullayeverkinjon7771-alt](https://github.com/abdullayeverkinjon7771-alt) | Presenter | Pitch and Q&A lead, slides and 3-minute video, project narrative, final submission | README §2, slides, video |
| Muhammadqodir Mirzaboyev | [@Mirzaboyev-testing](https://github.com/Mirzaboyev-testing) | Developer | Pipeline architecture and integration; priority-location selection; web and 3D data export; dependencies and reproducibility | `scripts/run_analysis.js`, `scripts/export_3d_assets.js`, `notebooks/sardoba_flood_analysis.ipynb`, `package.json`, `requirements.txt` |
| Shagzodbek Shamsiyev | [@shaxzod2207](https://github.com/shaxzod2207) | Researcher | SAR flood-detection method: 5×5 speckle filter, dual-polarisation change rule chosen on the 10 dev examples, permanent-water and reservoir-drawdown handling, cleanup; data sources and limitations | README §4–5, detection step of `run_analysis.js` |
| Turonxoja Avazxonov | [@turonxoja](https://github.com/turonxoja) | Designer | 3D viewer UI/UX and visual design, legend and colour system, Blender scene and renders, slide and video visuals | `docs/index.html`, `docs/sim3d.html`, `blender_sim/build_blender_scene.py` |
| Umarxon Abitxonov | [@umarxon7887](https://github.com/umarxon7887) | Tester | Exposure checks (ha, clipped road km, vector/raster cross-check), 36-point check and error analysis, output schema checks, fresh-clone reproduction test, viewer test on the demo laptop, repository and GitHub Pages | `outputs/*`, `outputs/validation_results.csv`, `.gitignore` |

---

## 2. Generative AI: where it was used

| Component | AI tool | What the AI did | What the team did |
|---|---|---|---|
| `scripts/run_analysis.js`, `scripts/export_3d_assets.js` | Google Antigravity | Scaffolded GeoTIFF/GeoPackage reading/writing, polygonising and road-clipping code | Defined the method, thresholds, masks, AOI/CRS rules and outputs; ran it; checked every output against the Data Pack and templates |
| `notebooks/sardoba_flood_analysis.ipynb` | AI coding assistant | Helped write the Python (rasterio/geopandas) version of the pipeline | Ran it in Colab/Jupyter, compared it with the Node.js results |
| `docs/index.html` (dashboard) | Google Antigravity | Scaffolded the Canvas map and panels | Decided the 5 sections, layers, EN/UZ text and what each panel shows |
| `docs/sim3d.html` (WebGL 3D) | Claude Code (Anthropic) | Wrote the shaders, outside-AOI context terrain, optimisation and UI code | Set the requirements (4 flood states, paused default view, AOI honesty note, Google Material icons), tested in the browser, approved the design |
| `blender_sim/build_blender_scene.py` | Claude Code (Anthropic) | Wrote the Blender Python that builds terrain, flat water and overlays | Composed cameras and lighting in Blender 4.0, rendered and selected the images |
| README, slides, video text, prep notes | AI writing assistant | Helped with English wording and structure; flagged inconsistencies | Content, numbers, claims and limitations decided and checked by the team |
| Video voice-over (product video) | ElevenLabs (AI text-to-speech voice) | Read the team's English script aloud | Wrote the script, set the timing, reviewed the final video |

**Not done by AI:** choosing the challenge and method, the dev/validation split, threshold choices, judging the
validation outcomes, checking all numbers, art direction, testing and presenting.

---

## 3. Q&A quick answers

**How did you use AI?** "As a coding assistant: Google Antigravity and Claude Code wrote much of the boilerplate code.
The decisions were ours: the detection rule, the masks, tuning only on 10 dev points, the 36-point check and the
priority logic. Every number comes from the Data Pack through our script, and anyone can re-run it."

**What is your own contribution?** "The end-to-end workflow, the threshold choice and its justification, the error
analysis of the 4 missed and 8 uncertain points, the road/settlement/cropland prioritisation (FL-001, the A373a trunk
road, is #1), and the rescue-oriented 3D visualisation."

**Is the landscape outside the boundary real?** "No. Inside the dashed AOI boundary everything is Data Pack data;
outside it is labelled illustrative context terrain."

Detailed per-role preparation notes are kept by the team (`team_prep/`, not published).
