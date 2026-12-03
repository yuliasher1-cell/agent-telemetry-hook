.PHONY: up down demo test dashboard dry-run

up:            ## start OTel Collector + Prometheus + Grafana
	docker compose up -d
	@echo "Grafana:    http://localhost:3000  (admin / admin)"
	@echo "Prometheus: http://localhost:9090"

down:
	docker compose down

demo:          ## send 60 mock agent runs through the hook
	python3 -m demo.mock_agent --runs 60 --delay 0.5

dry-run:       ## print the OTLP payload instead of sending it
	AGENT_TELEMETRY_DRY_RUN=1 python3 -m demo.mock_agent --runs 1 --delay 0

test:
	python3 -m pytest -v

dashboard:     ## regenerate the Grafana dashboard JSON
	python3 observability/grafana/build_dashboard.py
