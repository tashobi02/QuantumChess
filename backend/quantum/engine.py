"""Rule-complete quantum move engine based on QUANTUM_RULES.md."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Protocol, Sequence, Set, Tuple

from backend.quantum.board import QuantumBoard
from backend.quantum.constants import EPSILON, KING_MIN_SPLIT_RESULT, MIN_BRANCH_PROBABILITY
from backend.quantum.entanglement import EntanglementManager
from backend.quantum.exceptions import QuantumRuleError
from backend.quantum.geometry import (
    is_castling_geometry,
    is_sliding_piece,
    is_valid_geometry,
    rook_castling_squares,
    squares_between,
)
from backend.quantum.invariants import (
    check_new_branch_probabilities,
    remove_branch_and_normalize,
    validate_piece,
)
from backend.quantum.models import EntanglementRule, MoveOutcome, QuantumPiece
from backend.state import Color, PieceType, Position


def _opponent(color: Color) -> Color:
    return Color.BLACK if color == Color.WHITE else Color.WHITE


class BernoulliSampler(Protocol):
    """Protocol for deterministic or random Bernoulli sampling."""

    def bernoulli(self, probability: float) -> bool:
        ...


@dataclass
class RandomBernoulliSampler:
    """Default sampler used by runtime gameplay."""

    seed: Optional[int] = None

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def bernoulli(self, probability: float) -> bool:
        p = max(0.0, min(1.0, probability))
        return self._rng.random() < p


class QuantumChessEngine:
    """Quantum rule engine with explicit operations for all move categories."""

    def __init__(
        self,
        board: Optional[QuantumBoard] = None,
        *,
        sampler: Optional[BernoulliSampler] = None,
        seed: Optional[int] = None,
        _record_history: bool = True,
    ) -> None:
        self.board = board if board is not None else QuantumBoard()
        self.sampler = sampler if sampler is not None else RandomBernoulliSampler(seed=seed)
        self.entanglement = EntanglementManager(self.board)
        self._history: List[QuantumBoard] = []
        self._record_history = _record_history
        self.validate_state()

    def clone_for_simulation(self, sampler: "BernoulliSampler") -> "QuantumChessEngine":
        """Return a fully isolated deep-copy of this engine for lookahead use.

        The clone owns its own board (deep-copied), its own entanglement manager,
        and has history recording disabled — probe engines are never undone so
        tracking history would only waste memory.
        """
        return QuantumChessEngine(
            board=self.board.copy(),
            sampler=sampler,
            _record_history=False,
        )

    # ---------------------------------------------------------------------
    # Public query helpers
    # ---------------------------------------------------------------------
    def validate_state(self) -> None:
        """Validate conservation and minimum-probability constraints for all pieces."""
        for piece in self.board.pieces.values():
            validate_piece(piece)

    def king_existence_probability(self, color: Color) -> float:
        """Return the total existence probability of all kings of one color."""
        probability = 0.0
        for piece in self.board.pieces.values():
            if piece.piece_type == PieceType.KING and piece.color == color:
                probability += piece.existence_probability()
        return probability

    def can_undo(self) -> bool:
        """Return True when at least one committed move can be undone."""
        return bool(self._history)

    def undo_move(self) -> bool:
        """Revert one committed move.

        Does nothing (returns False) on simulation engines created with
        ``_record_history=False`` (e.g. via ``clone_for_simulation``), because
        they keep no history snapshots.
        """
        if not self._history:
            return False
        self.board = self._history.pop()
        self.entanglement = EntanglementManager(self.board)
        return True

    def pieces_at(self, square: Position) -> List[Tuple[QuantumPiece, float]]:
        """Proxy to board occupancy query."""
        return self.board.pieces_at(square)

    def preferred_piece_on_square(self, square: Position, *, color: Optional[Color] = None) -> Optional[QuantumPiece]:
        """Return the highest-probability piece branch on a square."""
        candidates = [
            (piece, probability)
            for piece, probability in self.board.pieces_at(square)
            if color is None or piece.color == color
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda item: (item[1], item[0].piece_id), reverse=True)
        return candidates[0][0]

    def preferred_defender_id(self, attacker_color: Color, target: Position) -> Optional[str]:
        """Pick one defender branch deterministically for capture calls."""
        defenders = [
            (piece, probability)
            for piece, probability in self.board.pieces_at(target)
            if piece.color != attacker_color and probability > EPSILON
        ]
        if not defenders:
            return None
        defenders.sort(key=lambda item: (item[1], item[0].piece_id), reverse=True)
        return defenders[0][0].piece_id

    def legal_regular_targets(self, piece_id: str, source: Position) -> Dict[str, List[Position]]:
        """Return legal target squares for one regular-mode action.

        Keys:
            - `moves`: classical move/castle destinations.
            - `captures`: capture attempt destinations (including en passant target).
        """
        piece = self.board.get_piece(piece_id)
        if (
            piece is None
            or piece.color != self.board.turn
            or piece.probability_at(source) <= EPSILON
            or self.board.winner is not None
        ):
            return {"moves": [], "captures": []}

        moves: List[Position] = []
        captures: List[Position] = []
        for target in self._iter_squares():
            if target == source:
                continue
            if self._regular_capture_precheck(piece, source, target):
                captures.append(target)
                continue
            if self._regular_classical_precheck(piece, source, target):
                moves.append(target)
        return {"moves": moves, "captures": captures}

    def legal_split_targets(self, piece_id: str, source: Position) -> List[Position]:
        """Return candidate split destinations for one source branch."""
        piece = self.board.get_piece(piece_id)
        if (
            piece is None
            or piece.color != self.board.turn
            or piece.probability_at(source) <= EPSILON
            or self.board.winner is not None
        ):
            return []

        source_probability = piece.probability_at(source)
        if source_probability < 0.25 - EPSILON:
            return []
        if piece.piece_type == PieceType.KING and source_probability < 0.5 - EPSILON:
            return []

        targets: List[Position] = []
        for target in self._iter_squares():
            if target == source:
                continue
            if self.board.occupied(target):
                continue

            if piece.piece_type == PieceType.KING and is_castling_geometry(piece, source, target):
                if self._can_king_split_castle_to(piece, source, target):
                    targets.append(target)
                continue

            if not is_valid_geometry(piece, source, target, capture=False, allow_castling=False):
                continue

            if piece.piece_type == PieceType.PAWN and abs(target.row - source.row) == 2:
                middle = Position((target.row + source.row) // 2, source.col)
                if self.board.occupied(middle):
                    continue

            blockers = self._path_blockers(piece, source, target)
            if blockers:
                if piece.piece_type == PieceType.PAWN:
                    continue
                if not is_sliding_piece(piece.piece_type):
                    continue
                # This destination branch cannot be merged with another split branch,
                # so its pass probability must independently satisfy the minimum.
                pass_probability = (source_probability / 2.0) * self._path_clear_probability(blockers)
                if pass_probability < MIN_BRANCH_PROBABILITY - EPSILON:
                    continue

            targets.append(target)

        return targets

    def legal_split_second_targets(
        self,
        piece_id: str,
        source: Position,
        first_target: Position,
        *,
        first_targets: Optional[Sequence[Position]] = None,
    ) -> List[Position]:
        """Return legal second split destinations for a chosen first destination."""
        piece = self.board.get_piece(piece_id)
        if (
            piece is None
            or piece.color != self.board.turn
            or piece.probability_at(source) <= EPSILON
            or self.board.winner is not None
        ):
            return []

        candidates = (
            first_targets
            if first_targets is not None
            else self.legal_split_targets(piece_id, source)
        )
        if first_target not in candidates:
            return []

        second_targets: List[Position] = []
        for target in candidates:
            if target == first_target:
                continue
            first_is_castling = is_castling_geometry(piece, source, first_target)
            target_is_castling = is_castling_geometry(piece, source, target)
            if (
                piece.piece_type == PieceType.KING
                and (first_is_castling or target_is_castling)
            ):
                if first_is_castling and target_is_castling:
                    if not self._is_opposite_castling_pair(source, first_target, target):
                        continue
                    second_targets.append(target)
                    continue
                castling_target = first_target if first_is_castling else target
                other_target = target if castling_target == first_target else first_target
                if self._is_disallowed_split_castling_line(source, castling_target, other_target):
                    continue
            if not (
                piece.piece_type == PieceType.KING
                and (first_is_castling or target_is_castling)
            ) and not self._is_legal_split_pair(piece, source, first_target, target):
                continue
            second_targets.append(target)
        return second_targets

    def legal_merge_second_sources(self, piece_id: str, source_a: Position) -> List[Position]:
        """Return second-source branch candidates for merge mode."""
        piece = self.board.get_piece(piece_id)
        if (
            piece is None
            or piece.color != self.board.turn
            or piece.probability_at(source_a) <= EPSILON
            or self.board.winner is not None
        ):
            return []

        second_sources: List[Position] = []
        for source_b, probability in piece.branches.items():
            if source_b == source_a or probability <= EPSILON:
                continue
            if self.legal_merge_targets(piece_id, source_a, source_b):
                second_sources.append(source_b)
        return second_sources

    def legal_merge_targets(
        self,
        piece_id: str,
        source_a: Position,
        source_b: Position,
    ) -> List[Position]:
        """Return legal merge destinations for two branches of one piece."""
        piece = self.board.get_piece(piece_id)
        if (
            piece is None
            or piece.color != self.board.turn
            or source_a == source_b
            or piece.probability_at(source_a) <= EPSILON
            or piece.probability_at(source_b) <= EPSILON
            or self.board.winner is not None
        ):
            return []

        targets: List[Position] = []
        for target in self._iter_squares():
            # Merge may target an existing source square, but never a square
            # occupied by another piece.
            if self.board.occupied_by_other_piece(target, piece.piece_id):
                continue
            if target not in {source_a, source_b} and self.board.occupied(target):
                continue

            if target == source_a:
                moving_sources = [source_b]
            elif target == source_b:
                moving_sources = [source_a]
            else:
                moving_sources = [source_a, source_b]

            is_reachable = True
            for source in moving_sources:
                if not is_valid_geometry(piece, source, target, capture=False, allow_castling=False):
                    is_reachable = False
                    break
                if self._path_blockers(piece, source, target):
                    is_reachable = False
                    break
            if not is_reachable:
                continue

            targets.append(target)
        return targets

    def apply_regular_action(self, piece_id: str, source: Position, target: Position) -> MoveOutcome:
        """Execute regular-mode action: capture if legal capture precheck matches, else classical."""
        piece = self.board.get_piece(piece_id)
        if piece is None:
            return MoveOutcome(False, f"Unknown piece id: {piece_id}")
        if self._regular_capture_precheck(piece, source, target):
            defender_id = self.preferred_defender_id(piece.color, target)
            return self.capture(piece_id, source, target, defender_piece_id=defender_id)
        return self.classical_move(piece_id, source, target)

    # ---------------------------------------------------------------------
    # Move operations
    # ---------------------------------------------------------------------
    def classical_move(self, piece_id: str, source: Position, target: Position) -> MoveOutcome:
        """Execute a classical move of one branch (with implicit merge support)."""
        events: List[str] = []
        piece = self.board.get_piece(piece_id)
        if not piece:
            return MoveOutcome(False, f"Unknown piece id: {piece_id}")
        if self.board.winner is not None:
            return MoveOutcome(False, "Game is already over.")
        if piece.color != self.board.turn:
            return MoveOutcome(False, "It is not this piece's turn.")
        if piece.probability_at(source) <= EPSILON:
            return MoveOutcome(False, f"Piece {piece_id} has no branch at {source.to_algebraic()}.")

        if is_castling_geometry(piece, source, target):
            if not self._can_castle(piece, source, target):
                return MoveOutcome(False, "Castling conditions are not satisfied.")
            self._push_history()
            return self._castle(piece, source, target, events)

        if not is_valid_geometry(piece, source, target, capture=False):
            return MoveOutcome(False, "Illegal geometry for classical move.")

        # Classical moves may only target an empty square or a branch of the same piece (implicit merge).
        if self.board.occupied_by_other_piece(target, piece.piece_id):
            enemy_occupants = [p for p, _ in self.board.pieces_at(target) if p.color != piece.color]
            if enemy_occupants:
                return MoveOutcome(False, "Target has opponent probability mass; use capture().")
            return MoveOutcome(False, "Target is occupied by another piece.")

        # Pawn forward rule: destination (and transit for two-step) must be completely empty.
        if piece.piece_type == PieceType.PAWN:
            if self.board.occupied(target):
                return MoveOutcome(False, "Pawn forward move requires a completely empty target square.")
            if abs(target.row - source.row) == 2:
                middle = Position((source.row + target.row) // 2, source.col)
                if self.board.occupied(middle):
                    return MoveOutcome(False, "Pawn double move requires an empty intermediate square.")

        blockers = self._path_blockers(piece, source, target)
        if blockers:
            if piece.piece_type == PieceType.PAWN:
                return MoveOutcome(False, "Pawns cannot pass through probabilistically occupied squares.")
            if not is_sliding_piece(piece.piece_type):
                return MoveOutcome(False, "Only sliding pieces can have intermediate path blockers.")
            if piece.probability_at(target) > EPSILON:
                return MoveOutcome(
                    False,
                    "Pass-through move requires an empty destination square for branch bookkeeping.",
                )
            self._push_history()
            try:
                self._apply_pass_through_distribution(piece, source, target, blockers, events)
            except QuantumRuleError as exc:
                self.undo_move()
                return MoveOutcome(False, str(exc))
        else:
            self._push_history()
            try:
                self._apply_branch_relocation(piece, source, target, events)
            except QuantumRuleError as exc:
                self.undo_move()
                return MoveOutcome(False, str(exc))

        piece.has_moved = True
        promoted_piece_id = self._auto_promote_if_needed(piece.piece_id, events)
        en_passant_data = self._en_passant_after_classical_move(piece, source, target)
        self._complete_turn(
            notation=f"C:{source.to_algebraic()}->{target.to_algebraic()}",
            events=events,
            en_passant_data=en_passant_data,
        )
        return MoveOutcome(
            True,
            "Classical move applied.",
            turn_consumed=True,
            events=events,
            promoted_piece_id=promoted_piece_id,
            winner=self.board.winner,
        )

    def split_move(
        self,
        piece_id: str,
        source: Position,
        target_a: Position,
        target_b: Position,
    ) -> MoveOutcome:
        """Split one branch into two legal empty destinations."""
        events: List[str] = []
        piece = self.board.get_piece(piece_id)
        if not piece:
            return MoveOutcome(False, f"Unknown piece id: {piece_id}")
        if self.board.winner is not None:
            return MoveOutcome(False, "Game is already over.")
        if piece.color != self.board.turn:
            return MoveOutcome(False, "It is not this piece's turn.")
        if piece.probability_at(source) <= EPSILON:
            return MoveOutcome(False, f"Piece {piece_id} has no branch at {source.to_algebraic()}.")
        if target_a == target_b:
            return MoveOutcome(False, "Split requires two distinct destination squares.")
        if self.board.occupied(target_a) or self.board.occupied(target_b):
            return MoveOutcome(False, "Split destinations must be empty squares.")

        # Optional king split + castling branch support.
        is_castle_a = is_castling_geometry(piece, source, target_a)
        is_castle_b = is_castling_geometry(piece, source, target_b)
        if piece.piece_type == PieceType.KING and (is_castle_a or is_castle_b):
            return self._split_king_with_castling(piece, source, target_a, target_b, events)

        if not is_valid_geometry(piece, source, target_a, capture=False, allow_castling=False):
            return MoveOutcome(False, f"Illegal split destination: {target_a.to_algebraic()}")
        if not is_valid_geometry(piece, source, target_b, capture=False, allow_castling=False):
            return MoveOutcome(False, f"Illegal split destination: {target_b.to_algebraic()}")

        if piece.piece_type == PieceType.PAWN:
            if self.board.occupied(target_a) or self.board.occupied(target_b):
                return MoveOutcome(False, "Pawn split destinations must be fully empty.")
            # For two-step forward split branches, intermediate squares must be empty.
            if abs(target_a.row - source.row) == 2:
                middle_a = Position((target_a.row + source.row) // 2, source.col)
                if self.board.occupied(middle_a):
                    return MoveOutcome(False, "Pawn split branch cannot jump over occupied intermediate square.")
            if abs(target_b.row - source.row) == 2:
                middle_b = Position((target_b.row + source.row) // 2, source.col)
                if self.board.occupied(middle_b):
                    return MoveOutcome(False, "Pawn split branch cannot jump over occupied intermediate square.")

        source_probability = piece.probability_at(source)
        if source_probability < 0.25 - EPSILON:
            return MoveOutcome(False, "Split requires branch probability >= 25%.")

        split_probability = source_probability / 2.0
        if piece.piece_type == PieceType.KING:
            if source_probability < 0.5 - EPSILON:
                return MoveOutcome(False, "King split requires source branch probability >= 50%.")
            if split_probability < KING_MIN_SPLIT_RESULT - EPSILON:
                return MoveOutcome(False, "King split branches must each be at least 25%.")

        try:
            split_additions, split_rules, split_events = self._plan_split_distribution(
                piece,
                source,
                target_a,
                target_b,
            )
        except QuantumRuleError as exc:
            return MoveOutcome(False, str(exc))

        self._push_history()
        try:
            piece.remove_square(source)
            for destination, probability in split_additions:
                piece.add_probability(destination, probability)
            self.entanglement.drop_branch_links(piece.piece_id, source)
            self.entanglement.register_rules(split_rules)
            piece.has_moved = True
            validate_piece(piece)
        except QuantumRuleError as exc:
            self.undo_move()
            return MoveOutcome(False, str(exc))
        events.append(
            f"Split {piece.piece_id} from {source.to_algebraic()} into "
            f"{target_a.to_algebraic()} and {target_b.to_algebraic()} "
            f"({split_probability:.3f} per direction before blocker resolution)."
        )
        events.extend(split_events)

        promoted_piece_id = self._auto_promote_if_needed(piece.piece_id, events)
        self._complete_turn(
            notation=(
                f"S:{source.to_algebraic()}->{target_a.to_algebraic()}|{target_b.to_algebraic()}"
            ),
            events=events,
            en_passant_data=None,
        )
        return MoveOutcome(
            True,
            "Split move applied.",
            turn_consumed=True,
            events=events,
            promoted_piece_id=promoted_piece_id,
            winner=self.board.winner,
        )

    def merge_move(
        self,
        piece_id: str,
        source_a: Position,
        source_b: Position,
        target: Position,
    ) -> MoveOutcome:
        """Merge two branches of the same piece into one destination branch."""
        events: List[str] = []
        piece = self.board.get_piece(piece_id)
        if not piece:
            return MoveOutcome(False, f"Unknown piece id: {piece_id}")
        if self.board.winner is not None:
            return MoveOutcome(False, "Game is already over.")
        if piece.color != self.board.turn:
            return MoveOutcome(False, "It is not this piece's turn.")
        if source_a == source_b:
            return MoveOutcome(False, "Merge requires two distinct source branches.")
        if piece.probability_at(source_a) <= EPSILON or piece.probability_at(source_b) <= EPSILON:
            return MoveOutcome(False, "Both merge sources must be existing branches of the piece.")
        if self.board.occupied_by_other_piece(target, piece.piece_id):
            return MoveOutcome(False, "Merge destination is occupied by another piece.")
        if target not in {source_a, source_b} and self.board.occupied(target):
            return MoveOutcome(False, "Merge destination must be empty.")

        if target == source_a:
            moving_sources = [source_b]
        elif target == source_b:
            moving_sources = [source_a]
        else:
            moving_sources = [source_a, source_b]

        for source in moving_sources:
            if not is_valid_geometry(piece, source, target, capture=False, allow_castling=False):
                if source == source_a:
                    return MoveOutcome(False, "First source cannot legally reach merge destination.")
                return MoveOutcome(False, "Second source cannot legally reach merge destination.")

        for source in moving_sources:
            blockers = self._path_blockers(piece, source, target)
            if blockers:
                return MoveOutcome(False, "Merge paths must be free of blocking occupancy.")

        self._push_history()
        try:
            p_a = piece.probability_at(source_a)
            p_b = piece.probability_at(source_b)
            piece.remove_square(source_a)
            piece.remove_square(source_b)
            piece.add_probability(target, p_a + p_b)
            piece.has_moved = True
            validate_piece(piece)
            self.entanglement.drop_branch_links(piece.piece_id, source_a)
            self.entanglement.drop_branch_links(piece.piece_id, source_b)
        except QuantumRuleError as exc:
            self.undo_move()
            return MoveOutcome(False, str(exc))
        events.append(
            f"Merged {piece.piece_id} branches {source_a.to_algebraic()} and {source_b.to_algebraic()} "
            f"into {target.to_algebraic()}."
        )

        promoted_piece_id = self._auto_promote_if_needed(piece.piece_id, events)
        self._complete_turn(
            notation=(
                f"M:{source_a.to_algebraic()}+{source_b.to_algebraic()}->{target.to_algebraic()}"
            ),
            events=events,
            en_passant_data=None,
        )
        return MoveOutcome(
            True,
            "Merge move applied.",
            turn_consumed=True,
            events=events,
            promoted_piece_id=promoted_piece_id,
            winner=self.board.winner,
        )

    def capture(
        self,
        piece_id: str,
        source: Position,
        target: Position,
        *,
        defender_piece_id: Optional[str] = None,
    ) -> MoveOutcome:
        """Run the three-step quantum capture procedure."""
        events: List[str] = []
        attacker = self.board.get_piece(piece_id)
        if not attacker:
            return MoveOutcome(False, f"Unknown piece id: {piece_id}")
        if self.board.winner is not None:
            return MoveOutcome(False, "Game is already over.")
        if attacker.color != self.board.turn:
            return MoveOutcome(False, "It is not this piece's turn.")
        if attacker.probability_at(source) <= EPSILON:
            return MoveOutcome(False, f"Piece {piece_id} has no branch at {source.to_algebraic()}.")

        # Determine defender square and piece.
        is_en_passant = self._is_en_passant_capture(attacker, source, target)
        if is_en_passant:
            if attacker.piece_type != PieceType.PAWN:
                return MoveOutcome(False, "Only pawns can perform en passant.")
            defender_square = self.board.en_passant.capture_square
            defender_id = self.board.en_passant.pawn_piece_id
            if defender_square is None or defender_id is None:
                return MoveOutcome(False, "Missing en passant defender metadata.")
            defender = self.board.get_piece(defender_id)
            if not defender or defender.color == attacker.color:
                return MoveOutcome(False, "En passant target is not a valid opponent pawn.")
        else:
            if not is_valid_geometry(attacker, source, target, capture=True):
                return MoveOutcome(False, "Illegal geometry for capture attempt.")
            defenders = [
                piece
                for piece, probability in self.board.pieces_at(target)
                if piece.color != attacker.color and probability > EPSILON
            ]
            if not defenders:
                return MoveOutcome(False, "No defender branch at target square.")
            if defender_piece_id is None and len(defenders) > 1:
                return MoveOutcome(False, "Multiple defenders at target; specify defender_piece_id.")
            if defender_piece_id is None:
                defender = defenders[0]
            else:
                defender = next((piece for piece in defenders if piece.piece_id == defender_piece_id), None)
                if defender is None:
                    return MoveOutcome(False, "Specified defender not present at target.")
            defender_square = target

        self._push_history()

        # Step 1: observe attacker.
        attacker_present = self._observe(attacker, source, events, "Step 1 (attacker)")
        if not attacker_present:
            self._complete_turn(
                notation=f"X:{source.to_algebraic()}x{target.to_algebraic()}",
                events=events,
                en_passant_data=None,
            )
            return MoveOutcome(
                True,
                "Capture failed at attacker observation.",
                turn_consumed=True,
                events=events,
                capture_succeeded=False,
                winner=self.board.winner,
            )

        # Step 2: observe path blockers for sliding pieces.
        if is_sliding_piece(attacker.piece_type):
            blocked = self._observe_path_blockers(attacker, source, target, events)
            if blocked:
                self._complete_turn(
                    notation=f"X:{source.to_algebraic()}x{target.to_algebraic()}",
                    events=events,
                    en_passant_data=None,
                )
                return MoveOutcome(
                    True,
                    "Capture failed due to observed blocker on path.",
                    turn_consumed=True,
                    events=events,
                    capture_succeeded=False,
                    winner=self.board.winner,
                )

        # Step 3: observe defender.
        defender = self.board.get_piece(defender.piece_id)
        if defender is None:
            defender_present = False
            events.append("Defender was removed before final observation.")
        else:
            defender_present = self._observe(defender, defender_square, events, "Step 3 (defender)")

        if not defender_present:
            if attacker.piece_type == PieceType.PAWN:
                # Pawn diagonal capture cannot advance into an empty square.
                # The attacker already collapsed at `source` in Step 1, so it stays put.
                events.append(
                    "Pawn capture resolved against empty square; attacker remains at source."
                )
                promoted_piece_id = None
            else:
                attacker_after_observation = self.board.get_piece(attacker.piece_id)
                if (
                    attacker_after_observation is None
                    or attacker_after_observation.probability_at(source) <= EPSILON
                ):
                    events.append(
                        "Attacker branch collapsed before relocation; capture resolves without movement."
                    )
                    promoted_piece_id = None
                else:
                    try:
                        self._apply_branch_relocation(attacker_after_observation, source, target, events)
                    except QuantumRuleError as exc:
                        self.undo_move()
                        return MoveOutcome(False, str(exc))
                    promoted_piece_id = self._auto_promote_if_needed(attacker_after_observation.piece_id, events)

            self._complete_turn(
                notation=f"X:{source.to_algebraic()}x{target.to_algebraic()}",
                events=events,
                en_passant_data=None,
            )
            return MoveOutcome(
                True,
                "Defender absent; capture did not succeed.",
                turn_consumed=True,
                events=events,
                capture_succeeded=False,
                promoted_piece_id=promoted_piece_id,
                winner=self.board.winner,
            )

        # Defender present -> successful capture.
        self._remove_branch(
            defender.piece_id,
            defender_square,
            "defender branch removed by successful capture",
            events,
        )
        attacker_after_capture = self.board.get_piece(attacker.piece_id)
        if (
            attacker_after_capture is None
            or attacker_after_capture.probability_at(source) <= EPSILON
        ):
            events.append(
                "Attacker branch collapsed before relocation after successful capture."
            )
            promoted_piece_id = None
        else:
            try:
                self._apply_branch_relocation(attacker_after_capture, source, target, events)
            except QuantumRuleError as exc:
                self.undo_move()
                return MoveOutcome(False, str(exc))
            promoted_piece_id = self._auto_promote_if_needed(attacker_after_capture.piece_id, events)

        self._complete_turn(
            notation=f"X:{source.to_algebraic()}x{target.to_algebraic()}",
            events=events,
            en_passant_data=None,
        )
        return MoveOutcome(
            True,
            "Capture succeeded.",
            turn_consumed=True,
            events=events,
            capture_succeeded=True,
            promoted_piece_id=promoted_piece_id,
            winner=self.board.winner,
        )

    # ---------------------------------------------------------------------
    # Internal move primitives
    # ---------------------------------------------------------------------
    def _castle(
        self,
        king: QuantumPiece,
        source: Position,
        target: Position,
        events: List[str],
    ) -> MoveOutcome:
        if king.piece_type != PieceType.KING:
            return MoveOutcome(False, "Only kings can castle.")
        if king.has_moved:
            return MoveOutcome(False, "King already moved; castling is illegal.")
        if king.probability_at(source) < 1.0 - EPSILON:
            return MoveOutcome(False, "Classical castling requires a fully classical king branch.")

        rook_move = rook_castling_squares(source, target)
        if rook_move is None:
            return MoveOutcome(False, "Invalid castling displacement.")
        rook_source, rook_target = rook_move

        rook_candidates = [
            piece
            for piece, probability in self.board.pieces_at(rook_source)
            if piece.color == king.color and piece.piece_type == PieceType.ROOK and probability > EPSILON
        ]
        if len(rook_candidates) != 1:
            return MoveOutcome(False, "Expected exactly one rook branch at castling source.")
        rook = rook_candidates[0]
        if rook.has_moved:
            return MoveOutcome(False, "Rook already moved; castling is illegal.")
        if rook.probability_at(rook_source) < 1.0 - EPSILON:
            return MoveOutcome(False, "Classical castling requires a fully classical rook branch.")

        # Empty-path rule only (no check/checkmate concept in this quantum variant).
        between = squares_between(source, rook_source)
        for square in between:
            if square == source or square == rook_source:
                continue
            if self.board.occupied(square):
                return MoveOutcome(False, "Castling path is occupied.")
        if self.board.occupied(target):
            return MoveOutcome(False, "King castling destination must be empty.")
        if self.board.occupied(rook_target):
            return MoveOutcome(False, "Rook castling destination must be empty.")

        king.remove_square(source)
        king.add_probability(target, 1.0)
        rook.remove_square(rook_source)
        rook.add_probability(rook_target, 1.0)
        king.has_moved = True
        rook.has_moved = True
        validate_piece(king)
        validate_piece(rook)
        self.entanglement.retarget_branch(king.piece_id, source, target)
        self.entanglement.retarget_branch(rook.piece_id, rook_source, rook_target)
        events.append(
            f"Castled king {source.to_algebraic()}->{target.to_algebraic()} and rook "
            f"{rook_source.to_algebraic()}->{rook_target.to_algebraic()}."
        )

        self._complete_turn(
            notation=f"O:{source.to_algebraic()}->{target.to_algebraic()}",
            events=events,
            en_passant_data=None,
        )
        return MoveOutcome(
            True,
            "Castling applied.",
            turn_consumed=True,
            events=events,
            winner=self.board.winner,
        )

    def _split_king_with_castling(
        self,
        king: QuantumPiece,
        source: Position,
        target_a: Position,
        target_b: Position,
        events: List[str],
    ) -> MoveOutcome:
        """Handle king split where one branch is a castling destination."""
        if king.has_moved:
            return MoveOutcome(False, "King already moved; split castling is illegal.")
        source_probability = king.probability_at(source)
        if source_probability < 1.0 - EPSILON:
            return MoveOutcome(
                False,
                "Split castling currently supports a classical king source branch only (p=1).",
            )
        is_castle_a = is_castling_geometry(king, source, target_a)
        is_castle_b = is_castling_geometry(king, source, target_b)
        if is_castle_a and is_castle_b:
            return self._split_king_double_castling(
                king,
                source,
                target_a,
                target_b,
                events,
            )

        castling_target = target_a if is_castling_geometry(king, source, target_a) else target_b
        other_target = target_b if castling_target == target_a else target_a
        if not is_valid_geometry(king, source, other_target, capture=False, allow_castling=False):
            return MoveOutcome(False, "Second king split destination must be a normal king move.")
        if self.board.occupied(castling_target) or self.board.occupied(other_target):
            return MoveOutcome(False, "King split destinations must be empty.")

        rook_move = rook_castling_squares(source, castling_target)
        if rook_move is None:
            return MoveOutcome(False, "Invalid castling geometry in king split.")
        rook_source, rook_target = rook_move
        if self._is_disallowed_split_castling_line(source, castling_target, other_target):
            return MoveOutcome(
                False,
                "Split castling cannot place the second king branch on the castling line in the same direction.",
            )
        if other_target == rook_target:
            return MoveOutcome(False, "King and rook split-castling branches cannot share the same square.")
        rook_candidates = [
            piece
            for piece, probability in self.board.pieces_at(rook_source)
            if piece.color == king.color and piece.piece_type == PieceType.ROOK and probability > EPSILON
        ]
        if len(rook_candidates) != 1:
            return MoveOutcome(False, "Expected exactly one rook branch for split castling.")
        rook = rook_candidates[0]
        if rook.has_moved:
            return MoveOutcome(False, "Rook already moved; split castling is illegal.")
        if rook.probability_at(rook_source) < 1.0 - EPSILON:
            return MoveOutcome(False, "Split castling currently supports a classical rook source branch only.")

        between = squares_between(source, rook_source)
        for square in between:
            if square in {source, rook_source}:
                continue
            if self.board.occupied(square):
                return MoveOutcome(False, "Split castling path is occupied.")
        if self.board.occupied(rook_target):
            return MoveOutcome(False, "Rook split-castling destination must be empty.")

        half = source_probability / 2.0
        if half < KING_MIN_SPLIT_RESULT - EPSILON:
            return MoveOutcome(False, "King split castling requires resulting 25%+ branches.")

        self._push_history()
        king.remove_square(source)
        king.add_probability(castling_target, half)
        king.add_probability(other_target, half)
        rook.branches = {rook_source: half, rook_target: half}
        king.has_moved = True
        rook.has_moved = True
        validate_piece(king)
        validate_piece(rook)
        self.entanglement.drop_branch_links(king.piece_id, source)
        self.entanglement.drop_branch_links(rook.piece_id, rook_source)
        self.entanglement.register_paired_branches(
            piece_a_id=king.piece_id,
            piece_a_primary=castling_target,
            piece_a_secondary=other_target,
            piece_b_id=rook.piece_id,
            piece_b_primary=rook_target,
            piece_b_secondary=rook_source,
            reason="split castling",
        )
        events.append(
            f"Split-castled king into {castling_target.to_algebraic()} and {other_target.to_algebraic()} "
            f"with rook split between {rook_source.to_algebraic()} and {rook_target.to_algebraic()}."
        )

        self._complete_turn(
            notation=(
                f"SO:{source.to_algebraic()}->{castling_target.to_algebraic()}|{other_target.to_algebraic()}"
            ),
            events=events,
            en_passant_data=None,
        )
        return MoveOutcome(
            True,
            "King split castling applied.",
            turn_consumed=True,
            events=events,
            winner=self.board.winner,
        )

    def _split_king_double_castling(
        self,
        king: QuantumPiece,
        source: Position,
        target_a: Position,
        target_b: Position,
        events: List[str],
    ) -> MoveOutcome:
        """Handle king split where both branches are castling targets (queen + king side)."""
        if not self._is_opposite_castling_pair(source, target_a, target_b):
            return MoveOutcome(False, "Dual split castling must use opposite castling sides.")
        if self.board.occupied(target_a) or self.board.occupied(target_b):
            return MoveOutcome(False, "King split destinations must be empty.")

        rook_move_a = rook_castling_squares(source, target_a)
        rook_move_b = rook_castling_squares(source, target_b)
        if rook_move_a is None or rook_move_b is None:
            return MoveOutcome(False, "Invalid castling geometry in king split.")
        rook_source_a, rook_target_a = rook_move_a
        rook_source_b, rook_target_b = rook_move_b
        if rook_source_a == rook_source_b:
            return MoveOutcome(False, "Dual split castling requires two distinct rooks.")
        if rook_target_a == rook_target_b:
            return MoveOutcome(False, "Dual split castling produced conflicting rook destinations.")

        rook_a_candidates = [
            piece
            for piece, probability in self.board.pieces_at(rook_source_a)
            if piece.color == king.color and piece.piece_type == PieceType.ROOK and probability > EPSILON
        ]
        rook_b_candidates = [
            piece
            for piece, probability in self.board.pieces_at(rook_source_b)
            if piece.color == king.color and piece.piece_type == PieceType.ROOK and probability > EPSILON
        ]
        if len(rook_a_candidates) != 1 or len(rook_b_candidates) != 1:
            return MoveOutcome(False, "Expected exactly one rook branch on each castling side.")
        rook_a = rook_a_candidates[0]
        rook_b = rook_b_candidates[0]

        if rook_a.has_moved or rook_b.has_moved:
            return MoveOutcome(False, "Rook already moved; split castling is illegal.")
        if rook_a.probability_at(rook_source_a) < 1.0 - EPSILON:
            return MoveOutcome(False, "Split castling currently supports a classical rook source branch only.")
        if rook_b.probability_at(rook_source_b) < 1.0 - EPSILON:
            return MoveOutcome(False, "Split castling currently supports a classical rook source branch only.")

        for rook_source in (rook_source_a, rook_source_b):
            between = squares_between(source, rook_source)
            for square in between:
                if square in {source, rook_source}:
                    continue
                if self.board.occupied(square):
                    return MoveOutcome(False, "Split castling path is occupied.")

        if self.board.occupied(rook_target_a) or self.board.occupied(rook_target_b):
            return MoveOutcome(False, "Rook split-castling destination must be empty.")

        source_probability = king.probability_at(source)
        half = source_probability / 2.0
        if half < KING_MIN_SPLIT_RESULT - EPSILON:
            return MoveOutcome(False, "King split castling requires resulting 25%+ branches.")

        self._push_history()
        king.remove_square(source)
        king.add_probability(target_a, half)
        king.add_probability(target_b, half)
        rook_a.branches = {rook_source_a: half, rook_target_a: half}
        rook_b.branches = {rook_source_b: half, rook_target_b: half}
        king.has_moved = True
        rook_a.has_moved = True
        rook_b.has_moved = True
        validate_piece(king)
        validate_piece(rook_a)
        validate_piece(rook_b)
        self.entanglement.drop_branch_links(king.piece_id, source)
        self.entanglement.drop_branch_links(rook_a.piece_id, rook_source_a)
        self.entanglement.drop_branch_links(rook_b.piece_id, rook_source_b)
        self.entanglement.register_paired_branches(
            piece_a_id=king.piece_id,
            piece_a_primary=target_a,
            piece_a_secondary=target_b,
            piece_b_id=rook_a.piece_id,
            piece_b_primary=rook_target_a,
            piece_b_secondary=rook_source_a,
            reason="split castling",
        )
        self.entanglement.register_paired_branches(
            piece_a_id=king.piece_id,
            piece_a_primary=target_b,
            piece_a_secondary=target_a,
            piece_b_id=rook_b.piece_id,
            piece_b_primary=rook_target_b,
            piece_b_secondary=rook_source_b,
            reason="split castling",
        )
        self.entanglement.register_paired_branches(
            piece_a_id=rook_a.piece_id,
            piece_a_primary=rook_target_a,
            piece_a_secondary=rook_source_a,
            piece_b_id=rook_b.piece_id,
            piece_b_primary=rook_source_b,
            piece_b_secondary=rook_target_b,
            reason="split castling",
        )
        events.append(
            f"Split-castled king to {target_a.to_algebraic()} and {target_b.to_algebraic()} with rooks "
            f"{rook_source_a.to_algebraic()}|{rook_target_a.to_algebraic()} and "
            f"{rook_source_b.to_algebraic()}|{rook_target_b.to_algebraic()}."
        )

        self._complete_turn(
            notation=f"SO:{source.to_algebraic()}->{target_a.to_algebraic()}|{target_b.to_algebraic()}",
            events=events,
            en_passant_data=None,
        )
        return MoveOutcome(
            True,
            "King dual split castling applied.",
            turn_consumed=True,
            events=events,
            winner=self.board.winner,
        )

    def _is_legal_split_pair(
        self,
        piece: QuantumPiece,
        source: Position,
        target_a: Position,
        target_b: Position,
    ) -> bool:
        """Precheck whether two non-castling split destinations are jointly legal."""
        try:
            self._plan_split_distribution(piece, source, target_a, target_b)
        except QuantumRuleError:
            return False
        return True

    def _plan_split_distribution(
        self,
        piece: QuantumPiece,
        source: Position,
        target_a: Position,
        target_b: Position,
    ) -> Tuple[
        List[Tuple[Position, float]],
        List[EntanglementRule],
        List[str],
    ]:
        """Build the full split outcome (including blocker interactions) without mutating state."""
        source_probability = piece.probability_at(source)
        if source_probability <= EPSILON:
            raise QuantumRuleError(
                f"Piece {piece.piece_id} has no branch at {source.to_algebraic()}."
            )
        split_probability = source_probability / 2.0

        additions_a, blockers_a, events_a = self._split_path_distribution(
            piece,
            source,
            target_a,
            split_probability,
        )
        additions_b, blockers_b, events_b = self._split_path_distribution(
            piece,
            source,
            target_b,
            split_probability,
        )

        rules = self._build_pass_through_rules(
            piece,
            source,
            [(target_a, blockers_a), (target_b, blockers_b)],
        )
        additions = additions_a + additions_b
        self._validate_split_distribution(piece, source, additions)
        return additions, rules, events_a + events_b

    def _split_path_distribution(
        self,
        piece: QuantumPiece,
        source: Position,
        target: Position,
        split_probability: float,
    ) -> Tuple[
        List[Tuple[Position, float]],
        List[Tuple[Position, QuantumPiece, float]],
        List[str],
    ]:
        """Return one split-branch distribution and path blockers for source->target."""
        blockers = self._path_blockers(piece, source, target)
        if not blockers:
            return [(target, split_probability)], [], []

        if piece.piece_type == PieceType.PAWN:
            raise QuantumRuleError("Pawns cannot pass through probabilistically occupied squares.")
        if not is_sliding_piece(piece.piece_type):
            raise QuantumRuleError("Only sliding pieces can have intermediate path blockers.")
        if piece.probability_at(target) > EPSILON:
            raise QuantumRuleError(
                "Pass-through move requires an empty destination square for branch bookkeeping."
            )

        clear_probability = self._path_clear_probability(blockers)
        pass_probability = split_probability * clear_probability
        blocked_probability = split_probability - pass_probability

        if len(blockers) == 1:
            blocker_square, blocker_piece, _ = blockers[0]
            event_text = (
                f"Split path {source.to_algebraic()}->{target.to_algebraic()} over "
                f"{blocker_piece.piece_id}@{blocker_square.to_algebraic()}: "
                f"pass={pass_probability:.3f}, blocked={blocked_probability:.3f}."
            )
        else:
            event_text = (
                f"Split path {source.to_algebraic()}->{target.to_algebraic()} crossed "
                f"{len(blockers)} blocker(s): pass={pass_probability:.3f}, "
                f"blocked={blocked_probability:.3f}."
            )

        return (
            [(target, pass_probability), (source, blocked_probability)],
            blockers,
            [event_text],
        )

    def _path_clear_probability(
        self,
        blockers: Sequence[Tuple[Position, QuantumPiece, float]],
    ) -> float:
        """Return probability that a path with `blockers` is clear.

        Branches of the same piece are mutually exclusive (1 - sum(q));
        distinct blocking pieces are multiplied as independent blockers.
        """
        totals_by_piece: Dict[str, float] = {}
        for _, blocker_piece, q in blockers:
            totals_by_piece[blocker_piece.piece_id] = (
                totals_by_piece.get(blocker_piece.piece_id, 0.0) + q
            )
        clear_probability = 1.0
        for total_q in totals_by_piece.values():
            clear_probability *= max(0.0, 1.0 - total_q)
        return clear_probability

    def _build_pass_through_rules(
        self,
        piece: QuantumPiece,
        source: Position,
        paths: Sequence[Tuple[Position, Sequence[Tuple[Position, QuantumPiece, float]]]],
    ) -> List[EntanglementRule]:
        """Build entanglement rules for one or two pass-through paths sharing `source`."""
        rules: List[EntanglementRule] = []
        all_pieces: Dict[str, QuantumPiece] = {}
        all_blocker_squares: Set[Tuple[str, Position]] = set()

        for pass_square, blockers in paths:
            if not blockers:
                continue
            by_piece: Dict[str, Tuple[QuantumPiece, List[Position]]] = {}
            for blocker_square, blocker_piece, _ in blockers:
                all_pieces[blocker_piece.piece_id] = blocker_piece
                all_blocker_squares.add((blocker_piece.piece_id, blocker_square))
                if blocker_piece.piece_id not in by_piece:
                    by_piece[blocker_piece.piece_id] = (blocker_piece, [])
                by_piece[blocker_piece.piece_id][1].append(blocker_square)

            for blocker_id, (blocker_piece, on_path_squares) in by_piece.items():
                for blocker_square in on_path_squares:
                    rules.append(
                        EntanglementRule(
                            trigger_piece_id=blocker_id,
                            trigger_square=blocker_square,
                            trigger_present=True,
                            affected_piece_id=piece.piece_id,
                            affected_square=pass_square,
                            reason="pass-through blocker present",
                        )
                    )
                # When one piece blocks 2+ squares on this path and has only one off-path
                # branch, absence at that off-path branch forces the piece onto this path.
                if len(on_path_squares) >= 2:
                    on_path_set = set(on_path_squares)
                    off_path_squares = [
                        sq
                        for sq, prob in blocker_piece.branches.items()
                        if prob > EPSILON and sq not in on_path_set
                    ]
                    if len(off_path_squares) == 1:
                        rules.append(
                            EntanglementRule(
                                trigger_piece_id=blocker_id,
                                trigger_square=off_path_squares[0],
                                trigger_present=False,
                                affected_piece_id=piece.piece_id,
                                affected_square=pass_square,
                                reason="pass-through blocker off-path absent",
                            )
                        )

        # Removing the source branch is only sound when a single blocker piece accounts
        # for all blocked mass deposited at `source`.
        if len(all_pieces) == 1:
            sole_piece_id, sole_piece = next(iter(all_pieces.items()))
            sole_squares = [sq for pid, sq in all_blocker_squares if pid == sole_piece_id]
            if len(sole_squares) == 1:
                rules.append(
                    EntanglementRule(
                        trigger_piece_id=sole_piece_id,
                        trigger_square=sole_squares[0],
                        trigger_present=False,
                        affected_piece_id=piece.piece_id,
                        affected_square=source,
                        reason="pass-through blocker absent",
                    )
                )
            elif len(sole_squares) >= 2:
                sole_set = set(sole_squares)
                for off_sq, prob in sole_piece.branches.items():
                    if prob > EPSILON and off_sq not in sole_set:
                        rules.append(
                            EntanglementRule(
                                trigger_piece_id=sole_piece_id,
                                trigger_square=off_sq,
                                trigger_present=True,
                                affected_piece_id=piece.piece_id,
                                affected_square=source,
                                reason="pass-through blocker off-path present",
                            )
                        )

        return rules

    def _validate_split_distribution(
        self,
        piece: QuantumPiece,
        source: Position,
        additions: Sequence[Tuple[Position, float]],
    ) -> None:
        """Validate minimum branch and conservation constraints for planned split outcomes."""
        prospective = dict(piece.branches)
        removed = prospective.pop(source, 0.0)
        if removed <= EPSILON:
            raise QuantumRuleError(
                f"Piece {piece.piece_id} has no branch at {source.to_algebraic()}."
            )

        for square, probability in additions:
            if probability <= EPSILON:
                raise QuantumRuleError(
                    f"Non-positive branch probability for {piece.piece_id} at {square.to_algebraic()}."
                )
            prospective[square] = prospective.get(square, 0.0) + probability

        candidate = QuantumPiece(
            piece_id=piece.piece_id,
            piece_type=piece.piece_type,
            color=piece.color,
            origin=piece.origin,
            branches={square: probability for square, probability in prospective.items() if probability > EPSILON},
            has_moved=piece.has_moved,
            promoted_from=piece.promoted_from,
        )
        validate_piece(candidate)

    def _apply_branch_relocation(
        self,
        piece: QuantumPiece,
        source: Position,
        target: Position,
        events: List[str],
    ) -> None:
        """Move branch mass source->target; merge automatically if target already has own branch."""
        probability = piece.probability_at(source)
        if probability <= EPSILON:
            raise QuantumRuleError(
                f"Cannot relocate missing branch for {piece.piece_id} at {source.to_algebraic()}."
            )
        preexisting_target = piece.probability_at(target)
        piece.remove_square(source)
        piece.add_probability(target, probability)
        validate_piece(piece)
        piece.has_moved = True
        if preexisting_target > EPSILON:
            self.entanglement.drop_branch_links(piece.piece_id, source)
            self.entanglement.drop_branch_links(piece.piece_id, target)
            events.append(
                f"Implicit merge at {target.to_algebraic()} for {piece.piece_id}; "
                f"combined probability is now {piece.probability_at(target):.3f}."
            )
        else:
            self.entanglement.retarget_branch(piece.piece_id, source, target)
            events.append(
                f"Moved branch of {piece.piece_id} from {source.to_algebraic()} to {target.to_algebraic()}."
            )

    def _apply_pass_through_distribution(
        self,
        piece: QuantumPiece,
        source: Position,
        target: Position,
        blockers: Sequence[Tuple[Position, QuantumPiece, float]],
        events: List[str],
    ) -> None:
        """Apply single/multi-blocker pass-through probability branching formulas."""
        source_probability = piece.probability_at(source)
        if source_probability <= EPSILON:
            raise QuantumRuleError("Cannot pass through from a non-existing source branch.")

        if piece.probability_at(target) > EPSILON:
            raise QuantumRuleError("Pass-through destination must be empty for the moving piece.")

        clear_probability = self._path_clear_probability(blockers)
        pass_probability = source_probability * clear_probability
        blocked_probability = source_probability - pass_probability
        check_new_branch_probabilities(
            [(target, pass_probability), (source, blocked_probability)],
            minimum=MIN_BRANCH_PROBABILITY,
        )
        piece.remove_square(source)
        piece.add_probability(target, pass_probability)
        piece.add_probability(source, blocked_probability)
        self.entanglement.drop_branch_links(piece.piece_id, source)
        self.entanglement.register_rules(
            self._build_pass_through_rules(piece, source, [(target, blockers)])
        )
        if len(blockers) == 1:
            events.append(
                f"Single-blocker pass-through split for {piece.piece_id}: "
                f"pass={pass_probability:.3f}, blocked={blocked_probability:.3f}."
            )
        else:
            events.append(
                f"Multi-blocker pass-through split for {piece.piece_id}: "
                f"pass={pass_probability:.3f}, blocked={blocked_probability:.3f}."
            )

        validate_piece(piece)

    # ---------------------------------------------------------------------
    # Capture observation helpers
    # ---------------------------------------------------------------------
    def _observe(
        self,
        piece: QuantumPiece,
        square: Position,
        events: List[str],
        label: str,
    ) -> bool:
        """Observe one branch as a Bernoulli trial and apply collapse rules."""
        probability = piece.probability_at(square)
        present = self.sampler.bernoulli(probability)
        state = "present" if present else "absent"
        events.append(
            f"{label}: observed {piece.piece_id} at {square.to_algebraic()} with p={probability:.3f} -> {state}."
        )
        self._apply_observation(piece, square, present, events)
        return present

    def _apply_observation(
        self,
        piece: QuantumPiece,
        square: Position,
        present: bool,
        events: List[str],
    ) -> None:
        """Apply collapse rule for one sampled observation."""
        implied: List[Tuple[str, Position, bool]] = []
        if present:
            implied = [
                (piece.piece_id, former_square, False)
                for former_square, probability in piece.branches.items()
                if former_square != square and probability > EPSILON
            ]
            piece.collapse_to(square)
            events.append(
                f"Collapse: {piece.piece_id} fixed at {square.to_algebraic()} with probability 1.0."
            )
        else:
            remove_branch_and_normalize(piece, square)
            if piece.is_eliminated():
                events.append(f"Collapse: {piece.piece_id} eliminated after failed observation.")
            else:
                events.append(
                    f"Collapse: removed branch {square.to_algebraic()} from {piece.piece_id} and normalized."
                )
                if len(piece.branches) == 1:
                    only_square, only_probability = next(iter(piece.branches.items()))
                    if only_probability >= 1.0 - EPSILON:
                        implied.append((piece.piece_id, only_square, True))

        if not piece.is_eliminated():
            validate_piece(piece)
        self._update_winner()

        # Entanglement reactions are part of observation side effects.
        self.entanglement.resolve_observation(
            trigger_piece_id=piece.piece_id,
            trigger_square=square,
            observed_present=present,
            remove_branch=lambda pid, sq, reason: self._remove_branch_callback(
                pid, sq, reason, events
            ),
            events=events,
            implied=implied,
        )

    def _observe_path_blockers(
        self,
        attacker: QuantumPiece,
        source: Position,
        target: Position,
        events: List[str],
    ) -> bool:
        """Observe all blocker branches on a sliding path. Returns True if blocked."""
        path = squares_between(source, target)
        for square in path:
            # Read fresh occupants each time because prior observations may collapse pieces.
            occupants = [
                (piece, probability)
                for piece, probability in self.board.pieces_at(square)
                if piece.piece_id != attacker.piece_id and probability > EPSILON
            ]
            for blocker_piece, _ in occupants:
                blocker_piece = self.board.get_piece(blocker_piece.piece_id)  # Refresh latest state
                if blocker_piece is None:
                    continue
                if blocker_piece.probability_at(square) <= EPSILON:
                    continue
                blocker_present = self._observe(
                    blocker_piece,
                    square,
                    events,
                    f"Step 2 (path blocker {blocker_piece.piece_id})",
                )
                if blocker_present:
                    events.append("Capture path confirmed blocked.")
                    return True
        return False

    # ---------------------------------------------------------------------
    # Rule/state helpers
    # ---------------------------------------------------------------------
    def _iter_squares(self) -> Iterable[Position]:
        for row in range(8):
            for col in range(8):
                yield Position(row, col)

    def _push_history(self) -> None:
        """Store a snapshot before mutating operations (no-op on probe engines)."""
        if self._record_history:
            self._history.append(self.board.copy())

    def _regular_classical_precheck(
        self,
        piece: QuantumPiece,
        source: Position,
        target: Position,
    ) -> bool:
        if piece.color != self.board.turn or piece.probability_at(source) <= EPSILON:
            return False
        if piece.piece_type == PieceType.KING and is_castling_geometry(piece, source, target):
            return self._can_castle(piece, source, target)
        if not is_valid_geometry(piece, source, target, capture=False):
            return False
        if any(other.color != piece.color for other, _ in self.board.pieces_at(target)):
            return False

        if piece.piece_type == PieceType.PAWN:
            if self.board.occupied(target):
                return False
            if abs(target.row - source.row) == 2:
                middle = Position((source.row + target.row) // 2, source.col)
                if self.board.occupied(middle):
                    return False
        elif self.board.occupied_by_other_piece(target, piece.piece_id):
            return False

        blockers = self._path_blockers(piece, source, target)
        if not blockers:
            return True
        if piece.piece_type == PieceType.PAWN:
            return False
        if not is_sliding_piece(piece.piece_type):
            return False
        if piece.probability_at(target) > EPSILON:
            return False

        source_probability = piece.probability_at(source)
        pass_probability = source_probability * self._path_clear_probability(blockers)
        blocked_probability = source_probability - pass_probability
        return (
            pass_probability >= MIN_BRANCH_PROBABILITY - EPSILON
            and blocked_probability >= MIN_BRANCH_PROBABILITY - EPSILON
        )

    def _regular_capture_precheck(
        self,
        piece: QuantumPiece,
        source: Position,
        target: Position,
    ) -> bool:
        if piece.color != self.board.turn or piece.probability_at(source) <= EPSILON:
            return False
        if self._is_en_passant_capture(piece, source, target):
            return True
        if not is_valid_geometry(piece, source, target, capture=True):
            return False
        defenders = [
            occupant
            for occupant, probability in self.board.pieces_at(target)
            if occupant.color != piece.color and probability > EPSILON
        ]
        if not defenders:
            return False

        # Sliding captures can only be attempted if the path has a non-zero
        # chance to be clear (including when one piece spans multiple path
        # squares whose probabilities sum to 1).
        if is_sliding_piece(piece.piece_type):
            blockers = self._path_blockers(piece, source, target)
            if blockers and self._path_clear_probability(blockers) <= EPSILON:
                return False

        return True

    def _can_castle(self, king: QuantumPiece, source: Position, target: Position) -> bool:
        """Check castling legality without mutating state."""
        if king.piece_type != PieceType.KING or king.has_moved:
            return False
        if king.probability_at(source) < 1.0 - EPSILON:
            return False
        rook_move = rook_castling_squares(source, target)
        if rook_move is None:
            return False
        rook_source, rook_target = rook_move
        rooks = [
            piece
            for piece, probability in self.board.pieces_at(rook_source)
            if piece.color == king.color and piece.piece_type == PieceType.ROOK and probability > EPSILON
        ]
        if len(rooks) != 1:
            return False
        rook = rooks[0]
        if rook.has_moved or rook.probability_at(rook_source) < 1.0 - EPSILON:
            return False
        for square in squares_between(source, rook_source):
            if square in {source, rook_source}:
                continue
            if self.board.occupied(square):
                return False
        if self.board.occupied(target):
            return False
        if self.board.occupied(rook_target):
            return False
        return True

    def _can_king_split_castle_to(self, king: QuantumPiece, source: Position, castling_target: Position) -> bool:
        """Check castling-branch feasibility for king split mode."""
        if king.piece_type != PieceType.KING or king.has_moved:
            return False
        source_probability = king.probability_at(source)
        if source_probability < 1.0 - EPSILON:
            return False
        if source_probability / 2.0 < KING_MIN_SPLIT_RESULT - EPSILON:
            return False
        rook_move = rook_castling_squares(source, castling_target)
        if rook_move is None:
            return False
        rook_source, rook_target = rook_move
        rooks = [
            piece
            for piece, probability in self.board.pieces_at(rook_source)
            if piece.color == king.color and piece.piece_type == PieceType.ROOK and probability > EPSILON
        ]
        if len(rooks) != 1:
            return False
        rook = rooks[0]
        if rook.has_moved or rook.probability_at(rook_source) < 1.0 - EPSILON:
            return False
        for square in squares_between(source, rook_source):
            if square in {source, rook_source}:
                continue
            if self.board.occupied(square):
                return False
        if self.board.occupied(castling_target):
            return False
        if self.board.occupied(rook_target):
            return False
        return True

    def _is_disallowed_split_castling_line(
        self,
        source: Position,
        castling_target: Position,
        other_target: Position,
    ) -> bool:
        """Block split-castle pairs where second king branch continues on castling line."""
        if other_target.row != source.row:
            return False
        castling_delta = castling_target.col - source.col
        other_delta = other_target.col - source.col
        if castling_delta == 0 or other_delta == 0:
            return False
        if castling_delta * other_delta <= 0:
            return False
        return abs(other_delta) < abs(castling_delta)

    def _is_opposite_castling_pair(
        self,
        source: Position,
        target_a: Position,
        target_b: Position,
    ) -> bool:
        """True when both king targets are castling displacements on opposite sides."""
        delta_a = target_a.col - source.col
        delta_b = target_b.col - source.col
        return (
            target_a.row == source.row
            and target_b.row == source.row
            and {delta_a, delta_b} == {-2, 2}
        )

    def _path_blockers(
        self,
        moving_piece: QuantumPiece,
        source: Position,
        target: Position,
    ) -> List[Tuple[Position, QuantumPiece, float]]:
        """Return blocker branches on intermediate squares in traversal order."""
        blockers: List[Tuple[Position, QuantumPiece, float]] = []
        for square in squares_between(source, target):
            for piece, probability in self.board.pieces_at(square):
                if piece.piece_id == moving_piece.piece_id:
                    continue
                if probability > EPSILON:
                    blockers.append((square, piece, probability))
        return blockers

    def _is_en_passant_capture(self, attacker: QuantumPiece, source: Position, target: Position) -> bool:
        if attacker.piece_type != PieceType.PAWN:
            return False
        ep = self.board.en_passant
        if ep.target_square is None or ep.capture_square is None or ep.pawn_piece_id is None:
            return False
        if target != ep.target_square:
            return False
        direction = -1 if attacker.color == Color.WHITE else 1
        if target.row - source.row != direction or abs(target.col - source.col) != 1:
            return False
        defender = self.board.get_piece(ep.pawn_piece_id)
        if defender is None or defender.color == attacker.color or defender.piece_type != PieceType.PAWN:
            return False
        return defender.probability_at(ep.capture_square) > EPSILON

    def _remove_branch(
        self,
        piece_id: str,
        square: Position,
        reason: str,
        events: List[str],
    ) -> bool:
        """Remove one branch and normalize; used by capture and entanglement effects."""
        piece = self.board.get_piece(piece_id)
        if piece is None:
            return False
        removed = remove_branch_and_normalize(piece, square)
        if removed <= EPSILON:
            return False
        if piece.is_eliminated():
            events.append(
                f"Removed {piece_id}@{square.to_algebraic()} ({removed:.3f}) via {reason}; piece eliminated."
            )
        else:
            validate_piece(piece)
            events.append(
                f"Removed {piece_id}@{square.to_algebraic()} ({removed:.3f}) via {reason}; normalized piece."
            )
        self._update_winner()
        return True

    def _remove_branch_callback(
        self,
        piece_id: str,
        square: Position,
        reason: str,
        events: Optional[List[str]] = None,
    ) -> bool:
        """Entanglement callback; refuses to remove a piece's last branch."""
        piece = self.board.get_piece(piece_id)
        if piece is None or piece.probability_at(square) <= EPSILON:
            return False
        other_mass = sum(
            probability for sq, probability in piece.branches.items() if sq != square
        )
        if other_mass <= EPSILON:
            return False
        target_events = events if events is not None else []
        return self._remove_branch(piece_id, square, reason, target_events)

    def _auto_promote_if_needed(self, piece_id: str, events: List[str]) -> Optional[str]:
        """Auto-promote pawn branches reaching back rank into a new queen identity."""
        piece = self.board.get_piece(piece_id)
        if piece is None or piece.piece_type != PieceType.PAWN:
            return None

        promotion_row = 0 if piece.color == Color.WHITE else 7
        if not any(square.row == promotion_row for square in piece.branches):
            return None

        first_square = next(iter(piece.branches.keys()))
        new_piece_id = self.board._next_piece_id(PieceType.QUEEN, piece.color, first_square)
        promoted = QuantumPiece(
            piece_id=new_piece_id,
            piece_type=PieceType.QUEEN,
            color=piece.color,
            origin=piece.origin,
            branches=dict(piece.branches),
            has_moved=True,
            promoted_from=PieceType.PAWN,
        )
        self.board.pieces[new_piece_id] = promoted
        self.board.remove_piece(piece.piece_id)
        self.entanglement.transfer_piece_links(piece.piece_id, new_piece_id)
        validate_piece(promoted)
        events.append(f"Auto-promotion: {piece.piece_id} -> {new_piece_id} (queen).")
        return new_piece_id

    def _en_passant_after_classical_move(
        self,
        piece: QuantumPiece,
        source: Position,
        target: Position,
    ) -> Optional[Tuple[Position, Position, str]]:
        """Return en-passant metadata to set after a committed move."""
        if piece.piece_type != PieceType.PAWN:
            return None
        if abs(target.row - source.row) != 2:
            return None
        middle = Position((source.row + target.row) // 2, source.col)
        return (middle, target, piece.piece_id)

    def _complete_turn(
        self,
        *,
        notation: str,
        events: List[str],
        en_passant_data: Optional[Tuple[Position, Position, str]],
    ) -> None:
        """Finalize one full turn: log notation, update en passant, switch side to move."""
        self.board.move_log.append(notation)
        self.board.en_passant.clear()
        if en_passant_data is not None:
            target_square, capture_square, pawn_piece_id = en_passant_data
            self.board.en_passant.target_square = target_square
            self.board.en_passant.capture_square = capture_square
            self.board.en_passant.pawn_piece_id = pawn_piece_id
            events.append(
                f"En passant enabled on {target_square.to_algebraic()} against pawn {pawn_piece_id}."
            )

        previous_turn = self.board.turn
        self.board.turn = _opponent(self.board.turn)
        if previous_turn == Color.BLACK:
            self.board.move_number += 1
        self._update_winner()
        self.entanglement.prune_stale_rules()

    def _update_winner(self) -> None:
        """End condition: game ends once a side's king existence probability reaches zero."""
        white_kings = [
            piece for piece in self.board.pieces.values() if piece.piece_type == PieceType.KING and piece.color == Color.WHITE
        ]
        black_kings = [
            piece for piece in self.board.pieces.values() if piece.piece_type == PieceType.KING and piece.color == Color.BLACK
        ]

        # Test fixtures and puzzle positions may intentionally omit kings.
        if not white_kings or not black_kings:
            self.board.winner = None
            return

        white_king_p = sum(piece.existence_probability() for piece in white_kings)
        black_king_p = sum(piece.existence_probability() for piece in black_kings)
        if white_king_p <= EPSILON and black_king_p <= EPSILON:
            self.board.winner = None
        elif white_king_p <= EPSILON:
            self.board.winner = Color.BLACK
        elif black_king_p <= EPSILON:
            self.board.winner = Color.WHITE
