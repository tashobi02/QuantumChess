"""Engine-backed legal action enumeration for quantum controllers."""

from __future__ import annotations

import time
from typing import Optional

from backend.ai.models import ActionKind, BotAction
from backend.quantum import QuantumChessEngine, RandomBernoulliSampler
from backend.quantum.constants import EPSILON
from backend.state import Color, Position


def _position_key(position: Optional[Position]) -> tuple[int, int]:
    if position is None:
        return (-1, -1)
    return (position.row, position.col)


def action_sort_key(action: BotAction) -> tuple[str, str, int, int, int, int, int, int]:
    """Stable sort key used to keep controller decisions deterministic."""
    return (
        action.piece_id,
        action.action_kind.value,
        action.source.row,
        action.source.col,
        action.target.row,
        action.target.col,
        *_position_key(action.secondary),
    )


def _probe_engine_for_color(engine: QuantumChessEngine, color: Color) -> QuantumChessEngine:
    if engine.board.turn == color:
        return engine
    probe = QuantumChessEngine(
        board=engine.board.copy(),
        sampler=RandomBernoulliSampler(seed=0),
        _record_history=False,
    )
    probe.board.turn = color
    return probe


def enumerate_legal_actions(
    engine: QuantumChessEngine,
    *,
    color: Optional[Color] = None,
    deadline_at_monotonic: Optional[float] = None,
    max_actions: Optional[int] = None,
) -> list[BotAction]:
    """Enumerate every currently legal regular, split, and merge action."""
    target_color = color or engine.board.turn
    probe_engine = _probe_engine_for_color(engine, target_color)
    actions: list[BotAction] = []
    split_keys: set[tuple[str, str, str]] = set()
    merge_keys: set[tuple[str, str, str, str]] = set()

    def _stop_requested() -> bool:
        if max_actions is not None and len(actions) >= max_actions:
            return True
        if deadline_at_monotonic is not None and time.perf_counter() >= deadline_at_monotonic:
            return True
        return False

    with probe_engine.board.occupancy_index():
        for piece in probe_engine.board.pieces.values():
            if _stop_requested():
                break
            if piece.color != target_color or piece.is_eliminated():
                continue

            for source, probability in piece.branches.items():
                if _stop_requested():
                    break
                if probability <= EPSILON:
                    continue

                regular_targets = probe_engine.legal_regular_targets(piece.piece_id, source)
                for target in regular_targets["moves"]:
                    if _stop_requested():
                        break
                    actions.append(
                        BotAction(
                            action_kind=ActionKind.REGULAR,
                            piece_id=piece.piece_id,
                            source=source,
                            target=target,
                            is_capture=False,
                        )
                    )
                for target in regular_targets["captures"]:
                    if _stop_requested():
                        break
                    actions.append(
                        BotAction(
                            action_kind=ActionKind.REGULAR,
                            piece_id=piece.piece_id,
                            source=source,
                            target=target,
                            is_capture=True,
                        )
                    )

                first_targets = probe_engine.legal_split_targets(piece.piece_id, source)
                for first_target in first_targets:
                    if _stop_requested():
                        break
                    second_targets = probe_engine.legal_split_second_targets(
                        piece.piece_id,
                        source,
                        first_target,
                        first_targets=first_targets,
                    )
                    for second_target in second_targets:
                        if _stop_requested():
                            break
                        pair = sorted(
                            [first_target.to_algebraic(), second_target.to_algebraic()]
                        )
                        dedupe_key = (piece.piece_id, source.to_algebraic(), "|".join(pair))
                        if dedupe_key in split_keys:
                            continue
                        split_keys.add(dedupe_key)
                        # Store targets in canonical (alphabetical) order so that
                        # BotAction equality never depends on which target the engine
                        # happened to enumerate first.  The UI must use the same
                        # order when constructing split actions — see _handle_split_click.
                        actions.append(
                            BotAction(
                                action_kind=ActionKind.SPLIT,
                                piece_id=piece.piece_id,
                                source=source,
                                target=Position.from_algebraic(pair[0]),
                                secondary=Position.from_algebraic(pair[1]),
                            )
                        )

                second_sources = probe_engine.legal_merge_second_sources(piece.piece_id, source)
                for second_source in second_sources:
                    if _stop_requested():
                        break
                    ordered_sources = sorted(
                        [source.to_algebraic(), second_source.to_algebraic()]
                    )
                    merge_targets = probe_engine.legal_merge_targets(
                        piece.piece_id,
                        source,
                        second_source,
                    )
                    for target in merge_targets:
                        if _stop_requested():
                            break
                        dedupe_key = (
                            piece.piece_id,
                            ordered_sources[0],
                            ordered_sources[1],
                            target.to_algebraic(),
                        )
                        if dedupe_key in merge_keys:
                            continue
                        merge_keys.add(dedupe_key)
                        actions.append(
                            BotAction(
                                action_kind=ActionKind.MERGE,
                                piece_id=piece.piece_id,
                                source=Position.from_algebraic(ordered_sources[0]),
                                target=target,
                                secondary=Position.from_algebraic(ordered_sources[1]),
                            )
                        )

                if _stop_requested():
                    break

    actions.sort(key=action_sort_key)
    if max_actions is not None and len(actions) > max_actions:
        return actions[:max_actions]
    return actions


def is_legal_action(engine: QuantumChessEngine, action: BotAction) -> bool:
    """Return True if action is currently legal for the active player.

    Single authoritative legality predicate shared by UI, AI, and simulation.
    Callers that already hold the full legal-action list should check
    ``action in legal_actions`` directly to avoid the cost of re-enumerating.
    """
    return action in enumerate_legal_actions(engine, color=engine.board.turn)


def apply_action(engine: QuantumChessEngine, action: BotAction):
    """Apply one enumerated action through the engine's public APIs."""
    if action.action_kind == ActionKind.REGULAR:
        return engine.apply_regular_action(action.piece_id, action.source, action.target)
    if action.action_kind == ActionKind.SPLIT and action.secondary is not None:
        return engine.split_move(
            action.piece_id,
            action.source,
            action.target,
            action.secondary,
        )
    if action.action_kind == ActionKind.MERGE and action.secondary is not None:
        return engine.merge_move(
            action.piece_id,
            action.source,
            action.secondary,
            action.target,
        )
    raise ValueError(f"Incomplete action payload: {action}")
