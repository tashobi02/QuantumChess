"""Equivalence and safety tests for QuantumBoard.occupancy_index and legal action listing."""

from __future__ import annotations

from contextlib import contextmanager
import copy
from dataclasses import fields, replace
import pickle
import random
import sys
from pathlib import Path
from typing import Iterator

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.ai.actions import apply_action, enumerate_legal_actions
from backend.ai.models import ActionKind
from backend.quantum.board import QuantumBoard
from backend.quantum.engine import QuantumChessEngine
from backend.replay_state import deserialize_quantum_board, serialize_quantum_board
from backend.state import Color, PieceType, Position


def _empty_board(turn: Color = Color.WHITE) -> QuantumBoard:
    board = QuantumBoard()
    board.pieces = {}
    board.turn = turn
    board.move_number = 1
    board.move_log = []
    board.entanglement_rules = []
    board.en_passant.clear()
    board.winner = None
    return board


def _reference_enumerate_legal_actions(
    engine: QuantumChessEngine,
    monkeypatch: pytest.MonkeyPatch,
    *,
    color: Color | None = None,
    max_actions: int | None = None,
):
    """Index-free reference that disables occupancy_index and first_targets reuse."""

    @contextmanager
    def _noop_occupancy_index(self: QuantumBoard) -> Iterator[None]:
        yield

    original_second_targets = QuantumChessEngine.legal_split_second_targets

    def _unhinted_second_targets(
        self: QuantumChessEngine,
        piece_id: str,
        source: Position,
        first_target: Position,
        *,
        first_targets=None,
    ):
        return original_second_targets(self, piece_id, source, first_target)

    assert engine.board._occupancy_index is None
    with monkeypatch.context() as mp:
        mp.setattr(QuantumBoard, "occupancy_index", _noop_occupancy_index)
        mp.setattr(
            QuantumChessEngine,
            "legal_split_second_targets",
            _unhinted_second_targets,
        )
        return enumerate_legal_actions(engine, color=color, max_actions=max_actions)


def test_occupancy_index_field_metadata_repr_and_equality() -> None:
    index_fields = [f for f in fields(QuantumBoard) if f.name == "_occupancy_index"]
    assert len(index_fields) == 1
    index_field = index_fields[0]
    assert index_field.default is None
    assert index_field.init is False
    assert index_field.repr is False
    assert index_field.compare is False

    board_a = QuantumBoard()
    board_b = QuantumBoard()
    repr_outside = repr(board_a)
    assert "_occupancy_index" not in repr_outside
    assert board_a == board_b

    with board_a.occupancy_index():
        assert board_a._occupancy_index is not None
        assert repr(board_a) == repr_outside
        assert board_a == board_b

    assert board_a._occupancy_index is None
    assert repr(board_a) == repr_outside
    assert board_a == board_b


def test_occupancy_index_lifecycle_ordering_nesting_and_exceptions() -> None:
    board = _empty_board(turn=Color.WHITE)
    e4 = Position.from_algebraic("e4")
    c4 = Position.from_algebraic("c4")
    e5 = Position.from_algebraic("e5")
    a1 = Position.from_algebraic("a1")

    # Add pieces in a deliberate insertion order, including overlapping branches on e4.
    p1 = board.add_piece(
        PieceType.KNIGHT,
        Color.WHITE,
        e4,
        branches={e4: 0.5, c4: 0.5},
    )
    p2 = board.add_piece(
        PieceType.BISHOP,
        Color.BLACK,
        e4,
        branches={e4: 0.25, e5: 0.75, a1: 0.0},
    )
    eliminated = board.add_piece(PieceType.PAWN, Color.WHITE, a1, branches={})
    assert eliminated.is_eliminated()

    plain_by_square = {
        Position(r, c): board.pieces_at(Position(r, c))
        for r in range(8)
        for c in range(8)
    }
    assert plain_by_square[e4] == [(p1, 0.5), (p2, 0.25)]
    assert plain_by_square[a1] == []

    assert board._occupancy_index is None
    with board.occupancy_index():
        assert board._occupancy_index is not None
        for sq, expected in plain_by_square.items():
            actual = board.pieces_at(sq)
            assert actual == expected
            assert [piece for piece, _ in actual] == [piece for piece, _ in expected]

        # Mutating the returned list must not corrupt the cached index.
        mutated = board.pieces_at(e4)
        mutated.clear()
        assert board.pieces_at(e4) == [(p1, 0.5), (p2, 0.25)]

        # Nested use keeps the outer index active after the inner block exits.
        with board.occupancy_index():
            assert board._occupancy_index is not None
            assert board.pieces_at(e4) == [(p1, 0.5), (p2, 0.25)]
        assert board._occupancy_index is not None
        assert board.pieces_at(e4) == [(p1, 0.5), (p2, 0.25)]

        # Caught exception in a nested context restores outer index rather than None.
        with pytest.raises(RuntimeError, match="inner boom"):
            with board.occupancy_index():
                raise RuntimeError("inner boom")
        assert board._occupancy_index is not None
        assert board.pieces_at(e4) == [(p1, 0.5), (p2, 0.25)]

    assert board._occupancy_index is None

    # Uncaught exception in outer context restores None.
    with pytest.raises(ValueError, match="outer boom"):
        with board.occupancy_index():
            assert board._occupancy_index is not None
            raise ValueError("outer boom")
    assert board._occupancy_index is None


