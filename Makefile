# Usage: make help
PYTHON ?= python
SERVICES := gateway auth catalog orders

.PHONY: help install test test-services test-root up down lint-yaml clean

help:
	@echo "install        install dev dependencies (use a venv)"
	@echo "test           per-service tests + root tests (common/, e2e)"
	@echo "test-services  run each service's own test suite"
	@echo "test-root      run tests/ from the repository root"
	@echo "up             docker compose up --build -d (needs .env)"
	@echo "down           docker compose down"
	@echo "lint-yaml      check that all YAML files parse"
	@echo "clean          remove caches"

install:
	$(PYTHON) -m pip install -r requirements-dev.txt

test: test-services test-root

test-services:
	@set -e; for s in $(SERVICES); do \
	  echo "== $$s =="; (cd services/$$s && $(PYTHON) -m pytest -q); \
	done

test-root:
	$(PYTHON) -m pytest -q tests

up:
	@test -f .env || { echo "Create .env first: cp .env.example .env (and replace CHANGE_ME values)"; exit 1; }
	docker compose up --build -d

down:
	docker compose down

lint-yaml:
	$(PYTHON) -c "import sys,glob,yaml; fs=glob.glob('**/*.yml',recursive=True)+glob.glob('.github/**/*.yml',recursive=True); [yaml.safe_load(open(f)) for f in fs]; print('OK', len(fs), 'YAML files parsed')"

clean:
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
	find . -name .pytest_cache -type d -prune -exec rm -rf {} +
