# Project visual contract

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
- W5.2 removes the classical play screens that nothing opens any more (`GameScreen`,
  `PromotionDialog`, `VictoryScreen`). Classical replay and the stored classical games stay.

### Fixed requirements

- **Visuals:** keep the existing colours, panels, fonts, spacing, board and piece images. New text uses
  the fonts and colours already used for status text on the same screen.
- **Sizes:** 1280x720 by default, 800x600 minimum, free resizing in between and above, F11 for
  fullscreen. Text and buttons that a task adds or changes stay inside the window at 800x600.
- **Keyboard**, all of it exists today and must keep working:
  - Every screen: Esc goes back.
  - Quantum match: 1, 2, 3 choose regular, split and merge; U or Z undo (human vs human only); E ends
    the match (before W3.7 only against a bot); P pauses and resumes; Left and Right step while
    paused; N or Enter starts a new match from the game over dialog, which has no buttons.
  - Match setup with a manual seed: digits and Backspace edit it, Enter starts the match.
  - Past records: Up and Down select, Enter opens.
  - Replay: Left and Right step. Classical replay also has Home and End for the first and last position.
- **Mouse:** a button acts once per left click, on the press, at the position of that click.
- **Speed:** 95th-percentile frame time below 16.7 ms at 1280x720, also while a bot thinks.
- **Feedback:** the window never freezes silently. Invalid input and incomplete or unreadable stored
  games are shown as text.

### Layout gaps, fixed by W3.9b

W3.9b was added to PR 10 with the user's approval on 2026-12-23. It is not in the plan text. It fixes
these faults of today's screens:

- **Classical replay** has a fixed layout. At 1280x720 and at 800x600 its First, Previous, Next and
  Last buttons, the move counter, and the bottom of the board and move list are below the window. At
  800x600 the left side of the board and the right side of the move list are cut off too. The keys work.
- **Match setup** at every size: the status message is drawn on the Start button. In windows less than
  770 pixels high the Start button also covers part of the manual seed box. At 800x600 the panel ends
  40 pixels below the window.
- **Quantum match** at every size: the right panel is drawn over the lower part of the End Match
  button. At 1280x720 the mode buttons cover the line with the players, and the status bar covers the
  file letters. At 800x600 the side panels are cut off by 5 pixels on each side.

W3.9b sizes the three screens from the window and moves only what is cut off or overlaps. Colours,
fonts and the order of the elements stay. At 1280x720 the board and the panels of the match and setup
screens keep their place and size.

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
