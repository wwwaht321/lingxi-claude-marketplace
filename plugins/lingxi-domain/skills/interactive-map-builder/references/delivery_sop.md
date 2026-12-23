# Delivery SOP: scenario presets & pre-delivery acceptance

Fixed workflow for turning a map build into a repeatable deliverable. Two additions this
Skill does not already spell out:

- **A. Scenario-differentiated configuration presets** — pick template + default search/filter
  fields + click-to-show fields + display emphasis per business scenario, instead of re-deriving
  them every project.
- **B. Pre-delivery acceptance checklist ("four checks")** — the handoff gate that goes beyond the
  in-machine `verify`: open on a *different* machine, decide basemap online-dependency, and screen
  fields that must not leave the building.

Everything about data correctness, geometry repair, and build mechanics stays in the Workflow and
Non-negotiable checks. This file does not duplicate them.

## Scope: where this SOP fits

| Concern | Owner | This file |
|---|---|---|
| Coordinate/CRS correctness, dedupe, mixed category values | `qgis` skill `gis_pipeline` stage2 QA + MapSpec | Not repeated |
| Acquisition, render, build, verify mechanics | Skill Workflow steps 1–10 | Not repeated |
| **Which template + fields + emphasis per scenario** | **This file, part A** | Added |
| **Handoff acceptance: foreign machine, basemap, export screening** | **This file, part B** | Added |

Rule from the article this is based on: *"AI saves the repetitive code; whether the spatial data
is correct is still your job. The craft is in decomposing the request."* So A sets sensible
defaults to decompose fast; B forces the human check AI cannot do.

## A. Scenario-differentiated configuration presets

Same engine, different project — what changes is usually the **fields and display emphasis**, not
the Skill. Pick the row that matches the deliverable's purpose, then override only what the user
actually cares about. Bracketed notes give an agricultural-environment example.

| Scenario (purpose) | Template | Default searchable | Default filters | Click-to-show | Display emphasis |
|---|---|---|---|---|---|
| **Facilities / asset registry** — quick locate + read a record `[农业设施、监测点、泵站]` | `map-list` (primary = the registry layer) | name + code | type, status | full attribute row, one per line | fast pinpointing; context layers muted; record list first |
| **Site selection / parcels** — inspect candidates against context `[耕地/永久基本农田选址、地块]` | `multilayer` (parcels primary; roads/water/boundaries as context) | parcel id + name | area band, class/status | id, area, category, key attributes | multiple layers switchable independently; parcel reads first |
| **Planning / reporting map** — switch layers, show relationships `[道路·水系·绿地·农用地多图层汇报]` | `multilayer` | — (optional) | per-layer visibility | — | layer hierarchy; coordinated opacity so one layer leads |
| **Demo / slide handoff** — present on a screen, no install `[汇报投屏、双击即开]` | `map-list` or `multilayer` + static slide PNG if a still figure is wanted | name | 1–2 high-value | top 3 fields only | large symbols, dense context lowered; verify legible at projection distance |

Applying a preset: set the template and primary layer in `init-spec`, fill the defaults above into
the MapSpec, keep Atlas Studio Light for omitted values. Record which preset and which overrides in
the build report so the next project starts from the diff, not from scratch. Run one real dataset
through A→B end to end before reusing the preset on a new scenario.

## B. Pre-delivery acceptance checklist (the four checks)

Run in order, after `verify` passes and `map.html` opens locally. All four are human gates — the
engine cannot do them for you.

### B1. Data correctness (you look, AI does not)

- [ ] Spot-check 20+ points against known landmarks / the live basemap: coordinates land where the
      record says, no systematic offset (the "shifted 2 km" failure).
- [ ] Filter results match the source: counts per type/status equal the list you can recount by hand.
- [ ] Click-to-show is right: no misaligned columns, no silent nulls shown as text, no duplicated
      or missing records.

### B2. Open on a different machine (engine verify is same-machine only)

- [ ] Open the `dist` folder by double-click on a **second** computer / a clean browser profile,
      `file://` — page boots, no console errors, no missing fonts/icons.
- [ ] Every visible control (search, filters, layer toggles, share view) still works there.
- [ ] Narrow-screen / projected layout did not break on the target screen.

### B3. Basemap online-dependency (record it, don't assume)

- [ ] State explicitly whether the backdrop needs network (online tiles) or is self-contained.
- [ ] If it needs network: confirm the offline/intranet fallback still leaves business controls
      usable and shows a localized reason (Skill Non-negotiable — verify it, don't just trust it).
- [ ] Write "this map requires internet / works offline" into the delivery notes so the receiver
      is not surprised.

### B4. Export screening — what must not leave the building (genuinely new, Skill has no equivalent)

- [ ] Walk every layer and field: over-precise coordinates, classified/sensitive points, internal
      codes, personal data, or any field the delivery channel is not cleared for.
- [ ] Pick a redaction strategy (reduce precision / drop column / blank out / split dataset) and
      record it in `build_report.json` + delivery notes.
- [ ] Match the delivery channel to the data grade: local double-click, intranet, or public URL.
      Public hosting is a separate workflow that re-confirms permission to expose embedded data —
      screening in B4 is what precedes that decision.

## C. Reuse discipline

- A and B are templates, not gospel. The Skill's own Non-negotiable checks and `verify` still run
  first; this SOP adds scenario speed (A) and the foreign-machine/export gate (B).
- Keep the "run one real dataset end-to-end before moving to the next scenario" habit — presets are
  only worth it after a second scenario has reused them without re-deriving the fields.
