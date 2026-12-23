"""Panels, buttons and text helpers. Everything that is costly to build is cached and only blitted."""

from functools import lru_cache
from typing import Optional, Sequence

import pygame

from frontend.ui import theme

Color = tuple[int, int, int]
_SCALE = 4  # shapes are drawn this much larger and scaled down, because pygame's rounded corners are jagged


def tint(color: Color, delta: int) -> Color:
	"""Lighten or darken a colour."""
	return tuple(max(0, min(255, channel + delta)) for channel in color)


def _smooth(width: int, height: int, paint) -> pygame.Surface:
	"""Return `paint(surface, scale)` with smooth edges."""
	large = pygame.Surface((width * _SCALE, height * _SCALE), pygame.SRCALPHA)
	paint(large, _SCALE)
	return pygame.transform.smoothscale(large, (width, height))


def stroke(surface: pygame.Surface, color: tuple, points: Sequence, width: float) -> None:
	"""Draw a line through points with the same width in every direction, unlike `pygame.draw.line`."""
	points = [pygame.Vector2(point) for point in points]
	for start, end in zip(points, points[1:]):
		if start != end:
			side = (end - start).normalize().rotate(90) * width / 2
			pygame.draw.polygon(surface, color, (start + side, end + side, end - side, start - side))
	for point in points:
		pygame.draw.circle(surface, color, point, width / 2)


@lru_cache(maxsize=256)
def rounded(width: int, height: int, fill: Optional[tuple], border: Optional[tuple] = None, line: int = 1) -> pygame.Surface:
	"""A cached rounded rectangle; callers must only blit it."""
	def paint(surface, scale):
		rect, radius = surface.get_rect(), theme.RADIUS * scale
		if fill:
			pygame.draw.rect(surface, fill, rect, border_radius=radius)
		if border:
			pygame.draw.rect(surface, border, rect, width=line * scale, border_radius=radius)

	return _smooth(width, height, paint)