def test_occupancy_index_not_carried_by_copy_deepcopy_pickle_or_serialization() -> None:
    board = QuantumBoard()
    engine = QuantumChessEngine(board=board, seed=7)
    knight = engine.preferred_piece_on_square(Position.from_algebraic("g1"))
    assert knight is not None
    outcome = engine.split_move(
        knight.piece_id,
        Position.from_algebraic("g1"),
        Position.from_algebraic("f3"),
        Position.from_algebraic("h3"),
    )
    assert outcome.success

    serialized_outside = serialize_quantum_board(board)
    f3 = Position.from_algebraic("f3")

    with board.occupancy_index():
        assert board._occupancy_index is not None

        cloned = board.copy()
        assert cloned._occupancy_index is None
        assert board._occupancy_index is not None
        assert cloned == board
        cloned.remove_piece(knight.piece_id)
        assert cloned.pieces_at(f3) == []
        assert len(board.pieces_at(f3)) == 1

        deep = copy.deepcopy(board)
        assert deep._occupancy_index is None
        assert deep == board
        deep.remove_piece(knight.piece_id)
        assert deep.pieces_at(f3) == []

        shallow = copy.copy(board)
        assert shallow._occupancy_index is None

        replaced = replace(board, turn=Color.BLACK)
        assert replaced._occupancy_index is None

        unpickled = pickle.loads(pickle.dumps(board))
        assert unpickled._occupancy_index is None
        assert unpickled == board

        serialized_inside = serialize_quantum_board(board)
        assert serialized_inside == serialized_outside
        assert "_occupancy_index" not in serialized_inside
        restored = deserialize_quantum_board(serialized_inside)
        assert restored._occupancy_index is None

    assert board._occupancy_index is None

    # Copying an empty board inside occupancy_index must stay empty and unindexed.
    empty = _empty_board(turn=Color.WHITE)
    with empty.occupancy_index():
        empty_clone = empty.copy()
        assert empty_clone.pieces == {}
        assert empty_clone._occupancy_index is None
    assert empty._occupancy_index is None


