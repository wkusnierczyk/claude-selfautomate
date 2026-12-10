# Checks, the same here and in CI.
PYTHON ?= python3
CLAUDE ?= claude

.PHONY: check test mod-test validate

check: test validate mod-test

test:
	$(PYTHON) -W error::ResourceWarning -m unittest discover -s tests -t .

validate:
	$(CLAUDE) plugin validate --strict .
	$(CLAUDE) plugin validate --strict .claude-plugin/plugin.json

# The mod's own tests, once there is a mod.
mod-test:
	@if ls hooks/*.test.ts* >/dev/null 2>&1; then $(CLAUDE) plugin test .; else echo "no mod tests yet"; fi
