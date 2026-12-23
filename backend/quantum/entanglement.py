"""Entanglement bookkeeping and observation-triggered effects."""

from __future__ import annotations

from typing import Callable, List, Sequence, Set, Tuple

from backend.quantum.board import QuantumBoard
from backend.quantum.constants import EPSILON
from backend.quantum.models import EntanglementRule
from backend.state import Position


class EntanglementManager:
    """Maintains conditional links between observations and branch removals."""

    def __init__(self, board: QuantumBoard):
        self.board = board

    def register_pass_through_dependency(
        self,
        *,
        blocker_piece_id: str,
        blocker_square: Position,
        mover_piece_id: str,
        pass_square: Position,
        blocked_square: Position,
        include_absent: bool = True,
    ) -> None:
        """Register the standard two-way dependency from a pass-through split.

        - If blocker is observed present: mover's pass branch is removed.
        - If `include_absent` and blocker is observed absent: mover's blocked branch is removed.
        """
        rules_to_add = [
            EntanglementRule(
                trigger_piece_id=blocker_piece_id,
                trigger_square=blocker_square,
                trigger_present=True,
                affected_piece_id=mover_piece_id,
                affected_square=pass_square,
                reason="pass-through blocker present",
            )
        ]
        if include_absent:
            rules_to_add.append(
                EntanglementRule(
                    trigger_piece_id=blocker_piece_id,
                    trigger_square=blocker_square,
                    trigger_present=False,
                    affected_piece_id=mover_piece_id,
                    affected_square=blocked_square,
                    reason="pass-through blocker absent",
                )
            )
        self._append_unique_rules(rules_to_add)

    def register_paired_branches(
        self,
        *,
        piece_a_id: str,
        piece_a_primary: Position,
        piece_a_secondary: Position,
        piece_b_id: str,
        piece_b_primary: Position,
        piece_b_secondary: Position,
        reason: str = "split castling",
    ) -> None:
        """Register two-way links for correlated two-branch states.

        Enforces:
            piece_a@primary   <=> piece_b@primary
            piece_a@secondary <=> piece_b@secondary
        """
        rules_to_add = [
            EntanglementRule(
                trigger_piece_id=piece_a_id,
                trigger_square=piece_a_primary,
                trigger_present=True,
                affected_piece_id=piece_b_id,
                affected_square=piece_b_secondary,
                reason=f"{reason} present",
            ),
            EntanglementRule(
                trigger_piece_id=piece_a_id,
                trigger_square=piece_a_primary,
                trigger_present=False,
                affected_piece_id=piece_b_id,
                affected_square=piece_b_primary,
                reason=f"{reason} absent",
            ),
            EntanglementRule(
                trigger_piece_id=piece_a_id,
                trigger_square=piece_a_secondary,
                trigger_present=True,
                affected_piece_id=piece_b_id,
                affected_square=piece_b_primary,
                reason=f"{reason} present",
            ),
            EntanglementRule(
                trigger_piece_id=piece_a_id,
                trigger_square=piece_a_secondary,
                trigger_present=False,
                affected_piece_id=piece_b_id,
                affected_square=piece_b_secondary,
                reason=f"{reason} absent",
            ),
            EntanglementRule(
                trigger_piece_id=piece_b_id,
                trigger_square=piece_b_primary,
                trigger_present=True,
                affected_piece_id=piece_a_id,
                affected_square=piece_a_secondary,
                reason=f"{reason} present",
            ),
            EntanglementRule(
                trigger_piece_id=piece_b_id,
                trigger_square=piece_b_primary,
                trigger_present=False,
                affected_piece_id=piece_a_id,
                affected_square=piece_a_primary,
                reason=f"{reason} absent",
            ),
            EntanglementRule(
                trigger_piece_id=piece_b_id,
                trigger_square=piece_b_secondary,
                trigger_present=True,
                affected_piece_id=piece_a_id,
                affected_square=piece_a_primary,
                reason=f"{reason} present",
            ),
            EntanglementRule(
                trigger_piece_id=piece_b_id,
                trigger_square=piece_b_secondary,
                trigger_present=False,
                affected_piece_id=piece_a_id,
                affected_square=piece_a_secondary,
                reason=f"{reason} absent",
            ),
        ]
        self._append_unique_rules(rules_to_add)

    def register_rules(self, rules: Sequence[EntanglementRule]) -> None:
        """Register pre-built entanglement rules, skipping duplicates."""
        self._append_unique_rules(rules)

    def _append_unique_rules(self, rules_to_add: Sequence[EntanglementRule]) -> None:
        for candidate in rules_to_add:
            exists = any(
                rule.trigger_piece_id == candidate.trigger_piece_id
                and rule.trigger_square == candidate.trigger_square
                and rule.trigger_present == candidate.trigger_present
                and rule.affected_piece_id == candidate.affected_piece_id
                and rule.affected_square == candidate.affected_square
                for rule in self.board.entanglement_rules
            )
            if not exists:
                self.board.entanglement_rules.append(candidate)

    def resolve_observation(
        self,
        *,
        trigger_piece_id: str,
        trigger_square: Position,
        observed_present: bool,
        remove_branch: Callable[[str, Position, str], bool],
        events: List[str],
        implied: Sequence[tuple[str, Position, bool]] = (),
    ) -> None:
        """Apply rules from one observation, including chain cascades."""
        queue: List[Tuple[str, Position, bool]] = [
            (trigger_piece_id, trigger_square, observed_present),
            *implied,
        ]
        processed: Set[Tuple[str, Position, bool]] = set()

        while queue:
            current_piece_id, current_square, current_present = queue.pop(0)
            event_key = (current_piece_id, current_square, current_present)
            if event_key in processed:
                continue
            processed.add(event_key)

            matching_rules = [
                rule
                for rule in self.board.entanglement_rules
                if rule.trigger_piece_id == current_piece_id
                and rule.trigger_square == current_square
                and rule.trigger_present == current_present
            ]

            for rule in matching_rules:
                removed = remove_branch(
                    rule.affected_piece_id,
                    rule.affected_square,
                    (
                        f"entanglement ({rule.reason}) from "
                        f"{current_piece_id}@{current_square.to_algebraic()}"
                    ),
                )
                if not removed:
                    continue

                events.append(
                    "Entanglement removed "
                    f"{rule.affected_piece_id}@{rule.affected_square.to_algebraic()} "
                    f"due to observation of {current_piece_id}@{current_square.to_algebraic()}="
                    f"{'present' if current_present else 'absent'}."
                )

                # Branch removal implies the affected branch is absent, which can
                # trigger downstream entanglement rules.
                queue.append((rule.affected_piece_id, rule.affected_square, False))

                # If the affected piece has collapsed to one deterministic branch,
                # propagate that implied present-state through the chain too.
                affected_piece = self.board.get_piece(rule.affected_piece_id)
                if affected_piece and len(affected_piece.branches) == 1:
                    only_square, only_probability = next(iter(affected_piece.branches.items()))
                    if only_probability >= 1.0 - EPSILON:
                        queue.append((rule.affected_piece_id, only_square, True))

        # Drop links involving pieces settled down to a single branch during this
        # observation so stale rules cannot fire later (e.g. after a new pass-through).
        settled_piece_ids: Set[str] = set()
        for piece_id, _, _ in processed:
            piece = self.board.get_piece(piece_id)
            if piece is not None and len(piece.branches) == 1:
                settled_piece_ids.add(piece_id)
        if settled_piece_ids:
            self.board.entanglement_rules = [
                rule
                for rule in self.board.entanglement_rules
                if rule.trigger_piece_id not in settled_piece_ids
                and rule.affected_piece_id not in settled_piece_ids
            ]

        self.prune_stale_rules()

    def retarget_branch(
        self,
        piece_id: str,
        old_square: Position,
        new_square: Position,
    ) -> None:
        """Retarget links when a linked branch relocates intact to an empty square."""
        if old_square == new_square:
            return
        deduped: List[EntanglementRule] = []
        seen: Set[Tuple[str, Position, bool, str, Position]] = set()
        for rule in self.board.entanglement_rules:
            if rule.trigger_piece_id == piece_id and rule.trigger_square == old_square:
                rule.trigger_square = new_square
            if rule.affected_piece_id == piece_id and rule.affected_square == old_square:
                rule.affected_square = new_square
            key = (
                rule.trigger_piece_id,
                rule.trigger_square,
                rule.trigger_present,
                rule.affected_piece_id,
                rule.affected_square,
            )
            if key not in seen:
                seen.add(key)
                deduped.append(rule)
        self.board.entanglement_rules = deduped

    def drop_branch_links(self, piece_id: str, square: Position) -> None:
        """Drop links referencing one branch when it splits, divides, or merges."""
        self.board.entanglement_rules = [
            rule
            for rule in self.board.entanglement_rules
            if not (
                (rule.trigger_piece_id == piece_id and rule.trigger_square == square)
                or (rule.affected_piece_id == piece_id and rule.affected_square == square)
            )
        ]

    def transfer_piece_links(self, old_piece_id: str, new_piece_id: str) -> None:
        """Retarget links when promotion replaces a piece identity."""
        for rule in self.board.entanglement_rules:
            if rule.trigger_piece_id == old_piece_id:
                rule.trigger_piece_id = new_piece_id
            if rule.affected_piece_id == old_piece_id:
                rule.affected_piece_id = new_piece_id

    def prune_stale_rules(self) -> None:
        """Drop links whose trigger/affected branch no longer exists."""
        fresh_rules: List[EntanglementRule] = []
        for rule in self.board.entanglement_rules:
            trigger_piece = self.board.get_piece(rule.trigger_piece_id)
            affected_piece = self.board.get_piece(rule.affected_piece_id)
            if not trigger_piece or not affected_piece:
                continue
            if trigger_piece.probability_at(rule.trigger_square) <= EPSILON:
                continue
            if affected_piece.probability_at(rule.affected_square) <= EPSILON:
                continue
            fresh_rules.append(rule)
        self.board.entanglement_rules = fresh_rules
