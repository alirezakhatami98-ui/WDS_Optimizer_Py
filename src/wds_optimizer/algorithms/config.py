"""Configuration objects, matching buildAlgorithmConfig.m."""

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class GAConfig:
    Pc: float = 0.8
    Pm: float = 0.03
    Selection: str = "roulette"   # "roulette" | "tournament"
    TournamentSize: int = 3


@dataclass
class PSOConfig:
    w: float = 0.7
    c1: float = 1.5
    c2: float = 1.5


@dataclass
class DEConfig:
    # Note on CR: pipe-sizing cost is separable (a sum over pipes) while the
    # hydraulic constraints couple them.  Low CR (few genes changed per
    # trial) suited this structure better than the textbook 0.9 in our
    # tests on two synthetic networks - tune it with a DE_CR sweep.
    F: float = 0.5                    # differential weight
    CR: float = 0.3                   # binomial crossover rate (see note)
    # "rand/1/bin" | "best/1/bin" | "current-to-best/1/bin"
    Strategy: str = "rand/1/bin"

@dataclass
class SADEConfig:
    Fmin: float = 0.1
    Fmax: float = 0.9
    CRmin: float = 0.1
    CRmax: float = 0.9
    UseConvergence: bool = True
    Tol: float = 1e-6
    # MATLAB safeguard: stop after this many generations without any
    # improvement in the current epoch. 0 disables it. The paper relies
    # purely on Cv < Tol; 300 matches the reference MATLAB implementation.
    StagnationMax: int = 300

@dataclass
class ParallelConfig:
    Enabled: bool = False
    NumWorkers: int = 2


@dataclass
class AlgorithmConfig:
    NS: int = 100
    MaxGen: int = 500
    Seed: Optional[int] = None
    Cache: Optional[dict] = None
    GA: GAConfig = field(default_factory=GAConfig)
    PSO: PSOConfig = field(default_factory=PSOConfig)
    DE: DEConfig = field(default_factory=DEConfig)
    SADE: SADEConfig = field(default_factory=SADEConfig)
    Parallel: ParallelConfig = field(default_factory=ParallelConfig)
    # API v2 parameter values are mirrored here under
    # extra[short_id][param_key], including built-in parameters with
    # maps_to fields. This is intentional: API v2 resolves explicit extra
    # values before falling back to the mapped typed field. Keeping both
    # representations synchronized prevents UI and sweep overrides from
    # being masked by stale values. Plugin parameters without maps_to also
    # use this mapping.
    extra: dict[str, dict] = field(default_factory=dict)
    # Global constraint-handling policy for this run.
    # Must be a key of optimization.policies.CONSTRAINT_POLICIES.
    # Every algorithm reads this and calls get_policy(constraint_policy)
    # to obtain the comparison function used for selection and
    # best-ever tracking.  Default matches the historical behaviour.
    constraint_policy: str = "deb_prefers"


def build_algorithm_config(NS: int, MaxGen: int) -> AlgorithmConfig:
    return AlgorithmConfig(NS=NS, MaxGen=MaxGen)


def set_algorithm_parameter(
    config: AlgorithmConfig,
    short_id: str,
    param_meta: dict,
    value: Any,
) -> None:
    """Apply one registry parameter to every config representation it uses.

    API v2 resolves explicit values from config.extra before consulting
    maps_to. Keep that value synchronized with the typed dataclass field
    so UI, sensitivity, and other configuration paths cannot disagree.
    """
    key = param_meta.get("key")
    if not isinstance(key, str) or not key:
        raise ValueError("Algorithm parameter metadata must contain a non-empty key")

    maps_to = param_meta.get("maps_to")
    if maps_to is None:
        family_values = config.extra.get(short_id)
        if family_values is None:
            family_values = {}
            config.extra[short_id] = family_values
        if not isinstance(family_values, dict):
            raise ValueError(
                f"Algorithm parameters for {short_id!r} must be a mapping"
            )
        family_values[key] = value
        return

    if isinstance(maps_to, str):
        parts = maps_to.split(".")
    else:
        try:
            parts = list(maps_to)
        except TypeError:
            parts = []

    if len(parts) != 2 or not all(isinstance(part, str) and part for part in parts):
        raise ValueError(
            f"Parameter {key!r} has invalid maps_to value {maps_to!r}; "
            "expected 'Family.Field'."
        )

    family, field_name = parts
    family_config = getattr(config, family, None)
    if family_config is None or not hasattr(family_config, field_name):
        raise ValueError(
            f"Parameter {key!r} maps to {family}.{field_name}, which does not "
            "exist on AlgorithmConfig."
        )

    family_values = config.extra.get(short_id)
    if family_values is not None and not isinstance(family_values, dict):
        raise ValueError(
            f"Algorithm parameters for {short_id!r} must be a mapping"
        )

    setattr(family_config, field_name, value)
    if family_values is None:
        family_values = {}
        config.extra[short_id] = family_values
    family_values[key] = value
