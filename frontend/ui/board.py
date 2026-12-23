"""Draws a board, its pieces and the marks that make superposition and entanglement visible."""

from functools import lru_cache
from typing import Iterable, NamedTuple, Optional

import pygame

from backend.state import Position
from frontend.ui import theme
from frontend.ui.widgets import _smooth, draw_text, rounded, sign, stroke
from frontend.ui.wording import percent

FULL = 0.999  # a branch above this is certain


class Links(NamedTuple):
	"""What belongs to a piece on a square: its other squares, and (own square, partner square) pairs."""

	siblings: tuple[Position, ...]
	entangled: tuple[tuple[Position, Position], ...]


def find_links(board, piece, square: Position) -> Links:
	"""Find the other squares of a piece and the squares its state is tied to."""
	siblings = tuple(other for other in piece.branches if other != square)
	pairs: dict = {}
	for rule in board.entanglement_rules:
		ends = (rule.trigger_square, rule.affected_square)
		if rule.trigger_piece_id == rule.affected_piece_id:
			continue
		if rule.trigger_piece_id == piece.piece_id:
			pairs[ends] = None
		elif rule.affected_piece_id == piece.piece_id:
			pairs[ends[::-1]] = None
	return Links(siblings, tuple(pairs))


def partners(board, piece) -> list:
	"""Return the pieces entangled with a piece."""
	ids: dict = {}
	for rule in board.entanglement_rules:
		if piece.piece_id in (rule.trigger_piece_id, rule.affected_piece_id):
			ids[rule.affected_piece_id if rule.trigger_piece_id == piece.piece_id else rule.trigger_piece_id] = None
	return [board.pieces[other] for other in ids if other != piece.piece_id and other in board.pieces]


