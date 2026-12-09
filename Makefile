.PHONY: run test lint format typecheck check clean sample-docs ingest-sample-docs

run:
	uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000

# Rebuild seed-data/documents/*.docx from the catalogue JSON in seed-data/.
sample-docs:
	python scripts/seed/generate_sample_documents.py

# Upload and approve the sample documents through the running backend (see seed-data/documents/README.md).
ingest-sample-docs:
	python scripts/ingest_sample_documents.py

test:
	pytest tests/ -v --cov=backend --cov-report=term-missing --cov-fail-under=70

lint:
	ruff check backend/ tests/ eval/

format:
	ruff format backend/ tests/ eval/

typecheck:
	mypy backend/

check: lint format typecheck test

clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -type d -name .pytest_cache -exec rm -rf {} +
	find . -type d -name .ruff_cache -exec rm -rf {} +
