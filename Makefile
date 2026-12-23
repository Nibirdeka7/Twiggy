PYTHON := backend/.venv/Scripts/python.exe
PYTEST := backend/.venv/Scripts/pytest.exe

.PHONY: migrate seed test eval eval-traps dev-backend dev-frontend

migrate:
	$(PYTHON) backend/scripts/migrate.py

seed:
	$(PYTHON) backend/scripts/seed.py

test:
	$(PYTEST) backend/tests/unit -v

eval:
	$(PYTHON) evals/run_evals.py --base-url http://127.0.0.1:8000 --intents data/intents.json --limit 40 --output evals/reports/v1_baseline.md

eval-traps:
	$(PYTHON) evals/run_evals.py --base-url http://127.0.0.1:8000 --intents data/intents.json --traps evals/cases/adversarial_traps.json --limit 40 --output evals/reports/v1_baseline_with_traps.md

dev-backend:
	cd backend && .\.venv\Scripts\python.exe -c "import asyncio, uvicorn; asyncio.run(uvicorn.Server(uvicorn.Config('app.main:app', host='127.0.0.1', port=8000)).serve(), loop_factory=asyncio.SelectorEventLoop)"

dev-frontend:
	cd frontend && npm.cmd run dev
