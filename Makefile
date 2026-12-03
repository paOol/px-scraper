IMAGE := scraper

.PHONY: build up down test live bots

build:
	docker compose build

up:
	docker compose up -d --build

down:
	docker compose down

# Offline tests, inside the image with networking disabled.
test:
	docker build --target test -t $(IMAGE):test .
	docker run --rm --network none --read-only --tmpfs /tmp $(IMAGE):test

# Live acceptance test on the three targets. Needs the network and a running container (make up).
# Set LIVE_REDDIT_URL, LIVE_ZILLOW_URL, and LIVE_AMAZON_URL to pages that exist today.
live:
	python3 tests/live.py

# Scrapes pages behind bot detection on the live web, and prints the failures and a score. Needs a running container.
bots:
	python3 tests/bots.py