def test_legal_split_second_targets_accepts_keyword_only_first_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Build a position with normal splits, pass-through splits, and dual king split-castling.
    board = _empty_board(turn=Color.WHITE)
    king = board.add_piece(PieceType.KING, Color.WHITE, Position.from_algebraic("e1"))
    board.add_piece(PieceType.ROOK, Color.WHITE, Position.from_algebraic("a1"))
    board.add_piece(PieceType.ROOK, Color.WHITE, Position.from_algebraic("h1"))
    rook = board.add_piece(PieceType.ROOK, Color.WHITE, Position.from_algebraic("d1"))
    board.add_piece(
        PieceType.PAWN,
        Color.WHITE,
        Position.from_algebraic("d3"),
        branches={
            Position.from_algebraic("d3"): 0.5,
            Position.from_algebraic("e3"): 0.5,
        },
        has_moved=True,
    )
    board.add_piece(PieceType.KING, Color.BLACK, Position.from_algebraic("e8"))
    engine = QuantumChessEngine(board=board, seed=11)

    for piece_obj, src in (
        (king, Position.from_algebraic("e1")),
        (rook, Position.from_algebraic("d1")),
    ):
        first_targets = engine.legal_split_targets(piece_obj.piece_id, src)
        assert first_targets

        # Must be keyword-only.
        with pytest.raises(TypeError):
            engine.legal_split_second_targets(  # type: ignore[misc]
                piece_obj.piece_id,
                src,
                first_targets[0],
                first_targets,
            )

        for first_target in first_targets:
            expected = engine.legal_split_second_targets(piece_obj.piece_id, src, first_target)
            with monkeypatch.context() as mp:
                def _forbid_recompute(*args, **kwargs):
                    raise AssertionError("legal_split_targets should not be recomputed")

                mp.setattr(engine, "legal_split_targets", _forbid_recompute)
                actual = engine.legal_split_second_targets(
                    piece_obj.piece_id,
                    src,
                    first_target,
                    first_targets=first_targets,
                )
            assert actual == expected

        # Explicit empty sequence must not fall back to recomputing legal_split_targets.
        with monkeypatch.context() as mp:
            def _forbid_recompute(*args, **kwargs):
                raise AssertionError("legal_split_targets should not be called for empty first_targets")

            mp.setattr(engine, "legal_split_targets", _forbid_recompute)
            assert (
                engine.legal_split_second_targets(
                    piece_obj.piece_id,
                    src,
                    first_targets[0],
                    first_targets=[],
                )
                == []
            )


def test_enumerate_legal_actions_equivalence_special_positions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    positions: list[QuantumChessEngine] = []

    # 1. Start position
    positions.append(QuantumChessEngine(seed=3))

    # 2. Midgame position from W2.1 benchmark
    midgame = QuantumChessEngine(seed=3)
    for label in (
        "regular:e2->e4",
        "regular:e7->e5",
        "split:g1->f3|h3",
        "split:g8->f6|h6",
        "regular:f1->c4",
        "split:b8->a6|c6",
        "split:b1->a3|c3",
        "regular:d7->d6",
        "regular:d2->d3",
        "split:c8->e6|g4",
    ):
        legal = enumerate_legal_actions(midgame)
        match = [a for a in legal if a.short_label() == label]
        assert len(match) == 1
        assert apply_action(midgame, match[0]).success
    positions.append(midgame)

    # 3. Dual castling + pass-through + overlapping square + merge-ready position
    board = _empty_board(turn=Color.WHITE)
    board.add_piece(PieceType.KING, Color.WHITE, Position.from_algebraic("e1"))
    board.add_piece(PieceType.ROOK, Color.WHITE, Position.from_algebraic("a1"))
    board.add_piece(PieceType.ROOK, Color.WHITE, Position.from_algebraic("h1"))
    board.add_piece(
        PieceType.QUEEN,
        Color.WHITE,
        Position.from_algebraic("d2"),
        branches={
            Position.from_algebraic("d2"): 0.5,
            Position.from_algebraic("f2"): 0.5,
        },
        has_moved=True,
    )
    board.add_piece(
        PieceType.KNIGHT,
        Color.BLACK,
        Position.from_algebraic("d5"),
        branches={
            Position.from_algebraic("d5"): 0.5,
            Position.from_algebraic("f4"): 0.5,
        },
        has_moved=True,
    )
    board.add_piece(
        PieceType.BISHOP,
        Color.WHITE,
        Position.from_algebraic("d5"),
        branches={
            Position.from_algebraic("d5"): 0.5,
            Position.from_algebraic("c4"): 0.5,
        },
        has_moved=True,
    )
    board.add_piece(PieceType.KING, Color.BLACK, Position.from_algebraic("e8"))
    positions.append(QuantumChessEngine(board=board, seed=5))

    # 4. En passant position
    ep_engine = QuantumChessEngine(seed=9)
    for label in (
        "regular:e2->e4",
        "regular:a7->a6",
        "regular:e4->e5",
        "regular:d7->d5",
    ):
        legal = enumerate_legal_actions(ep_engine)
        match = [a for a in legal if a.short_label() == label]
        assert len(match) == 1
        assert apply_action(ep_engine, match[0]).success
    positions.append(ep_engine)

    # Verify optimized enumeration actually activates occupancy_index and passes first_targets.
    entered = 0
    passed_first_targets = 0
    original_cm = QuantumBoard.occupancy_index
    original_second_targets = QuantumChessEngine.legal_split_second_targets

    @contextmanager
    def _spy_cm(self: QuantumBoard) -> Iterator[None]:
        nonlocal entered
        entered += 1
        with original_cm(self):
            assert self._occupancy_index is not None
            yield

    def _spy_second_targets(
        self: QuantumChessEngine,
        piece_id: str,
        source: Position,
        first_target: Position,
        *,
        first_targets=None,
    ):
        nonlocal passed_first_targets
        if first_targets is not None:
            passed_first_targets += 1
        return original_second_targets(
            self,
            piece_id,
            source,
            first_target,
            first_targets=first_targets,
        )

    with monkeypatch.context() as mp:
        mp.setattr(QuantumBoard, "occupancy_index", _spy_cm)
        mp.setattr(QuantumChessEngine, "legal_split_second_targets", _spy_second_targets)
        enumerate_legal_actions(positions[0], color=Color.WHITE)
    assert entered >= 1
    assert passed_first_targets >= 1

    # Calling enumerate_legal_actions inside an outer occupancy_index preserves outer state
    # for both the active color (same board) and the opposite color (cloned probe board).
    expected_midgame = {
        color: _reference_enumerate_legal_actions(positions[1], monkeypatch, color=color)
        for color in (Color.WHITE, Color.BLACK)
    }
    with positions[1].board.occupancy_index():
        for color in (Color.WHITE, Color.BLACK):
            nested_actions = enumerate_legal_actions(positions[1], color=color)
            assert positions[1].board._occupancy_index is not None
            assert nested_actions == expected_midgame[color]
    assert positions[1].board._occupancy_index is None

    for eng in positions:
        for color in (Color.WHITE, Color.BLACK):
            actual = enumerate_legal_actions(eng, color=color)
            assert eng.board._occupancy_index is None
            expected = _reference_enumerate_legal_actions(eng, monkeypatch, color=color)
            assert actual == expected

            actual_capped = enumerate_legal_actions(eng, color=color, max_actions=15)
            expected_capped = _reference_enumerate_legal_actions(
                eng, monkeypatch, color=color, max_actions=15
            )
            assert actual_capped == expected_capped


