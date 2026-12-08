"""
Participant Kits
================

Detailed, per-participant behavior sub-packages. Unlike the lightweight
``behaviors/`` modules (one shared stateless instance per style), a kit is a
genuinely detailed, stateful behavior with its own internal structure, and is
instantiated per participant (registered as a class factory in the behavior
registry).

Currently the market maker is the only archetype deep enough to warrant a kit
(liquidity provision shapes the microstructure RL agents trade against); the
other archetypes stay lightweight by design.
"""
