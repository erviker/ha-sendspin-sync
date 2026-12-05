.PHONY: dev dev-real dev-restart dev-down dev-logs dev-reset test test-py test-js test-ha

dev:            ## start the dev HA with the fake Music Assistant
	scripts/dev.sh up fake
dev-real:       ## start the dev HA for the real Music Assistant (real speakers!)
	scripts/dev.sh up real
dev-restart:    ## restart the dev HA (Python changes)
	scripts/dev.sh restart
dev-down:
	scripts/dev.sh down
dev-logs:
	scripts/dev.sh logs
dev-reset:      ## remove the dev HA and its config
	scripts/dev.sh reset

test: test-py test-js test-ha
test-py:
	python3 -m pytest -q
PYTHON ?= python3
test-js:
	PYTHON=$(PYTHON) node --test "tests/js/*.test.mjs"
test-ha:        ## config flows, entities, services in a throwaway HA container
	scripts/dev.sh test-ha
