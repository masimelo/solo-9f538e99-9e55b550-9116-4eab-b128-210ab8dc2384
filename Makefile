# Root convenience targets for the mirror adjustment console.
# The deployable stack is `docker compose up --build` (see README.md).

.PHONY: all build run check cli-check docker-build docker-up docker-down clean

all: build

build:
	$(MAKE) -C cpp

run: build
	python3 server/app.py

check: build
	python3 tests/selfcheck.py --mode auto

cli-check: build
	python3 tests/selfcheck.py --mode cli

docker-build:
	docker compose build

docker-up:
	docker compose up --build

docker-down:
	docker compose down

clean:
	$(MAKE) -C cpp clean
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
