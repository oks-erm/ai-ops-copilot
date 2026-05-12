.PHONY: install setup start stop servers orchestrator pull-model clean help

PYTHON   := python3.11
VENV     := .venv
PIP      := $(VENV)/bin/pip
PY       := $(VENV)/bin/python
UVICORN  := $(VENV)/bin/uvicorn
MODEL    ?= qwen2.5:7b

# ── Setup ─────────────────────────────────────────────────────────────────────
install:
	$(PYTHON) -m venv $(VENV)
	$(PIP) install --upgrade pip
	$(PIP) install -r requirements.txt
	cp -n .env.example .env || true
	mkdir -p data/workspace logs
	@echo "\n✓ Done. Edit .env, run 'make pull-model', then 'make start'"

setup: install pull-model

pull-model:
	ollama pull $(MODEL)
	@echo "✓ Model $(MODEL) ready"

# ── Local dev (processes in background) ──────────────────────────────────────
servers:
	@echo "Starting MCP servers..."
	$(PY) -m mcp_servers.filesystem.server &
	$(PY) -m mcp_servers.git.server &
	$(PY) -m mcp_servers.database.server &
	$(PY) -m mcp_servers.terminal.server &
	$(PY) -m mcp_servers.tasks.server &
	$(PY) -m mcp_servers.memory.server &
	@echo "✓ MCP servers started (ports 8001-8006)"

orchestrator:
	$(UVICORN) orchestrator.main:app --reload --host 0.0.0.0 --port 8000

start: servers
	@sleep 2
	$(UVICORN) orchestrator.main:app --reload --host 0.0.0.0 --port 8000

stop:
	@pkill -f "mcp_servers" || true
	@pkill -f "orchestrator.main" || true
	@echo "✓ Stopped"

# ── Docker ────────────────────────────────────────────────────────────────────
docker-build:
	docker compose build

docker-up:
	docker compose up -d
	@echo "✓ Stack running — http://localhost:8000"

docker-down:
	docker compose down

docker-logs:
	docker compose logs -f orchestrator

# ── Individual MCP servers (debugging) ───────────────────────────────────────
mcp-fs:
	$(PY) -m mcp_servers.filesystem.server

mcp-git:
	$(PY) -m mcp_servers.git.server

mcp-db:
	$(PY) -m mcp_servers.database.server

mcp-terminal:
	$(PY) -m mcp_servers.terminal.server

mcp-tasks:
	$(PY) -m mcp_servers.tasks.server

mcp-memory:
	$(PY) -m mcp_servers.memory.server

# ── Utils ─────────────────────────────────────────────────────────────────────
clean:
	rm -rf $(VENV) __pycache__ **/__pycache__ data/*.db logs/*.log

help:
	@echo "AI Ops Copilot — available targets:"
	@echo "  make install      — create venv and install deps"
	@echo "  make pull-model   — pull Ollama model (default: qwen2.5:7b)"
	@echo "  make start        — start MCP servers + orchestrator locally"
	@echo "  make stop         — stop all background processes"
	@echo "  make docker-up    — start full stack in Docker"
	@echo "  make docker-down  — stop Docker stack"
	@echo "  make mcp-memory   — run memory MCP server in foreground"
	@echo "  make clean        — remove venv and temp files"
