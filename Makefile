IMAGE := scraper

.PHONY: build up down test live realty bots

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

# Live acceptance test on the six targets. Needs the network and a running container (make up).
# Set LIVE_REDDIT_URL, LIVE_ZILLOW_URL, LIVE_AMAZON_URL, LIVE_REDFIN_URL, LIVE_REALTOR_URL, and LIVE_HOMES_URL to pages that exist today.
live:
	python3 tests/live.py

# Compares the property record of one home on Redfin, Realtor.com, and Homes.com. Needs a running container.
# URLS has the pages of one home, or FILE has one home on each line.
realty:
	python3 tests/realty.py $(if $(FILE),-f $(FILE),$(URLS))

# Scrapes pages behind bot detection on the live web, and prints the failures and a score. Needs a running container.
bots:
	python3 tests/bots.py
