# Project visual contract

Status: APPLICABLE to every Pygame screen (launch redesign, 2026-12-23). The older briefs below stay for
their behaviour requirements; where they say "keep the existing colours, panels, fonts", this section wins.

## Idea

Chess tables are lined with green baize and quantum theory was worked out in chalk on green boards. The app is
that board: flat green surfaces, chalk text, coloured chalk for annotations. One rule carries the look:
**filled means certain, hollow or half-filled means possible.**

## Tokens (`frontend/ui/theme.py` is the only place that defines them)

| Token | Hex | Role |
|---|---|---|
| `BOARD` | `17352D` | window background |
| `SLATE` | `1F4439` | panels, toolbar |
| `RAISED`, `HOVER` | `2C5749`, `386858` | buttons, and buttons under the pointer |
| `WELL` = `INK` | `0F2620` | inset areas, text on light fills, outline of board marks |
| `LINE` | `5E8C7B` | borders, dividers |
| `CHALK` | `F4F2E8` | text, selected segment |
| `DUST` | `B7CBBF` | secondary text |
| `YELLOW` | `F6CB52` | the one accent: primary action, own selection, side to move, text cursor |
| `BLUE` | `9CD6F2` | only: the same piece on another square, and the split and merge signs |
| `CORAL` | `FF9D88` | only: capture, observed absent, error |

- Text reaches at least 4.5:1 on its surface (WCAG AA). `CORAL` text never sits on `RAISED` (4.1:1)
  and `DUST` text never on `HOVER` (3.7:1).
  `tests/test_ui.py` checks the pairs.
- Colour is never the only sign: every state also has its own shape or word.
- Type: Jost for the interface, JetBrains Mono for squares, percentages, moves and seeds. Both are bundled in
  `assets/fonts/` under the SIL Open Font License. Sizes: 84 (60 in small windows), 34, 20, 17, 15; mono 14, 12.
- Spacing: 4, 8, 12, 16, 24, 32. Corners: 6 px everywhere; full circles only for probability and observation marks.
- Surfaces are flat. Buttons stand on a 2 px lower edge that disappears while they are pressed.
- Interface text: plain verbs, no internal ids or result codes, no em dashes. Buttons and screen titles are in title
  case ("New Match", "Past Records"); everything else is in sentence case.

## Board marks

Every mark has an `INK` outline, so it reads on every board theme.

| Meaning | Mark |
|---|---|
| Piece that can make the chosen move | small corner ticks, hidden while a piece is selected |
| Own selection | solid yellow ring |
| The same piece on another square (pointer or selection) | blue ring and dashed straight line |
| Entangled piece (pointer or selection) | chalk arc with round ends |
| Move, split and merge, capture target | full dot, half dot, coral corners |
| Last move | pale wash without an outline |
| Observed there, observed not there | filled disc with a tick, hollow disc with a cross |
| Chance below 100% | dark label in the lower right corner |
| Several pieces on one square | smaller pieces on a diagonal, each with its own label; "+1" counts those without room |

Kings and captured pieces in the side panel stand on small `DUST` squares, because black pieces would vanish on green.

## Screens

- **Main menu:** text and buttons on the left; on the right the real board after the first split from the README,
  in the chosen theme and piece set. New Match is the only primary button.
- **Match setup:** one list per side with a line about how each bot plays, then segmented rows, then Start Match.
- **Settings:** two steppers and the sound switch beside a live preview.
- **Match:** toolbar, board, the two players with the piece in focus between them, moves, and one line that says what
  to do next. Below 1200 px the side panels share one column, so that the board can grow.
- **Past records:** tabs above the list; result labels say who won, drew or stopped.
- **Both replays:** Back, First, Prev, progress, Next, Last in the toolbar.

## Pinned by tests, kept on purpose

- Board, side panels, Undo and the setup area keep their place at 1280x720.
- `Button.text` is the name of a control; a segmented control draws its options instead.
- Home and End do nothing in the quantum replay; First and Last are buttons there.
- A few hint lines join their parts with a bullet.

