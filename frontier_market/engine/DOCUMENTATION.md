# frontier_market/engine — Execution Layer

The `engine/` package provides the layer between the YAML configuration and the
simulator: it loads configuration files and resolves effective-dated entries.

`engine/` contains three modules: `__init__.py`, `loader.py` and `resolver.py`, and
imports nothing from the package's other subpackages. Trading sessions are modeled
in `core/regulatory/trading_sessions.py` (`TradingSessionRules`, which the order
book uses) and, for the synthetic intraday tape, in `synthetic/intraday/sessions.py`.
The fee engine (`frictions/fees.py`) reads its schedules through this layer; it and
the spread model are documented in `frictions/README.md`.

## Modules

### loader.py — YAML Configuration Loader

| Function | Purpose |
|----------|---------|
| `load_yaml(name)` | Load `<root>/<name>.yaml`, cached by path |
| `clear_yaml_cache()` | Empty the cache, so edited files are read again |
| `get_config_root()` | The root in force: the folder `set_config_root()` set, else `FME_SIM_CONFIG_PATH`, else `config/market_data/` |
| `set_config_root(path)` | Set the root for this process (`None` removes the setting); returns the root in force |

`set_config_root` holds for the calling process only: a worker started with the
`spawn` or `forkserver` method does not see it, while `FME_SIM_CONFIG_PATH` reaches
every child process. Only `fees.yaml` is read through the loader (by `FeeEngine`), so a
custom root changes the fee schedule and nothing else. The other configuration files
are read from the package's own `config/` folder unless their reader is given a path
(`ParticipantRegistry(config_path=...)`, `FrictionRegistry(config_path=...)`,
`SecuritiesRegistry(yaml_path=...)`, `load_strategy_specs(path)`).

### resolver.py — Effective-Date Resolution

| Function | Purpose |
|----------|---------|
| `resolve_effective_item(items, date)` | Pick the latest active rule for a given date |
| `is_active(item, date)` | Check if a rule is active (handles `projected` status) |

Used by `FeeEngine` (`frictions/fees.py`) to resolve which fee schedule applies to a
trade date.

## Dependencies

- PyYAML, and `config/market_data/fees.yaml`: the fee and levy schedules the loader
  reads
