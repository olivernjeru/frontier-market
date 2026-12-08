# `core/data/` — reference data

| Module | Types | What it does |
| --- | --- | --- |
| `securities_registry.py` | `SecuritiesRegistry` | The listed universe from `config/market_data/securities.yaml`: each security's listing, segment and reference price, looked up by ticker or by segment |

There is no loader for external market data: the simulator's prices come from
`synthetic/`, which generates, saves and loads them itself
(`synthetic.persistence`). Dated rules, such as the fee and levy schedules, are
resolved against the run's date by `engine/resolver.py`; see `config/README.md`
and `engine/DOCUMENTATION.md`.
