from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

# __file__ -> .../frontier_market/engine/loader.py
# parent.parent = frontier_market, use "config/market_data" subdirectory
_DEFAULT_ROOT = Path(__file__).resolve().parent.parent / "config" / "market_data"

# Environment variable to override default config path
# Set FME_SIM_CONFIG_PATH to use a custom config directory
_CONFIG_PATH_ENV_VAR = "FME_SIM_CONFIG_PATH"

# Module-level cache for YAML files to prevent repeated disk I/O
_YAML_CACHE: Dict[str, Any] = {}


# Programmatic override set by set_config_root (takes precedence over the
# environment variable).
_config_root_override: Optional[Path] = None


def get_config_root() -> Path:
    """The configuration root directory in force.

    Priority:
        1. The folder set by :func:`set_config_root`
        2. The FME_SIM_CONFIG_PATH environment variable (if set)
        3. Default path: frontier_market/config/market_data

    Returns:
        Path to the configuration directory
    """
    if _config_root_override is not None:
        return _config_root_override
    env_path = os.environ.get(_CONFIG_PATH_ENV_VAR)
    if env_path:
        return Path(env_path).resolve()
    return _DEFAULT_ROOT


def set_config_root(path: Optional[Path] = None) -> Path:
    """Programmatically set the configuration root directory.

    The setting holds for this process only: a worker process started with
    the ``spawn`` or ``forkserver`` method imports this module afresh and does
    not see it, while FME_SIM_CONFIG_PATH reaches every child process.

    Args:
        path: The configuration directory (a str or Path). None removes the
            setting, so FME_SIM_CONFIG_PATH or the default applies again.

    Returns:
        The configuration root now in force (:func:`get_config_root`)
    """
    global _config_root_override
    _config_root_override = Path(path).resolve() if path else None
    return get_config_root()


def load_yaml(name: str, config_dir: Optional[Path] = None) -> Any:
    """Load a YAML file by stem from the config directory.

    Uses module-level caching to prevent repeated disk I/O when
    creating multiple FeeEngine or other instances.

    Args:
        name: The stem of the YAML file (without .yaml extension)
        config_dir: Optional override for the config directory

    Returns:
        Parsed YAML content as dict or list

    Example:
        load_yaml("fees") -> dict/list from fees.yaml
        load_yaml("fees", Path("/custom/config")) -> from custom path
    """
    root = config_dir if config_dir else get_config_root()
    path = root / f"{name}.yaml"

    # Use path as cache key to handle different config directories
    cache_key = str(path)

    if cache_key in _YAML_CACHE:
        return _YAML_CACHE[cache_key]

    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    _YAML_CACHE[cache_key] = data
    return data


def clear_yaml_cache() -> None:
    """Clear the YAML configuration cache.

    Call this if configuration files have changed and need to be reloaded.
    """
    _YAML_CACHE.clear()
