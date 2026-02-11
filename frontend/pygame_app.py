def run_pygame_app() -> None:
	import pygame # type: ignore

	pygame.init()
	screen = pygame.display.set_mode((1280, 720))
	pygame.display.set_caption("Quantum Chess")
	clock = pygame.time.Clock()

	running = True
	while running:
		for event in pygame.event.get():
			if event.type == pygame.QUIT:
				running = False

		screen.fill((24, 26, 32))
		pygame.display.flip()
		clock.tick(60)

	pygame.quit()
