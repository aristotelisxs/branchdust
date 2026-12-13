"""BranchDust rules. Each module exposes one rule; they are auto-registered.

Adding a rule = drop a module in this package with a ``find_*`` function
returning ``List[Finding]`` and appending it to ``RULES`` below.  No other
code changes are required.
"""

from __future__ import annotations

from . import (
    ci_step,
    code,
    env_var,
    flag,
)

__all__ = ["RULES"]

# Each rule is a callable: (Project) -> List[Finding].
RULES = [
    code.find_dead_code,
    ci_step.find_dead_ci_steps,
    env_var.find_dead_env_vars,
    flag.find_dead_flags,
]
