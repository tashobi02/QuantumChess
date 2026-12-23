"""Headless tests for the Pygame screens."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame
import pytest


@pytest.fixture
def make_display():
	"""Return a function that opens a dummy window of a given size."""
	pygame.init()
	return lambda size=(1280, 720): pygame.display.set_mode(size)


def click(target, pos, button: int = 1):
	"""Send one mouse press at `pos` to a screen and return its answer."""
	event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=button, pos=tuple(pos))
	return target.handle_events([event])
