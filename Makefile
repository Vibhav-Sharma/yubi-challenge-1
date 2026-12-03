ifeq ($(OS),Windows_NT)
	PYTHON ?= python
else
	PYTHON ?= python3
endif

.PHONY: install test benchmark portfolio elasticity api run docker-build docker-run clean

install:
	$(PYTHON) -m pip install --no-cache-dir -r requirements.txt

test:
	$(PYTHON) -m pytest -v

portfolio:
	$(PYTHON) -m src.cli --portfolio

elasticity:
	$(PYTHON) -m src.cli --elasticity

benchmark:
	$(PYTHON) -m src.cli --benchmark

run: test benchmark

api:
	$(PYTHON) -m uvicorn src.api.app:app --host 0.0.0.0 --port 8000

docker-build:
	docker build -t yubi-bond-engine .

docker-run:
	docker run --rm yubi-bond-engine

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	rm -rf .pytest_cache .hypothesis

