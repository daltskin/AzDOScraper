.PHONY: help install install-dev clean lint format test run venv upgrade-deps check

# Default target
help:
	@echo "Azure DevOps Scraper - Available targets:"
	@echo ""
	@echo "  make install        - Install dependencies"
	@echo "  make install-dev    - Install development dependencies"
	@echo "  make venv           - Create virtual environment"
	@echo "  make clean          - Remove generated files and caches"
	@echo "  make lint           - Run linting checks (flake8, pylint)"
	@echo "  make format         - Format code with black"
	@echo "  make check          - Run all checks (lint + format check)"
	@echo "  make test           - Run tests with coverage"
	@echo "  make test-verbose   - Run tests with detailed coverage report"
	@echo "  make run            - Run the scraper (requires AZDO_ORG, AZDO_PROJECT, AZDO_PAT)"
	@echo "  make upgrade-deps   - Upgrade dependencies to latest versions"
	@echo ""
	@echo "Example usage:"
	@echo "  make AZDO_ORG=https://dev.azure.com/myorg AZDO_PROJECT=MyProject AZDO_PAT=token run"
	@echo "  make AZDO_ORG=https://dev.azure.com/myorg AZDO_PROJECT=MyProject AZDO_PAT=token KEYWORDS=my-keywords.txt run"
	@echo "  make AZDO_ORG=https://dev.azure.com/myorg AZDO_PROJECT=MyProject AZDO_PAT=token CASE_SENSITIVE=true run"
	@echo "  make AZDO_ORG=https://dev.azure.com/myorg AZDO_PROJECT=MyProject AZDO_PAT=token DEBUG=true run"
	@echo "  make AZDO_ORG=https://dev.azure.com/myorg AZDO_PROJECT=MyProject AZDO_PAT=token ALL_BRANCHES=true run"
	@echo "  make AZDO_ORG=https://dev.azure.com/myorg AZDO_PROJECT=MyProject AZDO_PAT=token WHOLE_WORD_ONLY=true run"

# Install production dependencies
install:
	pip install -r requirements.txt

# Install development dependencies
install-dev: install
	pip install black flake8 pylint pytest pytest-asyncio pytest-cov

# Create virtual environment
venv:
	python3 -m venv venv
	@echo ""
	@echo "Virtual environment created. Activate it with:"
	@echo "  source venv/bin/activate"

# Clean up generated files
clean:
	find . -type f -name '*.pyc' -delete
	find . -type d -name '__pycache__' -delete
	find . -type d -name '*.egg-info' -exec rm -rf {} +
	find . -type d -name '.pytest_cache' -exec rm -rf {} +
	find . -type d -name '.coverage' -delete
	find . -type f -name '.coverage.*' -delete
	rm -rf htmlcov/
	rm -rf dist/
	rm -rf build/

# Run linting checks
lint:
	@echo "Running flake8..."
	-flake8 azdo_scraper.py --max-line-length=120 --ignore=E501,W503
	@echo ""
	@echo "Running pylint..."
	-pylint azdo_scraper.py --disable=C0111,C0103,R0913,R0914 --max-line-length=120

# Format code with black
format:
	black azdo_scraper.py --line-length=120

# Check code formatting without modifying
format-check:
	black azdo_scraper.py --check --line-length=120

# Run all checks
check: format-check lint

# Run tests
test:
	pytest test_azdo_scraper.py -v --cov=azdo_scraper --cov-report=term-missing

# Run tests with detailed output
test-verbose:
	pytest test_azdo_scraper.py -vv --cov=azdo_scraper --cov-report=html --cov-report=term-missing
	@echo ""
	@echo "HTML coverage report generated in htmlcov/index.html"

# Run the scraper (requires environment variables or make arguments)
run:
ifndef AZDO_ORG
	@echo "Error: AZDO_ORG is not set"
	@echo "Usage: make AZDO_ORG=<org_url> AZDO_PROJECT=<project> AZDO_PAT=<token> [KEYWORDS=keywords.txt] [CASE_SENSITIVE=true|false] [DEBUG=true|false] [ALL_BRANCHES=true|false] [WHOLE_WORD_ONLY=true|false] run"
	@exit 1
endif
ifndef AZDO_PROJECT
	@echo "Error: AZDO_PROJECT is not set"
	@echo "Usage: make AZDO_ORG=<org_url> AZDO_PROJECT=<project> AZDO_PAT=<token> [KEYWORDS=keywords.txt] [CASE_SENSITIVE=true|false] [DEBUG=true|false] [ALL_BRANCHES=true|false] [WHOLE_WORD_ONLY=true|false] run"
	@exit 1
endif
ifndef AZDO_PAT
	@echo "Error: AZDO_PAT is not set"
	@echo "Usage: make AZDO_ORG=<org_url> AZDO_PROJECT=<project> AZDO_PAT=<token> [KEYWORDS=keywords.txt] [CASE_SENSITIVE=true|false] [DEBUG=true|false] [ALL_BRANCHES=true|false] [WHOLE_WORD_ONLY=true|false] run"
	@exit 1
endif
	python3 azdo_scraper.py "$(AZDO_ORG)" "$(AZDO_PROJECT)" "$(AZDO_PAT)" $(if $(KEYWORDS),$(KEYWORDS),keywords.txt) $(if $(CASE_SENSITIVE),$(CASE_SENSITIVE),false) $(if $(DEBUG),$(DEBUG),false) $(if $(ALL_BRANCHES),$(ALL_BRANCHES),false) $(if $(WHOLE_WORD_ONLY),$(WHOLE_WORD_ONLY),false)

# Upgrade dependencies to latest versions
upgrade-deps:
	pip install --upgrade aiohttp azure-devops msrest requests
	pip freeze | grep -E '^(aiohttp|azure-devops|msrest|requests)==' > requirements.txt