@lru_cache(maxsize=24)
def _panel_body(width: int, height: int, fill: Color) -> pygame.Surface:
	"""A cached panel body with a barely visible light from above."""
	body = pygame.Surface((width, height), pygame.SRCALPHA)
	for y in range(height):
		pygame.draw.line(body, tint(fill, 3 - 6 * y // height), (0, y), (width, y))
	body.blit(rounded(width, height, (255, 255, 255)), (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
	return body


def draw_app_background(screen: pygame.Surface) -> None:
	"""Paint the green board every screen stands on."""
	screen.fill(theme.BOARD)


def draw_panel(
	screen: pygame.Surface,
	rect: pygame.Rect,
	fill_color: Color = theme.SLATE,
	border_color: Optional[Color] = None,
) -> None:
	"""Draw a flat surface that groups content."""
	if rect.width <= 0 or rect.height <= 0:
		return
	screen.blit(_panel_body(rect.width, rect.height, tuple(fill_color)), rect.topleft)
	if border_color:
		screen.blit(rounded(rect.width, rect.height, None, tuple(border_color)), rect.topleft)


def draw_surface(screen: pygame.Surface, rect: pygame.Rect, fill: Optional[tuple], border: Optional[tuple] = None, line: int = 1) -> None:
	"""Blit a cached rounded rectangle."""
	screen.blit(rounded(rect.width, rect.height, fill, border, line), rect.topleft)


def draw_focus(screen: pygame.Surface, rect: pygame.Rect) -> None:
	"""Mark the control that the keyboard acts on."""
	draw_surface(screen, rect.inflate(8, 8), None, theme.CHALK, 2)


@lru_cache(maxsize=4)
def _scrim(size: tuple[int, int]) -> pygame.Surface:
	surface = pygame.Surface(size)
	surface.fill(theme.WELL)
	surface.set_alpha(190)
	return surface


def draw_scrim(screen: pygame.Surface) -> None:
	"""Dim the screen behind a dialog."""
	screen.blit(_scrim(screen.get_size()), (0, 0))


# --- text ---


@lru_cache(maxsize=1024)
def label(font: pygame.font.Font, text: str, color: Color) -> pygame.Surface:
	"""A cached line of text; callers must only blit it."""
	return font.render(text, True, color)


def draw_text(screen: pygame.Surface, font: pygame.font.Font, text: str, color: Color, **anchor) -> pygame.Rect:
	"""Draw a line of text, placed like `Surface.get_rect(**anchor)`, and return where it is."""
	surface = label(font, text, color)
	rect = surface.get_rect(**anchor)
	screen.blit(surface, rect)
	return rect


def clip_text(text: str, font: pygame.font.Font, width: int) -> str:
	"""Shorten text with an ellipsis until it fits the width."""
	if font.size(text)[0] <= width:
		return text
	while text and font.size(f"{text}...")[0] > width:
		text = text[:-1]
	return f"{text.rstrip()}..." if text else ""


def wrap_text(text: str, font: pygame.font.Font, width: int, max_lines: int) -> list[str]:
	"""Break text into lines; the last one is shortened when there is more."""
	lines: list[str] = []
	words = text.split()
	while words:
		if len(lines) == max_lines - 1:
			return [*lines, clip_text(" ".join(words), font, width)]
		count = 1
		while count < len(words) and font.size(" ".join(words[:count + 1]))[0] <= width:
			count += 1
		lines.append(clip_text(" ".join(words[:count]), font, width))
		words = words[count:]
	return lines


# --- signs ---


@lru_cache(maxsize=64)
def sign(kind: str, size: int, color: Color) -> pygame.Surface:
	"""A small sign for a kind of move ("split", "merge", "capture") or an observation ("present", "absent")."""
	def paint(surface, scale):
		full = size * scale
		at = lambda x, y: (x * full, y * full)
		width = max(scale, round(full * 0.14))
		line = lambda ink, *points, thick=width: stroke(surface, ink, [at(*point) for point in points], thick)

		if kind in ("split", "merge"):
			flip = (lambda x: 1 - x) if kind == "merge" else (lambda x: x)
			for y in (0.16, 0.84):
				line(color, (flip(0.08), 0.5), (flip(0.40), 0.5), (flip(0.90), y))
		elif kind == "capture":
			line(color, (0.18, 0.18), (0.82, 0.82))
			line(color, (0.18, 0.82), (0.82, 0.18))
		elif kind == "present":
			pygame.draw.circle(surface, theme.INK, at(0.5, 0.5), full * 0.48)
			pygame.draw.circle(surface, color, at(0.5, 0.5), full * 0.40)
			line(theme.INK, (0.29, 0.52), (0.44, 0.67), (0.71, 0.36))
		elif kind == "absent":
			pygame.draw.circle(surface, theme.INK, at(0.5, 0.5), full * 0.48)
			pygame.draw.circle(surface, color, at(0.5, 0.5), full * 0.40, max(scale, round(full * 0.09)))
			line(color, (0.37, 0.37), (0.63, 0.63))
			line(color, (0.37, 0.63), (0.63, 0.37))
		elif kind == "link":
			line(color, (0.12, 0.70), (0.30, 0.36), (0.70, 0.36), (0.88, 0.70), thick=max(scale, width * 2 // 3))
			for x in (0.14, 0.86):
				pygame.draw.circle(surface, color, at(x, 0.70), full * 0.14)
		elif kind == "same":
			pygame.draw.rect(surface, color, (full * 0.12, full * 0.12, full * 0.76, full * 0.76), width)
		elif kind in ("previous", "next"):
			tip, back = (0.32, 0.64) if kind == "previous" else (0.68, 0.36)
			line(color, (back, 0.18), (tip, 0.5), (back, 0.82))
		elif kind in ("chosen", "open"):
			pygame.draw.circle(surface, color, at(0.5, 0.5), full * 0.46, max(scale, round(full * 0.1)))
			if kind == "chosen":
				pygame.draw.circle(surface, color, at(0.5, 0.5), full * 0.26)

	return _smooth(size, size, paint)


# --- controls ---

# Fill, text and lower edge of each button variant when it is idle; None draws no surface.
_VARIANTS = {
	"primary": (theme.YELLOW, theme.INK, (178, 138, 34)),
	"secondary": (theme.RAISED, theme.CHALK, theme.WELL),
	"quiet": (None, theme.CHALK, None),
	"segment": (None, theme.CHALK, None),
	"segment_on": (theme.CHALK, theme.INK, None),
}
_EDGE = 2


@lru_cache(maxsize=64)
def _keycap(key: str, color: Color) -> pygame.Surface:
	"""The key that does the same as a button."""
	text = theme.load_font(theme.MONO_SMALL).render(key, True, color)
	width = max(18, text.get_width() + 8)
	cap = rounded(width, 18, None, (*color, 150)).copy()
	cap.blit(text, text.get_rect(center=(width // 2, 9)))
	return cap


class Button:
	"""A button that acts on the press of the left mouse button.

	`text` is its label and name, `key` an optional keycap and `sign` an optional sign before the label.
	"""

	def __init__(self, x: int, y: int, width: int, height: int, text: str, font: pygame.font.Font,
			variant: str = "secondary", key: str = "", sign: str = "", align: str = "center"):
		self.rect = pygame.Rect(x, y, width, height)
		self.text = text
		self.font = font
		self.variant = variant
		self.key = key
		self.sign = sign
		self.align = align
		self.hovered = False
		self.pressed = False
		self.disabled = False
		self.focused = False

	def _colors(self) -> tuple[Optional[Color], Color, Optional[Color]]:
		"""Return the fill, text and lower edge colours of the current state."""
		fill, text, edge = _VARIANTS[self.variant]
		if self.disabled:
			if self.variant == "segment_on":
				return theme.RAISED, theme.DUST, None
			return (theme.SLATE if edge else None), theme.LINE, None
		if self.hovered:
			fill = {"primary": tint(theme.YELLOW, 14), "segment_on": fill}.get(self.variant, theme.HOVER)
		return fill, text, None if self.pressed else edge

	def draw(self, screen: pygame.Surface) -> None:
		"""Draw the button in its current state."""
		fill, text_color, edge = self._colors()
		face = self.rect.copy()
		if edge:
			draw_surface(screen, face, edge)
			face.height -= _EDGE
		elif self.pressed:
			face.y += _EDGE
			face.height -= _EDGE
		if fill:
			draw_surface(screen, face, fill, theme.RAISED if self.disabled else None)
		self._draw_content(screen, face, text_color)
		if self.focused:
			draw_focus(screen, self.rect)

	def _draw_content(self, screen: pygame.Surface, face: pygame.Rect, color: Color) -> None:
		cap = _keycap(self.key, color) if self.key else None
		mark = sign(self.sign, 14, color) if self.sign else None
		gap = theme.S if self.text else 0
		extra = (cap.get_width() + gap if cap else 0) + (mark.get_width() + gap if mark else 0)
		if cap and self.font.size(self.text)[0] + extra > face.width - theme.S:
			cap, extra = None, extra - cap.get_width() - theme.S  # a narrow button keeps its words
		text = label(self.font, clip_text(self.text, self.font, face.width - extra - theme.S), color)
		x = face.x + theme.M if self.align == "left" else face.centerx - (text.get_width() + extra) // 2
		if mark:
			screen.blit(mark, mark.get_rect(midleft=(x, face.centery)))
			x += mark.get_width() + gap
		screen.blit(text, text.get_rect(midleft=(x, face.centery)))
		if cap:
			screen.blit(cap, cap.get_rect(midleft=(x + text.get_width() + theme.S, face.centery)))

	def update(self, mouse_pos: tuple[int, int]) -> None:
		"""Follow the pointer; the action itself comes from `is_clicked`."""
		self.hovered = not self.disabled and self.rect.collidepoint(mouse_pos)
		self.pressed = self.hovered and pygame.mouse.get_pressed()[0]

	def is_clicked(self, event: pygame.event.Event) -> bool:
		"""Check if this event is a left press on the button."""
		if self.disabled or event.type != pygame.MOUSEBUTTONDOWN or event.button != 1:
			return False
		return self.rect.collidepoint(event.pos)


class ChoiceRow(Button):
	"""One option of a list: a filled or hollow disc, the name and a line about it."""

	def __init__(self, text: str, hint: str, font: pygame.font.Font, hint_font: pygame.font.Font):
		super().__init__(0, 0, 0, 0, text, font, variant="quiet")
		self.hint = hint
		self.hint_font = hint_font
		self.selected = False

	def _draw_content(self, screen: pygame.Surface, face: pygame.Rect, color: Color) -> None:
		if self.selected:
			draw_surface(screen, face, theme.RAISED if not self.hovered else theme.HOVER)
		disc = sign("chosen" if self.selected else "open", 18, theme.YELLOW if self.selected else theme.DUST)
		screen.blit(disc, disc.get_rect(midleft=(face.x + theme.M, face.centery)))
		x, room = face.x + 42, face.width - 42 - theme.S
		name, hint = (font.get_height() for font in (self.font, self.hint_font))
		top = face.centery - (name + hint) // 2
		draw_text(screen, self.font, clip_text(self.text, self.font, room), color, topleft=(x, top))
		draw_text(screen, self.hint_font, clip_text(self.hint, self.hint_font, room),
			theme.CHALK if self.hovered else theme.DUST, topleft=(x, top + name))


class SegmentedControl(Button):
	"""All options side by side with the chosen one filled. `text` is its name and value."""

	def __init__(self, options: Sequence[str], font: pygame.font.Font):
		super().__init__(0, 0, 0, 0, "", font)
		self.options = tuple(options)
		self.selected = 0
		self.pointer: Optional[int] = None

	def segment(self, index: int) -> pygame.Rect:
		"""Return the area of one option."""
		inner = self.rect.inflate(-6, -6)
		left, right = (inner.width * edge // len(self.options) for edge in (index, index + 1))
		return pygame.Rect(inner.x + left, inner.y, right - left, inner.height)

	def option_at(self, pos: tuple[int, int]) -> int:
		"""Return the option at a position inside the control."""
		return max(0, min(len(self.options) - 1, (pos[0] - self.rect.x) * len(self.options) // max(1, self.rect.width)))

	def update(self, mouse_pos: tuple[int, int]) -> None:
		super().update(mouse_pos)
		self.pointer = self.option_at(mouse_pos) if self.hovered else None

	def draw(self, screen: pygame.Surface) -> None:
		screen.blit(self._face(self.font, self.rect.size, self.options, self.selected, self.pointer, self.disabled), self.rect)
		if self.focused:
			draw_focus(screen, self.rect)

	@staticmethod
	@lru_cache(maxsize=64)
	def _face(font, size, options, selected, pointer, disabled) -> pygame.Surface:
		surface = rounded(*size, theme.WELL).copy()
		control = SegmentedControl(options, font)
		control.rect = surface.get_rect()
		for index, option in enumerate(options):
			area, color = control.segment(index), theme.CHALK
			if index == selected:
				draw_surface(surface, area, theme.RAISED if disabled else theme.CHALK)
				color = theme.INK
			elif index == pointer:
				draw_surface(surface, area, theme.RAISED)
			color = theme.LINE if disabled else color
			text = font.render(clip_text(option, font, area.width - 4), True, color)
			surface.blit(text, text.get_rect(center=area.center))
		return surface


def draw_tray(screen: pygame.Surface, buttons: Sequence[Button]) -> None:
	"""Draw the inset area that joins neighbouring segment buttons."""
	area = buttons[0].rect.unionall([button.rect for button in buttons[1:]]).inflate(6, 6)
	draw_surface(screen, area, theme.WELL)
