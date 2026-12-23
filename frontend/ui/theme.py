"""Design tokens: the only place that defines colours, spacing and fonts. DESIGN.md explains them."""

from functools import lru_cache
from pathlib import Path
from typing import NamedTuple, Union

import pygame

BOARD = (23, 53, 45)
SLATE = (31, 68, 57)
RAISED = (44, 87, 73)
HOVER = (56, 104, 88)
WELL = (15, 38, 32)
INK = WELL
LINE = (94, 140, 123)
CHALK = (244, 242, 232)
DUST = (183, 203, 191)
YELLOW = (246, 203, 82)
BLUE = (156, 214, 242)
CORAL = (255, 157, 136)

RADIUS = 6
XS, S, M, L, XL, XXL = 4, 8, 12, 16, 24, 32


class TextStyle(NamedTuple):
	"""A font file of the app at one size."""

	face: str
	size: int


DISPLAY = TextStyle("semi", 84)
DISPLAY_SMALL = TextStyle("semi", 60)
TITLE = TextStyle("semi", 34)
HEADING = TextStyle("semi", 20)
STRONG = TextStyle("semi", 17)
BODY = TextStyle("medium", 17)
SMALL = TextStyle("medium", 15)
MONO = TextStyle("mono", 14)
MONO_SMALL = TextStyle("mono-bold", 12)

_ROOT = Path(__file__).resolve().parent.parent.parent
# Relative to the project folder.
FONT_FILES = {
	"medium": Path("assets/fonts/Jost-500-Medium.ttf"),
	"semi": Path("assets/fonts/Jost-600-Semi.ttf"),
	"mono": Path("assets/fonts/JetBrainsMono-Medium.ttf"),
	"mono-bold": Path("assets/fonts/JetBrainsMono-Bold.ttf"),
}


@lru_cache(maxsize=64)
def load_font(style: Union[TextStyle, int]) -> pygame.font.Font:
	"""Load a text style; a plain number is the interface font at that size."""
	if not isinstance(style, TextStyle):
		style = TextStyle("medium", style)
	try:
		return pygame.font.Font(str(_ROOT / FONT_FILES[style.face]), style.size)
	except (OSError, pygame.error) as error:
		print(f"Font not loaded, using pygame's own: {error}")
		return pygame.font.Font(None, style.size + 4)  # pygame's font looks smaller at the same size
