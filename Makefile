.PHONY: dashboard up load verify benchmark test test-tools check browser audit logs stop package all crud exemplos-redis test-exemplos-redis escala graficos
PYTHON_GRAFICOS ?= .venv-graficos/bin/python
.NOTPARALLEL: all check
.PHONY: otimizar-redis benchmark-otimizado test-otimizacao timeseries graficos-otimizacao
.PHONY: diagnostico benchmark-completo graficos-benchmark-completo
otimizar-redis:
	docker compose exec -T app python -m scripts.optimize_redis
benchmark-otimizado:
	docker compose exec -T app python -m scripts.benchmark_optimized --repetitions 30 --warmup 5
test-otimizacao:
	docker compose exec -T app python -m unittest discover -s tests/optimization -v
timeseries:
	docker compose exec -T app python -m scripts.experiment_timeseries
graficos-otimizacao:
	$(PYTHON_GRAFICOS) -m scripts.plot_optimized
benchmark-completo:
	docker compose exec -T app python -m scripts.benchmark_completo --clients 1 4 16 32 --seconds 3 --label $${LABEL:-execucao}
	docker compose exec -T app python -m scripts.compare_benchmark_completo results/benchmark_completo/$${LABEL:-execucao}.json
graficos-benchmark-completo:
	$(PYTHON_GRAFICOS) -m scripts.plot_benchmark_completo
diagnostico:
	docker compose exec -T app python -m scripts.diagnose_latency --output results/diagnostico/reproducao
up:
	docker compose up -d --build --wait
dashboard:
	docker compose up -d --build --wait app
	@echo "Dashboard atualizada: http://127.0.0.1:8000 (recarregue a página)"
load:
	docker compose exec -T app python -m scripts.load --records 1000000
verify:
	docker compose exec -T app python -m scripts.verify
benchmark:
	docker compose exec -T app python -m scripts.benchmark --repetitions 30 --warmup 5
test:
	@mkdir -p results
	@docker compose exec -T app python -m unittest discover -s tests -v > results/tests.log 2>&1 || { cat results/tests.log; exit 1; }
	@cat results/tests.log
browser:
	npm run test:browser
test-tools:
	docker compose exec -T app python -m unittest discover -s tests/scalability -p 'test_*.py' -v
check: test test-exemplos-redis test-tools audit
crud:
	docker compose exec -T app python -m scripts.crud_demo
exemplos-redis:
	docker compose exec -T app python exemplos/redis/01_crud_hash.py
	docker compose exec -T app python exemplos/redis/02_historico_sensor.py
	docker compose exec -T app python exemplos/redis/03_cache_ttl.py
test-exemplos-redis:
	docker compose exec -T app python -m unittest discover -s exemplos/redis -p 'test_*.py' -v
audit:
	python3 scripts/audit_delivery.py
logs:
	docker compose logs --tail 50 app
stop:
	docker compose stop
escala:
	python3 -m scripts.compare_scales
graficos:
	$(PYTHON_GRAFICOS) -m scripts.plot_load_tests
package:
	python3 scripts/package_delivery.py
all: up load verify test benchmark

.PHONY: preparar-central test-central benchmark-central graficos-central
preparar-central:
	docker compose exec -T app python -m scripts.prepare_live
test-central:
	docker compose exec -T app python -m unittest discover -s tests/live -v
benchmark-central:
	docker compose exec -T app python -m scripts.benchmark_live
graficos-central:
	$(PYTHON_GRAFICOS) -m scripts.plot_live

.PHONY: verificar-equivalencia experimento-trigger
verificar-equivalencia:
	docker compose exec -T app python -m scripts.verify_equivalence_random
experimento-trigger:
	docker compose exec -T app python -m scripts.experiment_pg_trigger_rollup

.PHONY: test-cache benchmark-cache graficos-cache
test-cache:
	docker compose exec -T app python -m unittest discover -s tests/cache -v
benchmark-cache:
	docker compose exec -T app python -m scripts.benchmark_cache --label $${LABEL:-cache_aside}
graficos-cache:
	$(PYTHON_GRAFICOS) -m scripts.plot_cache_aside --report results/benchmark_completo/$${LABEL:-cache_aside}.json

.PHONY: graficos-arquitetura prints
graficos-arquitetura:
	$(PYTHON_GRAFICOS) -m scripts.plot_arquitetura
prints:
	$(PYTHON_GRAFICOS) -m scripts.capture_prints

.PHONY: benchmark-tres-cenarios graficos-tres-cenarios graficos-slides
benchmark-tres-cenarios:
	docker compose exec -T app python -m scripts.benchmark_tres_cenarios --label $${LABEL:-tres_cenarios}
graficos-tres-cenarios:
	$(PYTHON_GRAFICOS) -m scripts.plot_tres_cenarios
graficos-slides:
	$(PYTHON_GRAFICOS) -m scripts.plot_slides
