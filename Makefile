PYTHON ?= python3

.PHONY: demo test ui e2e check package

demo:
	$(PYTHON) -m tracediff demo

test:
	$(PYTHON) -m pytest -q

ui:
	cd frontend && npm ci && npm run build && npm run standalone

e2e:
	cd frontend && npm test

check:
	ruff check tracediff tests examples scripts
	ruff format --check tracediff tests examples scripts
	$(PYTHON) -m pytest -q --cov=tracediff --cov-fail-under=85

package:
	$(PYTHON) -m build
	$(PYTHON) scripts/portable.py
