# Quantum Chess Rules

> *A Stochastic Simulation of Probabilistic States*

---

## Table of Contents

1. [Overview](#overview)
2. [Formal Definitions](#formal-definitions)
3. [Piece States and Constraints](#piece-states-and-constraints)
4. [Move Types](#move-types)
   - [Classical Move](#classical-move)
   - [Split Move](#split-move)
   - [Merge Move](#merge-move)
5. [Capture Procedure](#capture-procedure)
   - [Step 1 — Observe the Attacker](#step-1--observe-the-attacker)
   - [Step 2 — Observe the Path](#step-2--observe-the-path)
   - [Step 3 — Observe the Defender](#step-3--observe-the-defender)
   - [Collapse Rule](#collapse-rule)
   - [Pawn Captures](#pawn-captures)
6. [Passing Through Superposed Pieces](#passing-through-superposed-pieces)
   - [Single Blocker](#single-blocker)
   - [Multiple Blockers](#multiple-blockers)
   - [Global Normalisation](#global-normalisation)
7. [Entanglement](#entanglement)
8. [Special Piece Rules](#special-piece-rules)
   - [Kings](#kings)
   - [Pawns](#pawns)
   - [Castling](#castling)
   - [En Passant](#en-passant)
   - [Pawn Promotion](#pawn-promotion)

---

## Overview

Quantum Chess is a variant of classical chess that introduces **randomness and state uncertainty** inspired by quantum mechanics. Its key characteristics are:

- Pieces exist in **probabilistic states** — a piece may simultaneously occupy multiple squares, each with an associated probability.
- **Multiple possible board states** co-exist at any given time.
- The game can only be played on a computer; a physical board cannot represent superposed positions.

Quantum Chess has never been a widely adopted variant, partly because its rules have differed across implementations and have never been fully documented. This document provides both plain-language rules and their formal mathematical definitions.

---

## Formal Definitions

Let $\mathcal{B}$ be the set of all 64 board squares. A **piece** is any one of the 32 starting chessmen, uniquely identified by colour, type, and origin. Each piece $X$ is associated with a **state distribution**:

$$\mathcal{S}(X) = \{(s_i,\ p_i) \mid s_i \in \mathcal{B},\ p_i \in (0,\ 1]\}$$

Each pair $(s_i, p_i)$ is called a **branch** of $X$, interpreted as "$X$ occupies square $s_i$ with probability $p_i$."

The marginal probability of piece $X$ being at square $s$ is:

$$P(X \in s) = \begin{cases} p_i & \text{if } (s,\ p_i) \in \mathcal{S}(X) \\ 0 & \text{otherwise} \end{cases}$$

The **existence probability** of $X$ is:

$$P(X\ \text{exists}) = \sum_{(s_i,\ p_i)\,\in\,\mathcal{S}(X)} p_i$$

Two pieces $X$ and $Y$ are **entangled** when their probability distributions are not independent — an observation on one alters the state of the other. This is tracked via an entanglement graph $\mathcal{E}$, detailed in [Entanglement](#entanglement).

> **Notation note.** Throughout this document, $X$ and $Y$ denote arbitrary pieces; $\alpha$ and $\beta$ denote pieces in the context of passing-through moves; $s, t, o, d$ denote squares; $p, q$ denote probability values.

---

## Piece States and Constraints

### Conservation of Probability

Unlike a standard probability distribution, piece probabilities do **not** normalise to 1 across all pieces — they normalise to 1 **per piece**. The total percentage of all branches of the same piece must always sum to exactly 100%:

$$\sum_{(s_i,\ p_i)\,\in\,\mathcal{S}(X)} p_i = 1 \qquad \forall\ X$$

This invariant must hold at all times. Any operation that removes a branch triggers **global normalisation** of the remaining branches (see [Global Normalisation](#global-normalisation)).

### Initial State

All pieces begin the game in **classical state** — a single branch at full probability:

$$\mathcal{S}(X) = \{(s_0,\ 1)\} \qquad \forall\ X$$

where $s_0$ is the piece's standard starting square.

### Minimum Branch Probability

To prevent indefinitely small fragments, every branch must maintain a minimum probability:

$$p_i \geq p_{\min} = \frac{1}{8} = 12.5\%$$

Any operation that would produce a branch with $p_i < p_{\min}$ is **illegal**. This means a piece can be split at most three times from its starting state:

$$1 \xrightarrow{\text{split}} \frac{1}{2},\frac{1}{2} \xrightarrow{\text{split one copy}} \frac{1}{4},\frac{1}{4},\frac{1}{2} \xrightarrow{\text{split again}} \frac{1}{8},\frac{1}{8},\frac{1}{4},\frac{1}{2}$$

At $\frac{1}{8}$, a branch has reached the minimum and **cannot be split further**.

---

## Move Types

On each turn, the active player performs exactly one of the following move types.

### Classical Move

A classical move relocates one branch of a piece to a new square, following standard chess movement rules. Given branch $(s, p) \in \mathcal{S}(X)$ moving to empty square $t$:

$$\mathcal{S}'(X) = \bigl(\mathcal{S}(X) \setminus \{(s,\ p)\}\bigr) \cup \{(t,\ p)\}$$

The branch probability $p$ is **unchanged**. All other branches of $X$ are unaffected. The conservation constraint is trivially preserved.

> **How to perform:** Select "Classic" mode, click the piece, then click a highlighted destination square.

---

### Split Move

A split move sends one branch of a piece in two legal directions simultaneously, creating two new branches each with half the original branch's probability.

Given branch $(s, p) \in \mathcal{S}(X)$ splitting to legal empty squares $t_1$ and $t_2$:

$$\mathcal{S}'(X) = \bigl(\mathcal{S}(X) \setminus \{(s,\ p)\}\bigr) \cup \left\{\Bigl(t_1,\ \tfrac{p}{2}\Bigr),\ \Bigl(t_2,\ \tfrac{p}{2}\Bigr)\right\}$$

**Legality constraint — minimum probability:**

$$\frac{p}{2} \geq \frac{1}{8} \implies p \geq \frac{1}{4}$$

A branch may only be split if its probability is at least 25%. A branch at exactly 12.5% **cannot be split**.

**Conservation check:**

$$\sum \mathcal{S}'(X) = \sum \mathcal{S}(X) - p + \frac{p}{2} + \frac{p}{2} = \sum \mathcal{S}(X) \checkmark$$

Additional rules:

- **Neither destination may be a capture** — both $t_1$ and $t_2$ must be empty.
- The two resulting branches are **entangled** with each other by definition — they belong to the same piece, so an observation confirming one location eliminates the other.

> **How to perform:** Select "Split" mode, click the piece, then click two distinct highlighted destination squares.

---

### Merge Move

A merge move recombines two branches of the **same original piece** that both have a legal move to a shared empty destination square $t$.

Given branches $(s_1, p_1)$ and $(s_2, p_2)$ of piece $X$, both legally able to reach empty square $t$:

$$\mathcal{S}'(X) = \bigl(\mathcal{S}(X) \setminus \{(s_1,\ p_1),\,(s_2,\ p_2)\}\bigr) \cup \{(t,\ p_1 + p_2)\}$$

**Conservation check:**

$$\sum \mathcal{S}'(X) = \sum \mathcal{S}(X) - p_1 - p_2 + (p_1 + p_2) = \sum \mathcal{S}(X) \checkmark$$

**Implicit merge via classical move.** If a branch $(s_1, p_1)$ moves classically to square $s_2$ where another branch $(s_2, p_2)$ of the same piece already resides, an implicit merge occurs automatically:

$$\mathcal{S}'(X) = \bigl(\mathcal{S}(X) \setminus \{(s_1,\ p_1),\,(s_2,\ p_2)\}\bigr) \cup \{(s_2,\ p_1 + p_2)\}$$

**Restrictions:**

- Only branches of the **same original piece** may merge. Two different knights of the same colour, for example, are distinct pieces and cannot merge.
- The target square must be **empty** (or occupied by the merging piece's own branch — see implicit merge above). Merging is never a capturing move.

> **How to perform:** Select "Merge" mode. All pieces with at least two branches sharing a reachable common square will be highlighted. Select two branches, then select the shared destination.

---

## Capture Procedure

Captures follow a **sequential three-step observation process**. Each step may terminate the procedure early. Importantly, **every piece observed during this process collapses to a single branch** — this is the collapse rule, detailed below.

For a capture attempt where attacker $A$ at branch $(s, p_A)$ attempts to capture defender $D$ at branch $(t, p_D)$:

### Step 1 — Observe the Attacker

Sample an observation for the attacker:

$$O_A \sim \text{Bernoulli}(p_A), \quad P(O_A = 1) = p_A, \quad P(O_A = 0) = 1 - p_A$$

- **If $O_A = 0$:** The attacker is not at $s$. The branch $(s, p_A)$ is removed, global normalisation applies to $A$. The capture **fails**. Turn ends.
- **If $O_A = 1$:** The attacker is confirmed at $s$. Proceed to Step 2.

### Step 2 — Observe the Path

This step applies only to **sliding pieces** (rooks, bishops, queens) whose path from $s$ to $t$ passes through intermediate squares. For each intermediate square $m_k$ occupied by any piece $B_k$ with $P(B_k \in m_k) = q_k > 0$:

$$O_{B_k} \sim \text{Bernoulli}(q_k)$$

- **If any $O_{B_k} = 1$:** A blocking piece is confirmed on the path. The path is **obstructed**. The capture **fails**. Turn ends. All observed pieces still collapse (see Collapse Rule).
- **If all $O_{B_k} = 0$:** The path is clear. Proceed to Step 3.

For knights and pawns, there are no intermediate squares — Step 2 is skipped.

### Step 3 — Observe the Defender

Sample an observation for the defender:

$$O_D \sim \text{Bernoulli}(p_D), \quad P(O_D = 1) = p_D, \quad P(O_D = 0) = 1 - p_D$$

- **If $O_D = 0$:** The defender is not at $t$ — the square is empty. The attacker **moves** to $t$ (the square was empty, so this is just a classical move). Global normalisation applies to $D$.
- **If $O_D = 1$:** The defender is confirmed at $t$. The **capture succeeds** — $D$'s branch at $t$ is removed, and $A$ moves to $t$.

### Collapse Rule

Every piece whose observation is sampled during a capture procedure **collapses to a single branch**. For a piece $X$ observed at square $s$:

$$O_X = 1 \implies \mathcal{S}'(X) = \{(s,\ 1)\}$$

$$O_X = 0 \implies \mathcal{S}'(X) = \mathcal{S}(X) \setminus \{(s,\ p_s)\} \quad \text{then global normalisation}$$

This applies to the attacker, all path pieces, and the defender — regardless of whether the capture ultimately succeeds.

**Overall probability of a successful capture** (sliding piece, single intermediate blocker $B$):

$$P(\text{capture}) = p_A \cdot (1 - q_B) \cdot p_D$$

For a non-sliding piece (no path blockers):

$$P(\text{capture}) = p_A \cdot p_D$$

---

### Pawn Captures

Pawn captures are a special case of Step 3. Because a pawn's diagonal move is **only legal if it captures** — it may not move diagonally to an empty square — the defender must be definitively present at the target. If $O_D = 0$ (the target square is empty), the pawn's move is **illegal** and the attacker branch is removed (not moved). Global normalisation applies to the pawn afterward.

Full pawn capture outcomes for pawn $A$ at $(s, p_A)$ capturing target $D$ at $(t, p_D)$:

| $O_A$ | $O_D$ | Outcome |
|:---:|:---:|---|
| 0 | — | Pawn branch at $s$ removed; $D$ unchanged. |
| 1 | 0 | Pawn collapses to $s$ at 100%; pawn branch removed (illegal move); $D$ branch at $t$ removed and $D$ normalised. |
| 1 | 1 | Capture succeeds: pawn collapses to $s$, moves to $t$; $D$ branch at $t$ removed and $D$ normalised. |

$$P(\text{pawn capture succeeds}) = p_A \cdot p_D$$

---

## Passing Through Superposed Pieces

When a piece moves along a path that passes through a square occupied by a piece in superposition, the moving piece **cannot simply pass through** — it must split based on whether the blocking piece is present.

### Single Blocker

Let piece $\alpha$ at branch $(o, p_\alpha)$ attempt to move to destination $d$, passing through square $m$ where piece $\beta$ has $P(\beta \in m) = q$.

The move is only possible if $\beta$ is *not* at $m$. The branch $(o, p_\alpha)$ splits:

$$\mathcal{S}'(\alpha) = \bigl(\mathcal{S}(\alpha) \setminus \{(o,\ p_\alpha)\}\bigr) \cup \{(d,\ p_\alpha^{\,\text{pass}}),\ (o,\ p_\alpha^{\,\text{block}})\}$$

where the two resulting branches have probabilities:

$$p_\alpha^{\,\text{pass}} = p_\alpha \cdot (1 - q) \qquad \text{(passed through — } \beta \text{ was not blocking)}$$

$$p_\alpha^{\,\text{block}} = p_\alpha \cdot q \qquad \text{(stayed — } \beta \text{ was blocking)}$$

**Conservation check:**

$$p_\alpha^{\,\text{pass}} + p_\alpha^{\,\text{block}} = p_\alpha(1-q) + p_\alpha q = p_\alpha \checkmark$$

**Minimum probability constraint:** Both resulting branches must satisfy $p \geq \frac{1}{8}$:

$$p_\alpha(1 - q) \geq \frac{1}{8} \quad \text{and} \quad p_\alpha \cdot q \geq \frac{1}{8}$$

If either branch would fall below $p_{\min}$, the pass-through move is **illegal**.

### Multiple Blockers

If $\alpha$ must pass through $n$ squares $m_1, m_2, \ldots, m_n$ occupied by pieces $\beta_1, \beta_2, \ldots, \beta_n$ with respective probabilities $q_1, q_2, \ldots, q_n$, the probability of the branch that successfully reaches $d$ is:

$$p_\alpha^{\,\text{pass}} = p_\alpha \cdot \prod_{k=1}^{n} (1 - q_k)$$

At each step $k$, the **blocked portion** at $m_k$ is:

$$p_\alpha^{(k)\,\text{block}} = p_\alpha \cdot \left(\prod_{j=1}^{k-1}(1 - q_j)\right) \cdot q_k$$

This represents the probability of having cleared blockers $\beta_1, \ldots, \beta_{k-1}$ but being stopped by $\beta_k$. All blocked branches remain at their respective $m_k$ squares. The sum of all branches is conserved:

$$p_\alpha^{\,\text{pass}} + \sum_{k=1}^{n} p_\alpha^{(k)\,\text{block}} = p_\alpha \cdot \prod_{k=1}^{n}(1-q_k) + p_\alpha \sum_{k=1}^{n} q_k \prod_{j=1}^{k-1}(1-q_j) = p_\alpha \checkmark$$

> *Example: With two blockers at $q_1 = 0.5$ and $q_2 = 0.5$, the passing probability is $p_\alpha \cdot 0.5 \cdot 0.5 = 0.25\,p_\alpha$, the branch blocked at $m_1$ has probability $0.5\,p_\alpha$, and the branch blocked at $m_2$ has probability $0.25\,p_\alpha$. Total: $0.25 + 0.50 + 0.25 = 1.00$, times $p_\alpha$. $\checkmark$*

**No normalisation occurs** from pass-through splits alone. The probability is simply distributed across branches. Normalisation only occurs when a branch is **removed** by an observation.

---

### Global Normalisation

Whenever a branch is **removed** — due to a failed observation, a blocked capture, or measurement — the remaining branches of that piece are rescaled so that $\sum p_i = 1$ is restored.

Let $\mathcal{S}(X) = \{(s_j, p_j)\}$ and suppose branch $(s_r, p_r)$ is removed. The new probabilities of all remaining branches are:

$$p'_j = \frac{p_j}{1 - p_r} \qquad \forall\ j \neq r$$

**Verification:**

$$\sum_{j \neq r} p'_j = \frac{1}{1 - p_r} \sum_{j \neq r} p_j = \frac{1 - p_r}{1 - p_r} = 1 \checkmark$$

**Two-branch special case.** If $\mathcal{S}(X) = \{(s, p),\ (s', 1-p)\}$ and the branch at $s$ is removed:

$$p'_{s'} = \frac{1 - p}{1 - p} = 1 \implies \mathcal{S}'(X) = \{(s',\ 1)\}$$

The piece collapses to a classical single-location state at $s'$.

**Triggers for global normalisation:**

- Attacker branch fails ($O_A = 0$) → normalise attacker
- Path blocker branch fails ($O_{B_k} = 0$) → normalise blocker $B_k$
- Defender branch removed by capture → normalise defender
- Any branch reduced below $p_{\min}$ — the operation causing it is illegal and should not be permitted

---

## Entanglement

The branching created by pass-through moves introduces **entanglement** — a correlation between branches of $\alpha$ and the state of the blocking piece $\beta$.

After $\alpha$ passes through $m$ (where $\beta$ has probability $q$), the two branches of $\alpha$ are **conditionally exclusive** given $\beta$'s state:

$$O_\beta = 1\ (\beta \text{ is at } m) \implies \text{remove branch } (d,\ p_\alpha(1-q))\ \text{from }\alpha$$

$$O_\beta = 0\ (\beta \text{ is not at } m) \implies \text{remove branch } (o,\ p_\alpha \cdot q)\ \text{from }\alpha$$

In both cases, global normalisation of $\alpha$ follows.

**Entanglement chains.** Pieces can be entangled with multiple other pieces simultaneously. Observing one piece anywhere in the chain can cascade through all entangled pieces, causing large-scale board-state changes in a single step.

**Self-entanglement.** All branches of the same piece are always entangled with one another — confirming a piece at branch $s_i$ removes all other branches $(s_j, p_j)$ for $j \neq i$ and sets $p_i = 1$.

---

## Special Piece Rules

### Kings

Kings obey all general rules with the following specific constraints:

**Splitting.** Kings may split, but each resulting branch must meet a higher minimum:

$$\frac{p}{2} \geq \frac{1}{4} = 25\% \implies p \geq \frac{1}{2}$$

A king branch may only be split if its probability is at least 50%. This means a king can exist in at most **two branches simultaneously** before the minimum is reached.

**No merging.** Kings may **not** perform merge moves. A king in superposition cannot recombine its branches voluntarily.

**Win condition.** The game ends when all branches of a player's king are eliminated:

$$P(\text{king exists}) = \sum_{(s_i,\ p_i)\,\in\,\mathcal{S}(\text{king})} p_i = 0$$

As long as $P(\text{king exists}) > 0$ — regardless of how small — the game continues. There is no concept of check or checkmate; a player loses only when their king's existence probability reaches exactly zero.

> *Strategic note: Splitting the king distributes elimination risk across two branches. Each branch lost reduces $P(\text{king exists})$ proportionally. Once $P = 0$, the game ends immediately.*

---

### Pawns

Pawns obey standard chess movement rules with the following additions:

**Forward movement.** A pawn may not move forward (non-capture) into a square that is occupied by any branch of any piece with $p > 0$. Unlike other pieces, pawns cannot pass through or move to a probabilistically occupied square — the forward square must be completely empty.

**Captures.** Pawn diagonal captures follow the dual-observation rule described in [Pawn Captures](#pawn-captures). A pawn may only move diagonally if it captures; an empty diagonal target square makes the diagonal move illegal.

---

### Castling

Castling follows classical chess rules with the following adaptations:

- A king may castle as long as it has not previously made any move, regardless of whether it is currently under attack (since check does not apply).
- Castling may constitute one branch of a **split move**, provided neither destination square is occupied and the two resulting branches do not conflict.

When castling is one branch of a king split from $(e1, p)$:

$$\mathcal{S}'(\text{king}) = \left\{\Bigl(g1,\ \tfrac{p}{2}\Bigr),\ \Bigl(c_2,\ \tfrac{p}{2}\Bigr)\right\}$$

$$\mathcal{S}'(\text{rook}) = \left\{\Bigl(f1,\ \tfrac{p}{2}\Bigr),\ \Bigl(h1,\ \tfrac{p}{2}\Bigr)\right\} \quad \text{(castled copy at } f1 \text{; stationary copy at } h1 \text{)}$$

The king and the involved rook both enter superposition as a result.

---

### En Passant

En passant is legal and follows classical chess rules. The dual-observation procedure from [Pawn Captures](#pawn-captures) applies identically.

Let $p_A = P(\text{capturing pawn} \in s_A)$ and $p_D = P(\text{target pawn} \in s_D)$ (the square the target pawn passed through). Observations proceed:

$$O_A \sim \text{Bernoulli}(p_A), \qquad O_D \sim \text{Bernoulli}(p_D) \text{ (only if } O_A = 1\text{)}$$

$$P(\text{en passant succeeds}) = p_A \cdot p_D$$

| $O_A$ | $O_D$ | Result |
|:---:|:---:|---|
| 0 | — | Attacker branch removed and normalised; target unchanged. |
| 1 | 0 | Attacker collapses to $s_A$; target branch at $s_D$ removed and normalised. Pawn move is illegal (empty square) — attacker stays. |
| 1 | 1 | En passant succeeds; attacker collapses and advances; target collapses and is captured. |

---

### Pawn Promotion

When a pawn branch $(s, p) \in \mathcal{S}(\text{pawn})$ reaches the back rank, it is **automatically promoted to a queen**. No piece selection is available in the current implementation.

Promotion creates a **new, independent piece** — the queen — with initial state derived from the promoting branch:

$$\mathcal{S}(\text{queen}_{\text{new}}) = \{(s,\ p)\} \cup \text{(remaining superposed branches of the original pawn)}$$

All entanglement links the pawn held are **transferred** to the new queen:

$$\mathcal{E}[\text{queen}_{\text{new}}] \leftarrow \mathcal{E}[\text{pawn}]$$

**Consequences:**

- If a future observation on an entangled piece would have removed the pawn, the promoted **queen is removed instead**.
- The promoted queen is a **distinct piece** from any other queen and from its pawn origin. It **cannot merge** with any remaining pawn branches of the same original pawn — those are a different piece type.
- The original pawn ceases to exist as a pawn; any remaining branches it had are now branches of the promoted queen.