@lru_cache(maxsize=128)
def mark_picture(kind: str, size: int, color: tuple) -> pygame.Surface:
	"""A cached mark that fills one square, outlined so that it reads on every board theme."""
	def paint(surface, scale):
		full = size * scale
		center = (full // 2, full // 2)
		line = max(2, round(size * 0.05)) * scale
		edge = scale * 3 // 2
		if kind == "ring":
			pygame.draw.rect(surface, (*color, 54), (0, 0, full, full))
			pygame.draw.rect(surface, theme.INK, (0, 0, full, full), line + edge)
			pygame.draw.rect(surface, color, (0, 0, full, full), line)
		elif kind == "partner":
			pygame.draw.rect(surface, theme.INK, (0, 0, full, full), 3 * scale)
			pygame.draw.rect(surface, color, (0, 0, full, full), 2 * scale)
		elif kind == "ticks":
			arm, inset, thick = full // 7, scale * 3, 2 * scale
			for x, y, dx, dy in ((0, 0, 1, 1), (1, 0, -1, 1), (0, 1, 1, -1), (1, 1, -1, -1)):
				corner = (inset + x * (full - 2 * inset), inset + y * (full - 2 * inset))
				for ink, grow in ((theme.INK, scale), (color, 0)):
					for end in ((corner[0] + dx * arm, corner[1]), (corner[0], corner[1] + dy * arm)):
						box = pygame.Rect(min(corner[0], end[0]), min(corner[1], end[1]),
							abs(end[0] - corner[0]), abs(end[1] - corner[1])).inflate(thick, thick)
						pygame.draw.rect(surface, ink, box.inflate(2 * grow, 2 * grow))
		elif kind in ("dot", "half"):
			radius = round(full * 0.15)
			pygame.draw.circle(surface, theme.INK, center, radius + edge)
			pygame.draw.circle(surface, color, center, radius)
			if kind == "half":
				inner = radius - 2 * scale
				pygame.draw.circle(surface, theme.INK, center, inner, draw_top_right=True, draw_bottom_right=True)
		elif kind == "target":
			reach = full * 0.27
			for x, y in ((0, 0), (full, 0), (0, full), (full, full)):
				toward = lambda length: ((x, y), (x + (length if x == 0 else -length), y), (x, y + (length if y == 0 else -length)))
				pygame.draw.polygon(surface, theme.INK, toward(reach + 2 * edge))
				pygame.draw.polygon(surface, color, toward(reach))

	return _smooth(size, size, paint)


@lru_cache(maxsize=16)
def _wash(size: int, color: tuple) -> pygame.Surface:
	surface = pygame.Surface((size, size), pygame.SRCALPHA)
	surface.fill(color)
	return surface


@lru_cache(maxsize=64)
def _chance_label(chance: str, square_size: int) -> pygame.Surface:
	"""The dark label that shows a chance below 100%."""
	font = theme.load_font(theme.TextStyle("mono-bold", max(theme.MONO_SMALL.size, square_size // 7)))
	text = font.render(chance, True, theme.CHALK)
	badge = rounded(text.get_width() + 8, text.get_height() + 2, theme.INK, theme.CHALK).copy()
	badge.blit(text, text.get_rect(center=badge.get_rect().center))
	return badge


@lru_cache(maxsize=256)
def _ghost(sprite: pygame.Surface, alpha: int) -> pygame.Surface:
	ghost = sprite.copy()
	ghost.set_alpha(alpha)
	return ghost


@lru_cache(maxsize=32)
def _link_layer(square_size: int, square: Position, links: Links) -> Optional[tuple[pygame.Surface, tuple[int, int]]]:
	"""Draw all lines of one piece once; return the picture and its place on the board, or None without lines."""
	scale = 3
	line = max(3, square_size // 22)
	middle = lambda pos: pygame.Vector2(pos.col + 0.5, pos.row + 0.5) * square_size * scale
	lines = []
	for other in links.siblings:
		start, end = middle(square), middle(other)
		# From edge to edge, so that a line never covers the chance in a corner.
		reach = (end - start) / max(abs(end.x - start.x), abs(end.y - start.y)) * square_size * scale / 2
		start, end = start + reach, end - reach
		if (end - start).length() < line * scale:
			continue  # neighbouring squares touch, their rings are enough
		steps = max(1, round((end - start).length() / (3 * line * scale)))
		points = [start.lerp(end, step / steps) for step in range(steps + 1)]
		lines.append((theme.BLUE, [points[i:i + 2] for i in range(0, steps, 2)], ()))
	for own, partner in links.entangled:
		start, end = middle(own), middle(partner)
		side = pygame.Vector2(end.y - start.y, start.x - end.x) * 0.22
		bend = (start + end) / 2 + (side if side.y <= 0 else -side)
		points = [start.lerp(bend, t / 24).lerp(bend.lerp(end, t / 24), t / 24) for t in range(25)]
		lines.append((theme.CHALK, [points], (start, end)))

	if not lines:
		return None
	corners = [point for _, parts, _ in lines for part in parts for point in part]
	margin = 3 * line * scale
	left, top = (int(min(getattr(point, axis) for point in corners)) - margin for axis in "xy")
	left, top = left - left % scale, top - top % scale
	right, bottom = (int(max(getattr(point, axis) for point in corners)) + margin for axis in "xy")
	width, height = (right - left) // scale + 1, (bottom - top) // scale + 1
	layer = pygame.Surface((width * scale, height * scale), pygame.SRCALPHA)
	origin = pygame.Vector2(left, top)
	for grow in (2 * scale, 0):  # all outlines first, so that no line cuts another one
		for color, parts, ends in lines:
			ink, thick = (theme.INK if grow else color), line * scale + grow
			for part in parts:
				stroke(layer, ink, [point - origin for point in part], thick)
			for point in ends:
				pygame.draw.circle(layer, ink, point - origin, line * scale * 3 // 2 + grow // 2)
	return pygame.transform.smoothscale(layer, (width, height)), (left // scale, top // scale)


class BoardView:
	"""The place and size of one board on a screen."""

	def __init__(self, x: int, y: int, square_size: int, assets):
		self.square_size = square_size
		self.rect = pygame.Rect(x, y, square_size * 8, square_size * 8)
		self.assets = assets

	def square(self, position: Position) -> pygame.Rect:
		size = self.square_size
		return pygame.Rect(self.rect.x + position.col * size, self.rect.y + position.row * size, size, size)

	def position_at(self, pos: tuple[int, int]):
		"""Return the board square under a point, or None."""
		if not self.rect.collidepoint(pos):
			return None
		return Position((pos[1] - self.rect.y) // self.square_size, (pos[0] - self.rect.x) // self.square_size)

	def draw_base(self, screen: pygame.Surface) -> None:
		pygame.draw.rect(screen, theme.INK, self.rect.inflate(4, 4))
		screen.blit(self.assets.get_board(self.rect.size), self.rect)

	def draw_coordinates(self, screen: pygame.Surface, font: pygame.font.Font) -> None:
		for index in range(8):
			middle = index * self.square_size + self.square_size // 2
			draw_text(screen, font, "abcdefgh"[index], theme.DUST, midtop=(self.rect.x + middle, self.rect.bottom + 4))
			draw_text(screen, font, str(8 - index), theme.DUST, midright=(self.rect.x - 9, self.rect.y + middle))

	def wash(self, screen: pygame.Surface, positions: Iterable[Position]) -> None:
		"""Tint the squares of the last move."""
		for position in positions:
			screen.blit(_wash(self.square_size, (*theme.YELLOW, 92)), self.square(position))

	def mark(self, screen: pygame.Surface, kind: str, position: Position, color: tuple = theme.YELLOW) -> None:
		screen.blit(mark_picture(kind, self.square_size, color), self.square(position))

	def draw_pieces(self, screen: pygame.Surface, pieces: Iterable) -> None:
		"""Draw every branch; pieces that share a square stand on a diagonal."""
		squares: dict = {}
		for piece in pieces:
			for position, chance in piece.branches.items():
				squares.setdefault(position, []).append((piece, chance))
		for position, guests in squares.items():
			area = self.square(position)
			if len(guests) == 1:
				self._draw_branch(screen, *guests[0], area, area.bottomright)
				continue
			guests.sort(key=lambda guest: guest[1], reverse=True)
			size = round(self.square_size * 0.62)
			for (piece, chance), corner in zip(guests, ("topleft", "bottomright")):
				spot = pygame.Rect(0, 0, size, size)
				setattr(spot, corner, getattr(area, corner))
				label_corner = area.topright if corner == "topleft" else area.bottomleft
				self._draw_branch(screen, piece, chance, spot, label_corner, always=True)
			if len(guests) > 2:
				more = _chance_label(f"+{len(guests) - 2}", self.square_size)
				screen.blit(more, more.get_rect(center=area.center))

	def _draw_branch(self, screen, piece, chance: float, area: pygame.Rect, label_corner, always: bool = False) -> None:
		sprite = self.assets.get_piece_sprite(piece.piece_type, piece.color, area.size)
		if sprite is None:
			return
		certain = chance >= FULL
		screen.blit(sprite if certain else _ghost(sprite, int(110 + max(0.0, chance) * 125)), area)
		if certain and not always:
			return
		badge = _chance_label(percent(chance), self.square_size)
		spot = badge.get_rect(center=area.center)
		x, y = label_corner
		spot.right, spot.x = (x - 1, x - 1 - spot.width) if x > area.centerx else (x + 1 + spot.width, x + 1)
		spot.y = y - spot.height - 1 if y > area.centery else y + 1
		screen.blit(badge, spot)

	def draw_links(self, screen: pygame.Surface, square: Position, links: Links) -> None:
		"""Show where else the piece could be and what it is entangled with."""
		layer = _link_layer(self.square_size, square, links)
		if layer:
			picture, (x, y) = layer
			screen.blit(picture, (self.rect.x + x, self.rect.y + y))

	def draw_observations(self, screen: pygame.Surface, observed: Iterable[tuple[Position, bool]], age_ms: int) -> None:
		"""Mark the squares that were looked at; a new mark sends out one ring."""
		size = max(20, self.square_size // 3)
		for position, present in observed:
			area = self.square(position)
			mark = sign("present" if present else "absent", size, theme.CHALK if present else theme.CORAL)
			spot = mark.get_rect(topleft=(area.x + 2, area.y + 2))
			screen.blit(mark, spot)
			if age_ms < PULSE_MS:
				radius = round(size / 2 + self.square_size * 0.5 * age_ms / PULSE_MS)
				pygame.draw.circle(screen, theme.CHALK if present else theme.CORAL, spot.center, radius, 2)


PULSE_MS = 450
