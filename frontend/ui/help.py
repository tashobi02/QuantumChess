"""The rules and keys that a player can open during a match."""

import pygame

from frontend.ui import theme
from frontend.ui.board import mark_picture
from frontend.ui.widgets import Button, draw_scrim, draw_surface, draw_text, sign, wrap_text

_MOVES = (
	("1", "", "Regular", "Click a piece, then a marked square."),
	("2", "split", "Split", "Click a piece, then two empty squares. It is on both, each with half the chance."),
	("3", "merge", "Merge", "Click two squares of the same piece, then one that both can reach. The chances add up."),
)
_CAPTURE = (
	"Is your piece on its square?",
	"Is the way free?",
	"Is the target there? If not, your piece moves in, but a pawn stays.",
)
_MARKS = (
	(mark_picture, "ticks", theme.YELLOW, "Can make the chosen kind of move"),
	(mark_picture, "ring", theme.YELLOW, "The piece you chose"),
	(mark_picture, "ring", theme.BLUE, "The same piece, also on this square"),
	(sign, "link", theme.CHALK, "Entangled: finding one changes the other"),
	(sign, "present", theme.CHALK, "Looked here: the piece was there"),
	(sign, "absent", theme.CORAL, "Looked here: the piece was not there"),
)
_KEYS = (("U", "Undo, with two human players"), ("P", "Pause and step through the moves"), ("E", "End the match"),
	("F11", "Full screen"))


class HelpOverlay:
	"""A sheet over the match; the match goes on behind it."""

	def __init__(self):
		self.open = False
		self.close_button = Button(0, 0, 110, 40, "Close", theme.load_font(theme.BODY), key="Esc")
		self.rect = pygame.Rect(0, 0, 0, 0)

	def resize(self, screen: pygame.Surface) -> None:
		width, height = screen.get_size()
		self.rect = pygame.Rect(0, 0, min(860, width - 2 * theme.L), min(540, height - 2 * theme.L))
		self.rect.center = (width // 2, height // 2)
		self.close_button.rect.topright = (self.rect.right - theme.L, self.rect.y + theme.L)

	def handle(self, event: pygame.event.Event) -> None:
		"""Close on Esc, H, Enter, Close or a click beside the sheet; swallow everything else."""
		if event.type == pygame.KEYDOWN:
			if is_help_key(event) or event.key in (pygame.K_ESCAPE, pygame.K_RETURN):
				self.open = False
		elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
			self.open = self.rect.collidepoint(event.pos) and not self.close_button.is_clicked(event)

	def draw(self, screen: pygame.Surface) -> None:
		heading, strong, body = (theme.load_font(style) for style in (theme.TITLE, theme.STRONG, theme.SMALL))
		draw_scrim(screen)
		draw_surface(screen, self.rect, theme.SLATE, theme.LINE)
		self.close_button.draw(screen)
		x, y = self.rect.x + theme.XL, self.rect.y + theme.M
		draw_text(screen, heading, "How to Play", theme.CHALK, topleft=(x, y))
		draw_text(screen, body, "Capture the enemy king to win. There is no check and no checkmate.", theme.DUST, topleft=(x, y + 50))
		top = y + 92
		width = (self.rect.width - 3 * theme.XL) // 2

		y = top
		for key, mark, name, text in _MOVES:
			self._key(screen, key, x, y + 3)
			end = draw_text(screen, strong, name, theme.CHALK, topleft=(x + 34, y)).right
			if mark:
				screen.blit(sign(mark, 14, theme.BLUE), (end + theme.S, y + 7))
			y = self._lines(screen, body, text, x + 34, y + 23, width - 34) + theme.S
		y += theme.XS
		draw_text(screen, strong, "A capture asks three questions", theme.CHALK, topleft=(x, y))
		y += 28
		for number, text in enumerate(_CAPTURE, start=1):
			self._key(screen, str(number), x, y + 2, framed=False)
			y = self._lines(screen, body, text, x + 34, y, width - 34) + theme.XS
		self._lines(screen, body, "The first no stops the capture. A piece that was found is certain from then on.", x + 34, y, width - 34)

		x, y = x + width + theme.XL, top
		draw_text(screen, strong, "Marks on the board", theme.CHALK, topleft=(x, y))
		y += 32
		for picture, mark, color, text in _MARKS:
			screen.blit(picture(mark, 20, color), (x, y + 1))
			draw_text(screen, body, text, theme.CHALK, topleft=(x + 34, y))
			y += 28
		y += theme.L
		draw_text(screen, strong, "Other keys", theme.CHALK, topleft=(x, y))
		y += 32
		for key, text in _KEYS:
			self._key(screen, key, x, y + 2)
			draw_text(screen, body, text, theme.CHALK, topleft=(x + 44, y))
			y += 28

	@staticmethod
	def _lines(screen, font, text: str, x: int, y: int, width: int) -> int:
		for line in wrap_text(text, font, width, 3):
			draw_text(screen, font, line, theme.DUST, topleft=(x, y))
			y += 20
		return y

	@staticmethod
	def _key(screen, key: str, x: int, y: int, framed: bool = True) -> None:
		font = theme.load_font(theme.MONO_SMALL)
		box = pygame.Rect(x, y, max(20, font.size(key)[0] + 10), 20)
		if framed:
			draw_surface(screen, box, theme.WELL, theme.LINE)
		draw_text(screen, font, key, theme.CHALK, center=box.center)


def is_help_key(event: pygame.event.Event) -> bool:
	return event.key == pygame.K_h or getattr(event, "unicode", "") == "?"