def test_enumerate_legal_actions_equivalence_fuzzed_positions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Compare full action lists and order on >=150 seeded random positions for both colors."""
    seeds = (101, 202, 303, 404, 505)
    positions_checked = 0
    splits_played = 0
    merges_played = 0
    captures_played = 0
    pass_through_moves = 0

    for seed in seeds:
        rng = random.Random(seed)
        engine = QuantumChessEngine(seed=seed, _record_history=False)

        for _ in range(40):
            if engine.board.winner is not None:
                break

            actions_by_color = {}
            for color in (Color.WHITE, Color.BLACK):
                actual = enumerate_legal_actions(engine, color=color)
                assert engine.board._occupancy_index is None
                expected = _reference_enumerate_legal_actions(engine, monkeypatch, color=color)
                assert actual == expected
                actions_by_color[color] = actual

            positions_checked += 1
            legal = actions_by_color[engine.board.turn]
            if not legal:
                break

            splits = [a for a in legal if a.action_kind == ActionKind.SPLIT]
            merges = [a for a in legal if a.action_kind == ActionKind.MERGE]
            captures = [a for a in legal if a.is_capture]
            regulars = [a for a in legal if a.action_kind == ActionKind.REGULAR and not a.is_capture]

            r = rng.random()
            if merges and r < 0.25:
                chosen = rng.choice(merges)
            elif splits and r < 0.60:
                chosen = rng.choice(splits)
            elif captures and r < 0.85:
                chosen = rng.choice(captures)
            elif regulars:
                chosen = rng.choice(regulars)
            else:
                chosen = rng.choice(legal)

            outcome = apply_action(engine, chosen)
            assert outcome.success, f"seed={seed} action={chosen} failed: {outcome.message}"

            if chosen.action_kind == ActionKind.SPLIT:
                splits_played += 1
            elif chosen.action_kind == ActionKind.MERGE:
                merges_played += 1
            if chosen.is_capture:
                captures_played += 1
            if any(
                "pass-through" in ev.lower() or "split path" in ev.lower()
                for ev in outcome.events
            ):
                pass_through_moves += 1

    assert positions_checked >= 150
    assert splits_played > 0
    assert merges_played > 0
    assert captures_played > 0
    assert pass_through_moves > 0
