"""Configuration data for the FME simulator.

The YAML files here drive behavior. ``engine.loader.load_yaml`` reads them by
name from ``market_data/``:

- ``market_data/fees.yaml``: the effective-dated fee and levy schedule
  (``frictions.fees.FeeEngine``);
- ``market_data/securities.yaml``: the listed securities and index members
  (``core.data.securities_registry``).

Other code reads two files in this folder directly:

- ``investor_types_comprehensive.yaml``: the participant archetypes and their
  parameters (``participants.registry``);
- ``strategies.yaml``: the strategy specifications
  (``participants.behaviors.registry``).
"""
