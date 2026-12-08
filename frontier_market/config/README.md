# `frontier_market/config/`: configuration data

The YAML files here are the configuration the simulator reads. A dated entry is
resolved against the run's date.

| Path | What it holds | Read by |
| --- | --- | --- |
| `investor_types_comprehensive.yaml` | The eleven participant archetypes (capital, constraints, fee tiers, `trading_style`, `tier_preference`) and the roster presets that `ParticipantRegistry.build_roster` builds | `participants/registry.py` |
| `strategies.yaml` | Named, parameterized strategy definitions | `participants/behaviors/registry.py` |
| `market_data/fees.yaml` | The effective-dated fee and levy schedules | `frictions/fees.py` |
| `market_data/securities.yaml` | The listed securities and the index members | `core/data/securities_registry.py` |

`engine/loader.py::load_yaml(name)` loads `market_data/<name>.yaml` and caches it by
path; `clear_yaml_cache()` empties the cache, and `FME_SIM_CONFIG_PATH` or
`set_config_root()` points the loader at another folder (`get_config_root()` reports
the one in force). Only `fees.yaml` is read through the loader, so either setting
changes the fee schedule alone; the readers in the table open their files by path.

## Effective dating

Every dated file is resolved against the run's date, not today's, by the resolver
in `engine/`. This is what lets a 1985 run see 1985 fees and rules.

## Gotchas

- **`trading_style` is the archetype-to-behavior join key.** It maps into
  `participants/behaviors/registry.BEHAVIORS`; an unknown value raises
  `ValueError` when the participant is built. `macro` appears once in the YAML,
  on `foreign_investor`.
- **Two tier vocabularies exist and must not be merged.** `tier_preference` and
  `max_tier3_exposure` here use `TIER_1..TIER_3`, while
  `frictions.bid_ask_spread.LiquidityTier` uses `tier_1..tier_5`. A lookup across
  the two finds nothing, and every gate that read it would fall through.
