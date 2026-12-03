# Локальные проверки и интеграционный стенд (см. tests/README.md).
SHELL := /bin/bash
.DEFAULT_GOAL := test
PYTHON ?= python3
UNIT_GO_TEST_FLAGS ?= -count=1 -timeout 3m
PYTEST_FLAGS ?= -q
GOTESTSUM ?= gotestsum
GOTESTSUM_VERSION ?= v1.12.0
export UNIT_GO_TEST_FLAGS PYTEST_FLAGS GO_TEST_FLAGS RUN GOTESTSUM
COMPOSE_TEST := docker compose -p r-a-test -f docker-compose.yml -f docker-compose.test.yml
GO_TEST_FLAGS ?= -count=1 -timeout 40m -v
RUN ?= .

.PHONY: test test-backend test-python test-parser test-websearch test-frontend test-tools test-report
export REPORT
.PHONY: test-integration stand-up stand-down stand-logs stand-ps test-integration-run

## Все обычные проверки, без запуска Docker и интеграционного стенда.
test:
	@$(PYTHON) scripts/run-tests.py test

## Установить инструмент отчётов Go в каталог GOBIN или GOPATH/bin.
test-tools:
	go install gotest.tools/gotestsum@$(GOTESTSUM_VERSION)

## Показать сохранённый результат без повторного запуска проверок.
test-report:
	@$(PYTHON) scripts/run-tests.py report --report-dir "$$REPORT"

## Go-тесты бэкенда. RUN=TestName выбирает тесты по регулярному выражению.
test-backend:
	@$(PYTHON) scripts/run-tests.py backend

## Сервисы проверяются отдельными процессами: у обоих Python-пакет называется app.
test-python:
	@$(PYTHON) scripts/run-tests.py python

test-parser:
	@$(PYTHON) scripts/run-tests.py parser

test-websearch:
	@$(PYTHON) scripts/run-tests.py websearch

## Проверки состояния диалогов фронтенда.
test-frontend:
	@$(PYTHON) scripts/run-tests.py frontend

## Полный цикл с отчётом после удаления тестового стенда.
test-integration:
	@$(PYTHON) scripts/run-tests.py integration --stand

## Start (or update) the stand and keep it running (for repeated `make test-integration-run`).
stand-up:
	$(COMPOSE_TEST) up -d --build --remove-orphans

## Проверить работающий стенд и сохранить отчёт. RUN=TestName сужает выбор.
test-integration-run:
	@$(PYTHON) scripts/run-tests.py integration

stand-down:
	$(COMPOSE_TEST) down -v --remove-orphans

stand-logs:
	$(COMPOSE_TEST) logs -f --tail=100 $(SVC)

stand-ps:
	$(COMPOSE_TEST) ps
