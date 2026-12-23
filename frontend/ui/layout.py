"""Where the parts of the match and replay screens go for a window size."""

from typing import NamedTuple

import pygame

from frontend.ui import theme

COMPACT_BELOW = 1200  # narrower windows stack the side panels in one column, so that the board can grow
MAX_BOARD = 960
_RANKS, _FILES = 22, 24  # room for the coordinates beside and below the board


class Layout(NamedTuple):
	bar: pygame.Rect  # toolbar
	board: pygame.Rect
	left: pygame.Rect  # players
	right: pygame.Rect  # moves
	strip: pygame.Rect  # status line
	compact: bool


def match_layout(width: int, height: int) -> Layout:
	"""Panels on both sides of the board, or one column in a narrow window."""
	if width < COMPACT_BELOW:
		layout = column_layout(width, height)
		players = max(228, layout.right.height * 42 // 100)
		left = pygame.Rect(layout.right.topleft, (layout.right.width, players))
		top = left.bottom + theme.M
		return layout._replace(left=left, right=pygame.Rect(left.x, top, left.width, layout.right.bottom - top), compact=True)

	left_width, right_width, gap = (300, 360, 28) if width >= 1600 else (240, 290, 28)
	size = _board_size(width - left_width - right_width - 2 * gap - 2 * theme.L, height - 184)
	total = left_width + right_width + 2 * gap + size
	x = (width - total) // 2
	y = max(88, min((height - size) // 2 - 8, height - size - 96))
	board = pygame.Rect(x + left_width + gap, y, size, size)
	return Layout(
		bar=pygame.Rect(x, y - 64, total, 52),
		board=board,
		left=pygame.Rect(x, y, left_width, size),
		right=pygame.Rect(board.right + gap, y, right_width, size),
		strip=pygame.Rect(x, board.bottom + _FILES + theme.S, total, 54),
		compact=False,
	)


def column_layout(width: int, height: int) -> Layout:
	"""The board with one column on its right."""
	bar, strip, gap = 48, 52, theme.L
	column = max(288, min(360, width * 36 // 100))
	size = _board_size(width - 3 * gap - _RANKS - column, height - bar - strip - _FILES - theme.S - 3 * theme.M)
	column = min(360, width - 3 * gap - _RANKS - size)
	total = _RANKS + size + gap + column
	needed = bar + theme.M + size + _FILES + theme.S + strip
	x, y = (width - total) // 2, max(theme.M, (height - needed) // 2)
	board = pygame.Rect(x + _RANKS, y + bar + theme.M, size, size)
	side = pygame.Rect(board.right + gap, board.y, column, size)
	return Layout(
		bar=pygame.Rect(x, y, total, bar),
		board=board,
		left=side,
		right=side,
		strip=pygame.Rect(x, board.bottom + _FILES + theme.S, total, strip),
		compact=width < COMPACT_BELOW,
	)


def _board_size(width: int, height: int) -> int:
	return max(240, min(MAX_BOARD, width, height)) // 8 * 8