# Earlier briefs

## w001 / T001

Status: NOT APPLICABLE to w001 / T001.
This wave adds CLI help regression tests only and changes no GUI screens or assets.
Preserve existing Pygame visuals in frontend/pygame_app.py and frontend/pygame_gui.py.
Before any future UI task, the coordinator must define screen/state requirements, existing
styles/assets, supported dimensions, keyboard behavior and actual interactive review evidence.
No external design reference or copied design content is used for this trial.

## UI brief for implementation plan v2 (W3.0)

Status: APPLICABLE to the GUI tasks of implementation plan v2: W3.4, W3.5, W3.6, W3.7, W3.8, W3.9,
W3.9b, W5.2 and W5.3. All of them change behaviour, speed or stored data. None is a redesign.

### Screens and states

| Screen | States that must work | Changed by |
|---|---|---|
| Main menu | idle, hover, one click, held button | W3.4 |
| Settings | saved values loaded; missing or corrupt settings file falls back to the defaults | W3.4, W3.8 |
| Match setup | random seed, manual seed, invalid seed with a visible message, time limits without "Off" | W3.4, W3.9b |
| Quantum match | human turn, bot thinking, bot delay, paused analysis, move messages, game over dialog | W3.4 to W3.7, W3.9b |
| Past records | empty list; quantum matches and stored classical games both listed | W3.4, W5.3 |
| Classical replay | first, middle and last position; incomplete stored game with a visible notice | W3.4, W3.9, W3.9b |
| Quantum replay (new, read-only) | starting board before the first move, middle and last position; unreadable position with a visible error | W5.3 |

- Quantum replay shows a finished match in the look of the quantum match screen. It cannot move, undo,
  end or resume a match, never writes to the database, and Esc returns to Past records.
- W5.2 removed the classical play screens that nothing opened any more (`GameScreen`,
  `PromotionDialog`, `VictoryScreen`). Classical replay and the stored classical games stay.

### Fixed requirements

- **Visuals:** keep the existing colours, panels, fonts, spacing, board and piece images. New text uses
  the fonts and colours already used for status text on the same screen.
- **Sizes:** 1280x720 by default, 800x600 minimum, free resizing in between and above, F11 for
  fullscreen. Text and buttons that a task adds or changes stay inside the window at 800x600.
- **Keyboard**, all of it exists today and must keep working:
  - Every screen: Esc goes back.
  - Quantum match: 1, 2, 3 choose regular, split and merge; U or Z undo (human vs human only); E ends
    the match; P pauses and resumes; Left and Right step while
    paused; N or Enter starts a new match from the game over dialog, which has no buttons.
  - Match setup with a manual seed: digits and Backspace edit it, Enter starts the match.
  - Past records: Up and Down select, Tab switches between quantum matches and classical games, Enter opens.
  - Replay: Left and Right step. Classical replay also has Home and End for the first and last position.
- **Mouse:** a button acts once per left click, on the press, at the position of that click.
- **Speed:** 95th-percentile frame time below 16.7 ms at 1280x720, also while a bot thinks.
- **Feedback:** the window never freezes silently. Invalid input and incomplete or unreadable stored
  games are shown as text.

### Review evidence

Tests with the dummy SDL driver check logic and timing only. A person signs off these checks on a real
display with sound before release:

| Check | What to do | Tasks |
|---|---|---|
| M1 | Launch at 1280x720, resize down to 800x600, toggle F11 | W3.5, W3.8, W3.9b, W5.4 |
| M2 | Play regular, split and merge moves with the mouse and with keys 1, 2 and 3 | W3.4, W3.5 |
| M3 | Undo, end match, pause analysis, step with the arrow keys, leave with Esc | W3.6, W3.7 |
| M4 | Sounds play, and nothing stutters while a bot thinks | W3.6, W5.4 |
| M5 | Menus react to one fast click and ignore a held button | W3.4 |
| M6 | Records and replay open, step and close | W3.9, W3.9b, W5.2, W5.3 |
