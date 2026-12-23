
---
# ♟️ Quantum Chess

*A Quantum-Inspired Stochastic Chess Simulation*
> **Course:** CSE 4550 – Simulation & Modeling
---

## 📌 Overview

**Quantum Chess** is a quantum-inspired, stochastic reimagining of classical chess designed to demonstrate key **simulation and modeling concepts**.

Unlike traditional chess—which is fully deterministic—this project introduces **probability, uncertainty, and random state evolution**. Pieces may exist in multiple possible positions simultaneously, and outcomes are resolved probabilistically when interactions occur.

⚠️ This project does **not** simulate real quantum mechanics. Instead, it uses *quantum concepts as metaphors* to build an intuitive and educational stochastic simulation system.

---

## 🚀 Quick Start

On Linux or macOS, with Git and Python 3.10, 3.11, 3.12 or 3.13 installed (`python3 --version` shows yours):

```bash
git clone https://github.com/tashobi02/QuantumChess.git
cd QuantumChess
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python main.py
```

For Windows, or if a step fails, follow the [Setup Instructions](#setup-instructions). Then read [How to Play](#how-to-play): split and merge moves are not in normal chess.

---

## 🎯 Motivation

Real-world systems are rarely deterministic. From network traffic to physical systems, uncertainty is the rule—not the exception.

This project demonstrates how:

* Uncertainty can be modeled computationally
* Multiple system states can coexist
* Probabilistic outcomes can be resolved through simulation
* Complex interactions can be handled using event-driven logic

Chess provides a familiar framework, allowing the focus to remain on **modeling techniques rather than rules**.

---

## 🧠 Core Concepts (Quantum-Inspired)

### Superposition

A single chess piece can exist in multiple possible positions at once, each with an associated probability.

**Simulation view:**
One piece → multiple state possibilities

Example:

* Knight at c5 → 50%
* Knight at d4 → 50%

---

### Measurement (State Collapse)

When a capture is attempted, the squares involved are observed. Each one turns out to be occupied (the piece collapses onto that square) or empty (the piece loses that branch and keeps its others).

**Simulation view:**
Uncertainty resolves when an observable event happens.

---

### Entanglement

Two pieces can share a linked probabilistic state. Observing one piece can immediately change the other.

**Simulation view:**
State dependency between entities, modeled as conditional links between branches.

---

### Interference

Two branches of the same piece can merge on one square, and their probabilities add up.

Example:

* Bishop at b6 → 50%
* Bishop at g7 → 50%
* Both merge at d4 → 100%

---

## 🛠️ Simulation & Modeling Techniques Used

* **Stochastic Simulation** – probabilistic move resolution
* **State Space Modeling** – each piece holds a probability distribution over squares
* **Probability Distributions** – piece position likelihoods
* **Monte Carlo Methods** – random collapse events
* **Event-Driven Simulation** – captures trigger observations
* **Dependency Modeling** – entanglement links between branches

---

## 🤖 Bot & Simulation Flow (Short Code Overview)

The simulation is built around the quantum engine, wrapped by bot controllers and a match runner:

1. **Legal actions are engine-generated**
	Bots choose from `enumerate_legal_actions` (`regular`, `split` and `merge` actions checked by the engine), so they never bypass the rules.

2. **Two bots**
	- **`heuristic_v2` (Heuristic Bot v2):** looks at its move and the opponent's reply. With a time limit it scores its moves over every possible outcome (material, centre control, danger to its king, coming promotions), then checks up to 10 replies to each of its best 12 moves, assuming the opponent picks the strongest, until time runs out. Without a limit it tries every move against every reply, with one random outcome each and a wider score (also mobility, threats and branches).
	- **`simple_minimax_v1` (SplitMind):** opens from a small built-in book, then searches two plies over at most 20 candidate moves, weighing both the average and the worst outcome, and makes a tactical check (take the king when it can, avoid bad trades). Unless its king is in danger or it chose a capture, it then often plays a split instead, even one that scores up to about a pawn less.

3. **Quantum outcomes are resolved by the engine**
	A capture randomly observes (Bernoulli sampling) the attacker, any pieces in the way and the defender, with collapse and entanglement side effects. A quiet sliding move past a piece in superposition splits the moving piece instead.

4. **`SimulationRunner` runs and records matches**
	It seeds the random generators, plays each turn, records each ply and computes per-side statistics (action mix, captures, legal actions, live branches, material and king-probability swing, decision time).

5. **A match ends** when a king is captured, or in a draw when there is no legal action, a position repeats three times or the full-move limit is reached. A bot that returns an illegal action loses.

---

## 🧪 Technology Stack

**Language**

* Python 🐍

**Libraries**

* `pygame` – window, sound and user interaction
* `cairosvg` – draws the SVG piece images
* `pytest` – tests
* Standard library: `sqlite3` (stored games), `random` (stochastic events), `dataclasses` (state modeling)

## Setup Instructions

Follow the steps below to set up **Quantum Chess** locally.

### Prerequisites

* Python **3.10, 3.11, 3.12 or 3.13**. Python 3.14 does not work yet, because `pygame` has no package for it.
* Git
* Internet connection (for installing dependencies)
* The **Cairo** library, which `cairosvg` needs. Linux desktops usually have it; on macOS run `brew install cairo` (if your Python is not from Homebrew, one more command is needed, see [Troubleshooting](#troubleshooting)); on Windows `libcairo-2.dll` must be on your `PATH` (the GTK 3 runtime for Windows includes it).

### 1. Clone the Repository

```bash
git clone https://github.com/tashobi02/QuantumChess.git
cd QuantumChess
```

---

### 2. Create and Activate a Virtual Environment

#### On **Linux / macOS**

```bash
python3 -m venv venv
source venv/bin/activate
```

#### On **Windows (PowerShell)**

```powershell
python -m venv venv
venv\Scripts\Activate.ps1
```

#### On **Windows (Command Prompt)**

```cmd
python -m venv venv
venv\Scripts\activate
```

After activation, your terminal prompt should show `(venv)`.

---

### 3. Upgrade pip

Keeping `pip` updated avoids many installation issues.

#### Linux / macOS

```bash
pip install --upgrade pip
```

#### Windows

```powershell
python -m pip install --upgrade pip
```

---

### 4. Install Project Dependencies

```bash
pip install -r requirements.txt
```

---

### 5. Play

```bash
python main.py
```

A window opens with the main menu. [How to Play](#how-to-play) explains the rest.

Next time, only activate the virtual environment (step 2, second command) and run `python main.py` again from the project folder.

---

### 6. Run Bot Matches (Optional)

```bash
python main.py --cli --help
python main.py --cli botmatch --white heuristic_v2 --black simple_minimax_v1
python main.py --cli simulate --white heuristic_v2 --black simple_minimax_v1 --games 4 --seed 42
python main.py --cli simulate --white heuristic_v2 --black heuristic_v2 --games 2 --move-time-limit-ms 120 --max-full-moves 80
```

* `--move-time-limit-ms` is the thinking time per move (default 250). `0` means no limit; `heuristic_v2` can then need a minute or more for one move.
* `--max-full-moves` ends a longer match as a draw (default 200).
* `--seed` repeats the random numbers. With a time limit, the chosen moves can still differ between runs, because they depend on how far each search gets.

---

### 7. Look at Stored Results

Matches between bots, people or both are stored in `data/quantum_chess.db`. The program creates this file on its first start. It is not in Git, so your matches stay on your computer: copy the file somewhere else if you want a backup.

```bash
python main.py --cli botstats
python main.py --cli botleaderboard
python main.py --cli dbstats
python -m backend.db_viewer --help
python -m backend.db_viewer botstats
python -m backend.db_viewer botleaderboard 5
```

Each bot is listed with its version and time limit (for example `v3/250ms`). A match between two copies of the same bot counts as self-play, not as a win or a loss.

To replay a stored match move by move, use [Past Records](#replay-old-matches) in the window.

To recalculate the statistics from the stored games and matches, back up `data/quantum_chess.db`, then run:

```bash
python -m backend.db_viewer rebuild-stats
```

---

### 8. Run the Tests

```bash
python -m pytest -q tests
```

See [tests/README.md](tests/README.md).

---

This setup section is intentionally explicit because:

* virtual environments avoid version conflicts,
* Python behaves slightly differently across OSes,
* and instructors often copy steps verbatim.

---

## How to Play

You win by capturing the enemy king. There is no check or checkmate, so watch your king yourself. The full rules are in [QUANTUM_RULES.md](QUANTUM_RULES.md).

### Start a Match

1. Choose **New Match**.
2. Pick who plays **White** and **Black**: Human, Heuristic Bot v2 or SplitMind. Two humans share one screen; two bots play on their own.
3. Change the other options if you like:
	* **Thinking time per move:** how long a bot may think about one move. More time usually means a stronger move.
	* **Pause before a bot moves:** gives you time to follow the game.
	* **Random seed:** Auto picks a new one for every match. Manual lets you type one, to repeat the same random numbers.
4. Click **Start Match**.

### Make a Move

Choose a move type with its button or key. Yellow corners mark the pieces that can make that move, and the line at the bottom of the window tells you what to click next. **Help** (`H` or `?`) shows the rules and explains every mark on the board.

| Move | Key | What to click | Result |
| --- | --- | --- | --- |
| **Regular** | `1` | The piece, then a marked square | A normal chess move or capture |
| **Split** | `2` | The piece, then two different empty squares | The piece is on both squares, each with half the probability |
| **Merge** | `3` | Two squares holding the same piece, then an empty square both can reach | The two parts become one and their probabilities add up |

A percentage on a piece is the chance that it is really on that square. No percentage means 100%.

Point at a piece to see more: a blue ring and a dashed line lead to the other squares it could be on, and a white arc leads to a piece it is entangled with.

**Try it:** as White, press `2`, click the knight on g1, then f3 and h3. The knight is now 50% on f3 and 50% on h3. On your next turn, press `3`, click f3, then h3, then g1 (or another marked square) to bring it back together.

Good to know:

* A split needs a piece with at least 25% on that square (50% for a king), and it cannot capture.
* To castle, choose Regular, click the king, then the square two steps towards the rook.
* A pawn that reaches the last row becomes a queen automatically.

### Captures

Capturing is the only time the game checks where pieces really are:

1. Your piece is checked first. If it is not on its square, the capture fails.
2. Then any pieces in the way are checked. If one is really there, the capture fails.
3. Last, the target is checked. If it is there, you capture it. If not, your piece moves to the empty square (a pawn stays where it was).

The board then shows a tick on each square where the piece was found and a cross where it was not. Your turn ends in every case. A 50% knight that attacks a 50% bishop therefore captures it 25% of the time.

### Keys

| Key | Action |
| --- | --- |
| `1` / `2` / `3` | Regular, Split, Merge |
| `U` or `Z` | Undo the last move (human vs human only) |
| `H` or `?` | Show or hide the rules, marks and keys |
| `P` | Pause to review the match; `←` / `→` or **Prev** / **Next** step through the moves, `P` continues |
| `E` | End the match now; it is stored without a winner |
| `N` or `Enter` | New match, once the match is over |
| `Esc` | Back to the menu; an unfinished match is stored without a winner |
| `↑` / `↓` | Move through the menu, Settings, match setup and Past Records; in Settings and match setup, `←` / `→` change the row |
| `F11` | Full screen on or off |

### Replay Old Matches

Open **Past Records**, select a match with the mouse or `↑` / `↓`, and press `Enter` or **View Replay**, or double-click it. The mouse wheel scrolls the list. Step through the match with `←` / `→` or the buttons; `Esc` goes back. `Tab` switches between quantum matches and older classical games.

### Settings

**Settings** changes the board theme, the piece set and the sound, and shows how the board will look. Your choices are saved in `data/settings.json`.

---

## Troubleshooting

| Problem | What to do |
| --- | --- |
| Pieces appear as circles with letters, and the terminal says `no library called "cairo-2" was found` | You can still play. For the real pieces, install the Cairo library: `sudo apt install libcairo2` (Debian/Ubuntu) or `brew install cairo` (macOS). For Windows, see [Prerequisites](#prerequisites). |
| The same message on macOS, although Cairo is installed | Python from python.org does not look in Homebrew's folder. Run `export DYLD_FALLBACK_LIBRARY_PATH="$(brew --prefix)/lib"`, then `python main.py` in the same terminal. Repeat it in each new terminal. |
| `No module named 'pygame'` | Activate the virtual environment (step 2), then run `pip install -r requirements.txt` again. |
| `pip` fails to build `pygame`, or `font module not available` | Your Python is too new. Install Python 3.13, delete the `venv` folder, and create it again with `python3.13 -m venv venv` (Windows: `py -3.13 -m venv venv`). Then continue with step 2, second command. |
| `mixer module not available` | Sound needs the GLib library: `sudo apt install libglib2.0-0` (Debian/Ubuntu). |
| `python3 -m venv` fails on Debian or Ubuntu | Run `sudo apt install python3-venv` and try again. |
| PowerShell refuses to run `Activate.ps1` | Run `Set-ExecutionPolicy -Scope Process Bypass` in that window, or use the Command Prompt steps. |
| Pieces appear as circles with letters, with another message or none | These piece images could not be loaded. Follow the message in the terminal, or choose another piece set in Settings; `cburnett` works. |
| A bot takes very long on the command line | Do not use `--move-time-limit-ms 0`; leave the option out to get 250 ms per move. |

---

## Project Structure

| Path | Contents |
| --- | --- |
| `main.py` | Starts the window, or the command line with `--cli` |
| `backend/quantum/` | Quantum rules engine |
| `backend/ai/` | Bots and match runner |
| `backend/database.py`, `backend/db_viewer.py` | Stored matches and the viewer for them |
| `frontend/` | Pygame screens and command line |
| `frontend/ui/` | Colours, fonts, buttons, board marks and wording of the window, explained in [DESIGN.md](DESIGN.md) |
| `assets/` | Board, piece, sound and font files |
| `tests/` | Tests, described in [tests/README.md](tests/README.md) |
| `QUANTUM_RULES.md` | The full rules |

---

## 📜 License

This project is for **academic and educational purposes** under CSE 4550.

---

Chess is deterministic. Reality isn’t. This project lives in that gap.
