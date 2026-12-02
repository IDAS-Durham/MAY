# romantic_relationships.yaml

Assigns a sexual orientation to every eligible person and stamps a relationship status. It does not form partnerships: it recognises the cohabiting couples household allocation already built (the `cohabiting_couple` person property, written when a relationship rules pair is flagged `creates_romantic_couple`). Two modes are available: data-driven (per-area census marginals raked against a national prior, recommended for UK worlds) and YAML-only (hand-tuned national probabilities, for worlds without area-level data).

**Topic:** [Relationships](index.md)  
**Path:** `configs/2021/relationships/romantic_relationships.yaml`

---

## Enabling it

The world config names this file:

```yaml
romantic_relationships:
  enabled: true
  config: "${config_root}/relationships/romantic_relationships.yaml"
```

`config` is relative to the world config. With `enabled: true`, `config` is required. With `enabled: false` (the default when the block is absent) nothing is checked or run.

---

## Keys

| Key | Description |
|---|---|
| `name` | Label for this relationship config; used in logs |
| `eligibility` | Filters deciding who gets an orientation |
| `data_sources` | National prior and per-area marginal CSV files; omit to use the YAML mode |
| `sexual_orientations` | Orientation types, YAML-mode probabilities and age adjustments, and couple compatibility |
| `storage` | Keys written to `person.properties` for orientation and relationship status |

---

## `name`

```yaml
name: "romantic_relationships"
```

Used only for logging.

---

## `eligibility`

```yaml
eligibility:
  global_filters:
    - attribute: "age"
      type: "numerical"
      min: 16
      max: 120
```

A person gets an orientation and a status only if they pass every filter in `global_filters`. Filters have the same shape as distributor global filters: `numerical` uses inclusive `min`/`max`; `categorical` uses `value` or `values`. A person missing the attribute fails the filter. With no filters, everyone is eligible.

---

## `data_sources`

```yaml
data_sources:
  demographic_distribution:            # P(orientation | sex, age_group)
    path: "${data_root}/population/sexual_orientation/orientation_prevalence_synthetic.csv"
  geo_distribution:                    # P(orientation | geo_unit)
    path:
      - "${data_root}/population/sexual_orientation/EW_orientation_by_mgu.csv"
      - "${data_root}/population/sexual_orientation/SCT_orientation_by_mgu.csv"
      - "${data_root}/population/sexual_orientation/NI_orientation_by_mgu.csv"
    geo_level: "MGU"
```

When present, the engine rakes the two by Iterative Proportional Fitting (IPF) into `P(orientation | sex, age, area)`.

- `demographic_distribution.path`: one file, the national prior. Columns `sex`, `orientation`, `age_group`, `probability`. Age groups are bands such as `16-24` or `75+`.
- `geo_distribution.path`: one file or a list of them, stacked into one table (here one per UK nation). Columns `geo_unit` and one share column per orientation type. A `geo_unit` appearing in two files is an error.
- `geo_distribution.geo_level`: the geography level the `geo_unit` codes are at. Required; no default. Each person is matched to the area that is their geographical unit's ancestor at this level.

Paths are relative to this file. Preflight checks every file exists, so a missing one is reported by `--preflight-only` before the build. `demographic_distribution.path` must be a single path; a list is a problem.

A person with no area at `geo_level`, or in an area absent from the marginals, is sampled from the national prior for their sex and age group.

!!! warning "The shipped national prevalence file is synthetic"

    The measured `P(orientation | sex, age)` table is embargoed and is not distributed with this repo. `orientation_prevalence_synthetic.csv` is a generated stand-in: its age gradient and sex difference follow patterns published in census bulletins, but the values are invented.

    The per-area marginals *are* real census data, and because the two are reconciled by IPF, each area is still raked to its measured LGB+ level. What the synthetic file governs is how that level is spread across age and sex. Area-level output remains usable; **orientation-by-age figures taken from a generated world restate the stand-in model and must not be reported as estimates.**

Omit this entire block for worlds without area-level orientation data; the engine then uses `sexual_orientations.probabilities` and `age_adjustments`.

---

## `sexual_orientations`

```yaml
sexual_orientations:
  types:
    - heterosexual
    - homosexual
    - bisexual
  probabilities:          # YAML mode only
    male:
      heterosexual: 0.90
      homosexual: 0.05
      bisexual: 0.05
    female:
      heterosexual: 0.90
      homosexual: 0.04
      bisexual: 0.06
  age_adjustments:        # YAML mode only
    "16-25":
      bisexual: 1.3
    "75+":
      homosexual: 0.7
  compatibility:
    heterosexual:
      male: [female]
      female: [male]
    homosexual:
      male: [male]
      female: [female]
    bisexual:
      male: [male, female]
      female: [male, female]
```

`types` lists the orientation labels. Labels must match the column names of the per-area marginals, the `orientation` values of the national prior, and the keys of `probabilities`, `age_adjustments` and `compatibility`. Defaults to `heterosexual`, `homosexual`, `bisexual`.

`probabilities` (YAML mode only) gives national probabilities keyed by sex (`male`, `female`) then orientation. Values need not sum to 1.0; the engine renormalises.

`age_adjustments` (YAML mode only) multiplies the named orientations' probabilities for people in an age band, before renormalising. Keys are bands such as `"16-25"` or `"75+"`. A person falls in the first band containing their age.

!!! bug "Age adjustments currently have no effect"

    An internal all-ages band starting at 0 is checked first and matches every age, so no `age_adjustments` band is ever applied.

`compatibility` gates a coupled person's orientation against their cohabiting partner's sex, in both modes: an orientation is kept only if the partner's sex is listed for that orientation and the person's own sex. People without a partner are unaffected. If the compatible orientations all have zero probability, the person gets the first compatible orientation in `types` order. Sex is read as `male` (any value starting with "m") or `female`.

---

## `storage`

```yaml
storage:
  orientation_key: "sexual_orientation"
  status_key: "relationship_status"
```

`orientation_key` (default `sexual_orientation`) is the `person.properties` key for the assigned orientation. `status_key` (default `relationship_status`) is the key for the status: `{type: exclusive, consensual: true}` for a person in a cohabiting couple, else `{type: no_partner, consensual: true}`. Both keys must also be listed in `serialization_config.yaml` under `population.properties` to appear in the HDF5 output.
