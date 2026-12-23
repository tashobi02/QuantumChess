"""Exact Bernoulli outcome enumeration shared by quantum lookahead controllers."""

from __future__ import annotations

import time
from typing import Optional

from backend.ai.actions import apply_action
from backend.ai.models import BotAction
from backend.quantum.engine import QuantumChessEngine

_PROB_EPS = 1e-12


class _BranchNeeded(RuntimeError):
    """Raised by the sampler to request branching on one Bernoulli outcome."""

    def __init__(self, probability: float) -> None:
        super().__init__("Bernoulli branch required")
        self.probability = max(0.0, min(1.0, probability))


class _PrefixOutcomeSampler:
    """Replays one Bernoulli decision prefix, then asks the caller to branch."""

    def __init__(self, prefix: tuple[bool, ...], *, prob_eps: float = _PROB_EPS) -> None:
        self._prefix = prefix
        self._index = 0
        self._prob_eps = prob_eps

    def bernoulli(self, probability: float) -> bool:
        # Short-circuit deterministic trials before consuming the prefix so classical
        # captures resolve in one clone without changing stochastic replay order.
        if probability <= self._prob_eps:
            return False
        if probability >= 1.0 - self._prob_eps:
            return True
        if self._index < len(self._prefix):
            value = self._prefix[self._index]
            self._index += 1
            return value
        raise _BranchNeeded(probability)


def exact_action_outcomes(
    engine: QuantumChessEngine,
    action: BotAction,
    *,
    deadline_at_monotonic: Optional[float] = None,
    prob_eps: float = _PROB_EPS,
) -> Optional[list[tuple[float, QuantumChessEngine]]]:
    """Enumerate every reachable ``(probability, engine)`` outcome of one action.

    Returns ``None`` if ``deadline_at_monotonic`` expires before every branch
    finishes, or ``[]`` if the action yields no successful outcomes.
    """
    pending: list[tuple[tuple[bool, ...], float]] = [((), 1.0)]
    outcomes: list[tuple[float, QuantumChessEngine]] = []

    while pending:
        if deadline_at_monotonic is not None and time.perf_counter() >= deadline_at_monotonic:
            return None

        decision_prefix, prefix_probability = pending.pop()
        if prefix_probability <= prob_eps:
            continue

        probe_engine = engine.clone_for_simulation(
            _PrefixOutcomeSampler(decision_prefix, prob_eps=prob_eps)
        )
        try:
            outcome = apply_action(probe_engine, action)
        except _BranchNeeded as branch:
            present_probability = branch.probability
            absent_probability = 1.0 - present_probability
            if present_probability > prob_eps:
                pending.append(
                    (decision_prefix + (True,), prefix_probability * present_probability)
                )
            if absent_probability > prob_eps:
                pending.append(
                    (decision_prefix + (False,), prefix_probability * absent_probability)
                )
            continue

        if not outcome.success:
            continue

        outcomes.append((prefix_probability, probe_engine))

    if not outcomes:
        return []

    total_probability = sum(probability for probability, _ in outcomes)
    if total_probability <= prob_eps:
        return []
    if abs(total_probability - 1.0) > prob_eps:
        return [
            (probability / total_probability, state)
            for probability, state in outcomes
        ]
    return outcomes
