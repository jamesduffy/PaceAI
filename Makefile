VENV = .venv
PYTHON = $(VENV)/bin/python
PIP = $(VENV)/bin/pip
MANAGE = $(PYTHON) manage.py

.PHONY: run stop setup install migrate createsuperuser shell check test clean urls \
        docker-build docker-up docker-down docker-migrate docker-logs

# --- Local Development ---

# Start the dev server at http://localhost:8000
run:
	$(MANAGE) runserver

# Kill whatever is using port 8000
stop:
	@lsof -ti tcp:8000 | xargs kill -9 2>/dev/null && echo "Killed process on port 8000" || echo "Nothing running on port 8000"

# Full setup: venv + deps + migrations + cache table
setup: install migrate
	$(MANAGE) createcachetable || true
	@echo ""
	@echo "Setup complete. Run 'make run' to start the server."
	@echo "Copy .env.example to .env and fill in your API keys."

# Install Python dependencies
install: $(VENV)/bin/activate
	$(PIP) install -r requirements.txt

# Create venv if it doesn't exist
$(VENV)/bin/activate:
	python3 -m venv $(VENV)

# Run database migrations
migrate:
	$(MANAGE) makemigrations
	$(MANAGE) migrate

# Create admin superuser
createsuperuser:
	$(MANAGE) createsuperuser

# Open Django shell
shell:
	$(MANAGE) shell

# Run Django system checks
check:
	$(MANAGE) check

# Run tests
test:
	$(MANAGE) test

# Regenerate URLS.md
urls:
	$(MANAGE) show_urls --output URLS.md

# Remove database and venv
clean:
	rm -f db.sqlite3
	rm -rf $(VENV)

# --- Docker ---

docker-build:
	docker compose build

docker-up:
	docker compose up -d

docker-down:
	docker compose down

docker-migrate:
	docker compose exec webapp python manage.py migrate
	docker compose exec webapp python manage.py createcachetable || true

docker-logs:
	docker compose logs -f webapp
