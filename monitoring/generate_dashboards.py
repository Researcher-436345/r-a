"""Воспроизводимая сборка дашбордов Grafana: только Prometheus, без пользовательских ID."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "grafana" / "dashboards"
DS = {"type": "prometheus", "uid": "prometheus"}


def dashboard(uid: str, title: str, note: str) -> dict:
    return {"uid": uid, "title": title, "tags": ["Odyssey", "monitoring"], "timezone": "utc",
            "schemaVersion": 39, "version": 1, "editable": False, "refresh": "30s",
            "time": {"from": "now-24h", "to": "now"}, "panels": [
                {"id": 1, "type": "text", "title": "Как читать показатели", "gridPos": {"x": 0, "y": 0, "w": 24, "h": 4},
                 "options": {"mode": "markdown", "content": note}}],
            "links": [{"title": title, "type": "link", "url": "/grafana/d/" + key, "keepTime": True}
                      for key, title in [("ra-overview", "Общее состояние"), ("ra-product", "Продукт"),
                                         ("ra-reliability", "Надёжность"), ("ra-llm", "LLM и расходы"), ("ra-infrastructure", "Инфраструктура")]]}


def panel(d: dict, title: str, query: str | list[tuple[str, str]], x: int, y: int, w: int = 12, h: int = 8,
          kind: str = "timeseries", unit: str = "short", legend: str = "{{service}}", description: str = "") -> dict:

    targets = [(query, legend)] if isinstance(query, str) else query
    p = {"id": len(d["panels"]) + 1, "title": title, "description": description, "type": kind,
         "datasource": DS, "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "targets": [{"refId": chr(65 + i), "expr": expr, "legendFormat": label, "datasource": DS,
                      "instant": kind in {"stat", "bargauge", "table"}, "range": kind not in {"stat", "bargauge", "table"}}
                     for i, (expr, label) in enumerate(targets)],
         "fieldConfig": {"defaults": {"unit": unit, "noValue": "Нет данных", "decimals": 2,
                                        "color": {"mode": "palette-classic"}}, "overrides": []},
         "options": {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}}}
    if kind in {"stat", "bargauge"}:
        p["options"] = {"reduceOptions": {"calcs": ["lastNotNull"], "values": False}, "textMode": "auto", "colorMode": "none"}
    elif kind == "table":
        p["options"] = {"showHeader": True, "cellHeight": "sm"}
        for target in p["targets"]:
            target["format"] = "table"

    d["panels"].append(p)

    return p


def ratio(metric: str, numerator: str, denominator: str, group: str = "") -> str:
    agg = f"max by ({group})" if group else "max"
    return f'{agg}({metric}{{{numerator}}}) / {agg}({metric}{{{denominator}}})'


REGISTRATION_NOTE = (
    "Для обычных аккаунтов отсчёт идёт от регистрации, для @odyssey.test — от первого входа через браузер. "
    "Адреса @example.com исключены. "
)


def registrations(d: dict) -> None:

    cards = [
        ("Регистраций всего", "max(ra_product_registered_users)"),
        ("Новые за 24 ч", 'max(ra_product_new_registrations{window="1d"})'),
        ("Новые за 7 дней", 'max(ra_product_new_registrations{window="7d"})'),
        ("Новые за 30 дней", 'max(ra_product_new_registrations{window="30d"})'),
    ]

    for i, (title, query) in enumerate(cards):
        card = panel(d, title, query, i * 6, 4, 6, 4, "stat", "none", "")
        card["fieldConfig"]["defaults"]["decimals"] = 0


def retention_cards(d: dict, y: int, *, all_time: bool) -> None:

    metric = "ra_product_retention_all_users" if all_time else "ra_product_retention_users"
    scope = "вся история" if all_time else "последние 30 групп"
    description = (
        "Учитываем всех, чей день возврата полностью попал в историю наблюдений."
        if all_time else
        "Берём регистрации за 30 последних дат, для которых полностью прошёл день возврата. "
        "Каждая дата регистрации образует одну группу."
    )

    for i, day in enumerate((7, 30)):
        returned = f'max({metric}{{period="d{day}",state="returned"}})'
        eligible = f'max({metric}{{period="d{day}",state="eligible"}})'
        queries = [
            (f"{returned} / ({eligible} > 0)", "Доля"),
            (returned, "Вернулись"),
            (eligible, "Учтено"),
        ]
        card = panel(d, f"Retention D{day} · {scope}", queries, i * 12, y, 12, 4, "stat", "none",
            description=f"Активность ровно на {day}-й календарный день после старта по UTC. {description}")
        card["options"].update({"textMode": "value_and_name", "graphMode": "none", "wideLayout": False})
        card["fieldConfig"]["defaults"]["decimals"] = 0
        card["fieldConfig"]["overrides"] = [{
            "matcher": {"id": "byFrameRefID", "options": "A"},
            "properties": [{"id": "unit", "value": "percentunit"}, {"id": "decimals", "value": 2}],
        }]


def build() -> list[dict]:
    overview = dashboard("ra-overview", "Odyssey · Общее состояние",
        REGISTRATION_NOTE +
        "Новые регистрации и активность показаны за последние 1, 7 и 30 суток. "
        "Карточки D7 и D30 учитывают всех, чей день возврата мы наблюдали целиком. "
        "Показатели аккаунтов обновляются раз в 15 минут, гостевых браузеров — раз в минуту.")
    panel(overview, "С результатом за 7 дней", 'max(ra_product_value_users{window="7d"})', 0, 8, 6, 4, "stat", legend="")
    panel(overview, "WAU", 'max(ra_product_active_users{window="7d"})', 6, 8, 6, 4, "stat", legend="")
    panel(overview, "MAU", 'max(ra_product_active_users{window="30d"})', 12, 8, 6, 4, "stat", legend="")
    retention_cards(overview, 12, all_time=True)
    panel(overview, "BRR7", ratio("ra_product_project_return_projects", 'period="7d",state="returned"', 'period="7d",state="eligible"'), 18, 8, 6, 4, "stat", "percentunit", "")
    panel(overview, "Зарегистрированные · активная аудитория", 'max by (window)(ra_product_active_users)', 0, 16, legend="{{window}}")
    panel(overview, "Retention · последние 30 групп по дате регистрации", ratio("ra_product_retention_users", 'state="returned"', 'state="eligible"', "period"), 12, 16, unit="percentunit", legend="{{period}}")
    panel(overview, "Доступность проверяемых сценариев", 'probe_success{job="probes"}', 0, 24, legend="{{instance}}")
    alerts = panel(overview, "Активные алерты", 'sum(ALERTS{alertstate="firing"}) or vector(0)', 12, 24,
        kind="stat", legend="", description="Текущее число сработавших алертов. Причины перечислены в таблице ниже.")
    alerts["fieldConfig"]["defaults"].update({
        "decimals": 0,
        "min": 0,
        "color": {"mode": "thresholds"},
        "thresholds": {"mode": "absolute", "steps": [
            {"color": "green", "value": None},
            {"color": "red", "value": 1},
        ]},
    })
    alerts["options"]["colorMode"] = "value"
    alert_list = panel(overview, "Причины активных алертов",
        'max by(alertname,severity,sort,service)(ALERTS{alertstate="firing"})', 0, 32, 24, 7,
        kind="table", legend="", description="FeedRefreshStale означает, что русская лента указанной сортировки не обновлялась более двух часов. Пустая таблица означает отсутствие активных алертов.")
    alert_list["transformations"] = [{"id": "organize", "options": {
        "excludeByName": {"Time": True, "Value": True},
        "indexByName": {"alertname": 0, "severity": 1, "sort": 2, "service": 3},
        "renameByName": {"alertname": "Алерт", "severity": "Важность", "sort": "Сортировка", "service": "Сервис"},
    }}]

    guest_stats = [
        ("Гости · DAU", 'max(ra_guest_active_browsers{window="1d"})'),
        ("Гости · WAU", 'max(ra_guest_active_browsers{window="7d"})'),
        ("Гости · MAU", 'max(ra_guest_active_browsers{window="30d"})'),
        ("Гости · сессии за 7 дней", 'max(ra_guest_sessions{window="7d"})'),
        ("Гости · открытия статей за 7 дней", 'max(ra_guest_paper_opens{window="7d"})'),
        ("Гости · с результатом за 7 дней", 'max(ra_guest_value_browsers{window="7d"})'),
    ]
    for i, (title, query) in enumerate(guest_stats):
        panel(overview, title, query, i * 4, 39, 4, 4, "stat", legend="",
            description="Гостевой браузер без авторизации. Очистка данных браузера создаёт нового гостя. Локальные проверки исключены.")
    panel(overview, "Гости · активные браузеры", 'max by(window)(ra_guest_active_browsers)', 0, 43, legend="{{window}}")
    panel(overview, "Гости · просмотры страниц за 7 дней", 'max by(source)(ra_guest_page_views{window="7d"})', 12, 43, legend="{{source}}")
    registrations(overview)

    product = dashboard("ra-product", "Odyssey · Продукт и воронки",
        REGISTRATION_NOTE +
        "Для retention здесь берём 30 последних дат старта с полным периодом наблюдения. "
        "В «Общем состоянии» показана вся история. D7 и D30 означают возврат в конкретный день, W1 — в дни 1–7, W2 — 8–14, W4 — 22–28. "
        "Активация — просмотр результата за первые 7 суток. BRR — возврат к проекту в другой день. Гости показаны отдельно внизу.")
    panel(product, "Активировано за 7 дней", ratio("ra_product_activation_users", 'state="activated"', 'state="eligible"'), 0, 4, 6, 4, "stat", "percentunit", "")
    panel(product, "Размер когорты активации", 'max(ra_product_activation_users{state="eligible"})', 6, 4, 6, 4, "stat", legend="")
    panel(product, "Время до результата: медиана", 'max(ra_product_time_to_first_value_seconds{quantile="0.5"})', 12, 4, 6, 4, "stat", "s", "")
    panel(product, "Время до результата: p90", 'max(ra_product_time_to_first_value_seconds{quantile="0.9"})', 18, 4, 6, 4, "stat", "s", "")
    panel(product, "Feature adoption / MAU", 'max by (feature)(ra_product_feature_users) / scalar(max(ra_product_active_users{window="30d"}))', 0, 8, kind="bargauge", unit="percentunit", legend="{{feature}}")
    panel(product, "Использований на активного пользователя за 30 дней", 'max by (feature)(ra_product_feature_uses) / scalar(max(ra_product_active_users{window="30d"}))', 12, 8, kind="bargauge", legend="{{feature}}")
    panel(product, "Пользователи функций за 30 дней", 'max by (feature)(ra_product_feature_users)', 0, 16, legend="{{feature}}")
    panel(product, "Использование: медиана и p90, включая нули", 'max by (feature,quantile)(ra_product_feature_usage_quantile)', 12, 16, legend="{{feature}} · {{quantile}}")
    panel(product, "Retention: числители и знаменатели", 'max by (period,state)(ra_product_retention_users)', 0, 24, legend="{{period}} · {{state}}")
    panel(product, "Возвраты к проектам BRR7 / BRR30", ratio("ra_product_project_return_projects", 'state="returned"', 'state="eligible"', "period"), 12, 24, unit="percentunit", legend="{{period}}")
    panel(product, "Проекты: размер зрелых когорт", 'max by (period)(ra_product_project_return_projects{state="eligible"})', 0, 32, legend="{{period}}")
    panel(product, "Активация проекта за 7 дней", ratio("ra_product_project_activation_projects", 'state="activated"', 'state="eligible"'), 12, 32, unit="percentunit", legend="")
    panel(product, "Поиск: завершения, открытия и сохранения", 'max by (feature,stage)(ra_product_search_funnel_actions)', 0, 40, legend="{{feature}} · {{stage}}")
    panel(product, "Итоги действий за 30 дней", 'max by (feature,outcome)(ra_product_action_results)', 12, 40, legend="{{feature}} · {{outcome}}")
    panel(product, "Полезность среди оценивших", 'sum(ra_product_feedback_results{feedback="helpful"}) / sum(ra_product_feedback_results)', 0, 48, unit="percentunit", legend="")
    panel(product, "Обратная связь и дальнейшие действия", [("max by (feedback)(ra_product_feedback_results)", "{{feedback}}"), ("max by (action)(ra_product_result_actions)", "{{action}}")], 12, 48)
    panel(product, "Покрытие оценками", 'sum(ra_product_feedback_results) / sum(ra_product_feature_uses)', 0, 56, 6, 4, "stat", "percentunit", "")
    panel(product, "Действия без завершения >30 минут", 'max(ra_product_stalled_actions)', 6, 56, 6, 4, "stat", legend="")
    panel(product, "Давность пересчёта", 'time()-max(ra_product_aggregation_last_success_timestamp_seconds)', 12, 56, 6, 4, "stat", "s", "")
    panel(product, "Сбор событий начат", '1000*max(ra_product_tracking_started_timestamp_seconds)', 18, 56, 6, 4, "stat", "dateTimeAsIso", "")
    panel(product, "Действий с итогом на MAU за 30 дней", 'sum by(feature)(max by(feature,outcome)(ra_product_action_results{outcome=~"success|failed|cancelled"})) / scalar(max(ra_product_active_users{window="30d"}))', 0, 60, 24, 8, kind="bargauge", legend="{{feature}}", description="Логические действия с известным итогом; повторы HTTP дедуплицированы. Ожидание подготовки обзора и действия без завершения исключены. Просмотры готовых результатов и обращения к LLM показаны отдельно.")

    for i, (title, query) in enumerate(guest_stats[:3]):
        panel(product, title, query, i * 6, 68, 6, 4, "stat", legend="")
    panel(product, "Гости · браузеров с начала учёта", 'max(ra_guest_known_browsers)', 18, 68, 6, 4, "stat", legend="",
        description="Случайный ID сохраняется в браузере. Это число браузеров, а не установленных личностей; вход в аккаунт переключает учёт без объединения истории.")
    panel(product, "Гости · сессии", 'max by(window)(ra_guest_sessions)', 0, 72, legend="{{window}}")
    panel(product, "Гости · открытия PDF статей", 'max by(window)(ra_guest_paper_opens)', 12, 72, legend="{{window}}",
        description="PDF готов и открыт в видимой части интерфейса. Просмотры страницы статьи без открытия PDF учитываются отдельно.")
    panel(product, "Гости · браузеры по функциям за 30 дней", 'max by(feature)(ra_guest_feature_browsers)', 0, 80, kind="bargauge", legend="{{feature}}")
    panel(product, "Гости · использования функций за 30 дней", 'max by(feature)(ra_guest_feature_uses)', 12, 80, kind="bargauge", legend="{{feature}}",
        description="Просмотры готовых результатов. Функции, требующие входа, остаются недоступными гостям.")
    panel(product, "Гости · D7 / D30 retention", ratio("ra_guest_retention_browsers", 'state="returned"', 'state="eligible"', "period"), 0, 88, unit="percentunit", legend="{{period}}",
        description="Возврат того же браузера в конкретный день после первого появления. Только полностью наблюдавшиеся когорты; до их созревания — «Нет данных».")
    panel(product, "Гости · размеры когорт retention", 'max by(period,state)(ra_guest_retention_browsers)', 12, 88, legend="{{period}} · {{state}}")
    panel(product, "Гости · итоги серверных действий за 30 дней", 'max by(feature,outcome)(ra_guest_action_results)', 0, 96, legend="{{feature}} · {{outcome}}",
        description="Итог фиксирует сервер, клиент не может отправить action_finished. Учитываются доступные гостям функции, в том числе перевод.")
    panel(product, "Гости · просмотры страниц за 30 дней", 'max by(source)(ra_guest_page_views{window="30d"})', 12, 96, legend="{{source}}")
    panel(product, "Гости · давность пересчёта", 'time()-max(ra_guest_aggregation_last_success_timestamp_seconds)', 0, 104, 12, 4, "stat", "s", "")
    panel(product, "Гости · сбор событий начат", '1000*max(ra_guest_tracking_started_timestamp_seconds)', 12, 104, 12, 4, "stat", "dateTimeAsIso", "")

    # Добавляем верхние строки после существующих панелей, чтобы сохранить их ID в ссылках Grafana.
    for existing in product["panels"][1:]:
        existing["gridPos"]["y"] += 8
    registrations(product)
    retention_cards(product, 8, all_time=False)

    for report in (overview, product):
        report["panels"].sort(key=lambda item: (item["gridPos"]["y"], item["gridPos"]["x"]))

    reliable = dashboard("ra-reliability", "Odyssey · Надёжность приложения",
        "Итог SSE определяется по done/error, а не по HTTP 200. Время до первого содержимого исключает сообщения прогресса. "
        "Ошибки генерации, отмены и ожидание готовности обзора разделены. Проверки blackbox здесь выполняются с того же VPS; "
        "для обнаружения потери всего сервера нужна независимая внешняя проверка.")
    panel(reliable, "Доступность сценариев", 'probe_success{job="probes"}', 0, 4, legend="{{instance}}")
    panel(reliable, "Состояние сбора метрик", 'up{job=~"application|python"}', 12, 4, legend="{{service}}")
    panel(reliable, "HTTP запросов/с", 'sum by(service)(rate(ra_http_requests_total{route!="/health"}[$__rate_interval]))', 0, 12)
    panel(reliable, "HTTP 5xx", 'sum by(service)(rate(ra_http_requests_total{status=~"5.."}[$__rate_interval]))', 12, 12)
    panel(reliable, "HTTP задержка p95", 'histogram_quantile(0.95,sum by(le,service)(rate(ra_http_request_duration_seconds_bucket{route!="/health"}[$__rate_interval])))', 0, 20, unit="s")
    panel(reliable, "Завершение пользовательских действий", 'sum by(feature,outcome)(rate(ra_action_results_total[$__rate_interval]))', 12, 20, legend="{{feature}} · {{outcome}}")
    panel(reliable, "Время до первого содержимого p95", 'histogram_quantile(0.95,sum by(le,feature)(rate(ra_action_first_content_seconds_bucket[$__rate_interval])))', 0, 28, unit="s", legend="{{feature}}")
    panel(reliable, "Полное время действия p95", 'histogram_quantile(0.95,sum by(le,feature)(rate(ra_action_duration_seconds_bucket[$__rate_interval])))', 12, 28, unit="s", legend="{{feature}}")
    panel(reliable, "Очередь PDF", 'sum by(state)(ra_queue_tasks)', 0, 36, legend="{{state}}")
    panel(reliable, "Возраст старейшей ожидающей задачи", 'max(ra_queue_oldest_pending_age_seconds)', 12, 36, unit="s", legend="")
    panel(reliable, "Задачи: попытки и ошибки", 'sum by(type,outcome)(rate(ra_job_attempts_total[$__rate_interval]))', 0, 44, legend="{{type}} · {{outcome}}")
    panel(reliable, "Давность обновления русской ленты", 'time()-ra_feed_refresh_last_success_timestamp_seconds', 12, 44,
        unit="s", legend="{{sort}}", description="Время с публикации последнего готового русского списка. Плановое обновление — каждые 15 минут; через два часа срабатывает алерт. При ошибке пользователи продолжают видеть предыдущий список.")
    panel(reliable, "Попадания в кэш", 'sum by(cache)(rate(ra_cache_requests_total{outcome="hit"}[$__rate_interval])) / sum by(cache)(rate(ra_cache_requests_total[$__rate_interval]))', 0, 52,
        unit="percentunit", legend="{{cache}}", description="Доля обращений, для которых готовый результат уже сохранён. При отсутствии обращений значение не определено. Ошибка генерации не сохраняется в кэш: повторная попытка снова считается промахом.")
    panel(reliable, "Запись аналитики", 'sum by(producer,outcome)(increase(ra_analytics_event_writes_total[$__range]))', 12, 52, legend="{{producer}} · {{outcome}}")
    panel(reliable, "Обращения к кэшу за последний час", 'sum by(cache,outcome)(increase(ra_cache_requests_total[1h]))', 0, 60,
        legend="{{cache}} · {{outcome}}", description="hit — найден готовый результат; miss — нужна генерация. Счётчики Prometheus дают оценку числа обращений за час.")
    panel(reliable, "Ошибки подготовки ленты за последний час", 'sum(increase(ra_feed_refresh_errors_total[1h]))', 12, 60,
        legend="", description="Неудачные фоновые циклы подготовки русской ленты. При повторяющихся ошибках проверить модель и логи сервиса feed.")

    proxy_checks = [
        ("Туннель RU → FI", "tunnel"),
        ("OpenAI через FI", "openai"),
        ("OpenRouter через FI", "openrouter"),
    ]

    for index, (title, component) in enumerate(proxy_checks):
        query = (
            f'probe_success{{job="api-proxy",component="{component}"}} '
            'and on(job,instance) (up{job="api-proxy"} == 1)'
        )
        status = panel(
            reliable, title, query, index * 8, 68, 8, 4,
            kind="stat", legend="",
            description="Проверка раз в минуту. У API проверяется штатный HTTP 401 без ключа; генерация и расход токенов не запускаются. Доступность генераций и ошибки ключей отражаются в показателях LLM. При потере сбора метрик показано «Нет данных».",
        )
        status["fieldConfig"]["defaults"].update({
            "min": 0,
            "max": 1,
            "decimals": 0,
            "color": {"mode": "thresholds"},
            "thresholds": {"mode": "absolute", "steps": [
                {"color": "red", "value": None},
                {"color": "green", "value": 1},
            ]},
            "mappings": [{"type": "value", "options": {
                "0": {"text": "Недоступен", "color": "red"},
                "1": {"text": "Доступен", "color": "green"},
            }}],
        })
        status["options"]["colorMode"] = "value"

    panel(reliable, "Доступность маршрута зарубежных API", 'probe_success{job="api-proxy"}', 0, 72,
        legend="{{component}}", description="История туннеля и достижимости провайдеров через FI. Для API успешной считается проверка с ожидаемым HTTP 401 без ключа.")
    panel(reliable, "Время проверки маршрута зарубежных API", 'probe_duration_seconds{job="api-proxy"}', 12, 72,
        unit="s", legend="{{component}}", description="Время сетевой проверки через SSH-туннель. Длительность генерации учитывается отдельно в показателях LLM.")

    llm = dashboard("ra-llm", "Odyssey · LLM и расходы",
        "Стоимость — только суммы, явно возвращённые провайдером; это мониторинг наблюдаемых расходов, а не сверка счёта. "
        "Пропущенные usage/cost не превращаются в бесплатные запросы: покрытие показывается отдельно. "
        "Первые короткие интервалы и перезапуски ограничивают точность increase(). Тексты запросов и ответов не экспортируются.")
    panel(llm, "Сообщённые расходы за выбранный период", 'sum(increase(ra_llm_reported_cost_dollars_total[$__range]))', 0, 4, 6, 4, "stat", "currencyUSD", "")
    panel(llm, "Покрытие отчётами стоимости", 'sum(increase(ra_llm_usage_reports_total{kind="cost"}[$__range]))/sum(increase(ra_llm_usage_reports_total{kind=~"cost|missing_cost"}[$__range]))', 6, 4, 6, 4, "stat", "percentunit", "")
    calls = panel(llm, "Вызовы провайдеров (оценка)", 'sum(increase(ra_llm_requests_total[$__range]))', 12, 4, 6, 4,
        "stat", legend="", description="Оценка за выбранный период, включая повторы и ошибки. Prometheus экстраполирует increase() до границ периода, поэтому исходное значение может быть дробным. На панели оно округлено.")
    calls["fieldConfig"]["defaults"]["decimals"] = 0
    panel(llm, "Доля кэшированных обзоров", 'sum(increase(ra_action_results_total{feature="summary",cache="hit",outcome="success"}[$__range])) / sum(increase(ra_action_results_total{feature="summary",outcome="success"}[$__range]))', 18, 4, 6, 4, "stat", "percentunit", "")
    panel(llm, "Расходы по функциям и моделям", 'sum by(model,feature)(increase(ra_llm_reported_cost_dollars_total[$__range]))', 0, 8, unit="currencyUSD", legend="{{feature}} · {{model}}")
    panel(llm, "Токены в минуту", '60 * sum by(model,feature,direction)(rate(ra_llm_tokens_total[$__rate_interval]))', 12, 8,
        legend="{{feature}} · {{direction}} · {{model}}", description="Скорость расхода токенов, усреднённая по интервалу графика. input — вход, output — ответ, cached_input — кэшированная часть входа; её не нужно прибавлять к input повторно.")
    panel(llm, "Итоги обращений к провайдерам", 'sum by(model,outcome)(rate(ra_llm_requests_total[$__rate_interval]))', 0, 16, legend="{{model}} · {{outcome}}")
    panel(llm, "Задержка провайдера p95", 'histogram_quantile(0.95,sum by(le,model,feature)(rate(ra_llm_request_duration_seconds_bucket[$__rate_interval])))', 12, 16, unit="s", legend="{{feature}} · {{model}}")
    panel(llm, "Наличие usage и cost", 'sum by(kind)(increase(ra_llm_usage_reports_total[$__range]))', 0, 24, legend="{{kind}}")
    panel(llm, "HTTP-ошибки LLM-провайдеров", 'sum by(model,status)(increase(ra_llm_http_responses_total{status!~"2.."}[$__range]))', 12, 24, legend="{{model}} · {{status}}")
    panel(llm, "Источник обзора: полный текст или аннотация", 'sum by(source,cache)(increase(ra_summary_source_results_total[$__range]))', 0, 32, legend="{{source}} · {{cache}}")
    panel(llm, "Бюджет за 24 часа (если задан)", 'max(ra_llm_daily_budget_dollars)', 12, 32, kind="stat", unit="currencyUSD", legend="")

    infra = dashboard("ra-infrastructure", "Odyssey · Инфраструктура",
        "Ресурсы единственного VPS, контейнеры и зависимости. Экспортеры доступны только внутри Docker-сети. "
        "Отсутствие ряда означает отсутствие наблюдения, а не нулевую нагрузку. Метрики процесса дополнительно доступны по каждому Go/Python-сервису.")
    panel(infra, "CPU сервера", '1-avg(rate(node_cpu_seconds_total{mode="idle"}[$__rate_interval]))', 0, 4, unit="percentunit", legend="")
    panel(infra, "Доступная RAM", 'node_memory_MemAvailable_bytes', 12, 4, unit="bytes", legend="")
    panel(infra, "Свободное место /", 'node_filesystem_avail_bytes{mountpoint="/",fstype!~"tmpfs|overlay|squashfs"}', 0, 12, unit="bytes", legend="{{device}}")
    panel(infra, "CPU контейнеров", 'sum by(name)(rate(container_cpu_usage_seconds_total{name!=""}[$__rate_interval]))', 12, 12, legend="{{name}}")
    panel(infra, "RAM контейнеров", 'sum by(name)(container_memory_working_set_bytes{name!=""})', 0, 20, unit="bytes", legend="{{name}}")
    panel(infra, "PostgreSQL и Redis", [('pg_up', 'PostgreSQL'), ('redis_up', 'Redis')], 12, 20)
    panel(infra, "Подключения приложения к БД", 'ra_db_pool_connections', 0, 28)
    panel(infra, "Занятые подключения приложения", 'ra_db_pool_acquired_connections', 12, 28)
    panel(infra, "Отменённые ожидания соединения", 'sum by(service)(increase(ra_db_pool_canceled_acquires_total[$__range]))', 0, 36)
    panel(infra, "Память Redis", 'redis_memory_used_bytes', 12, 36, unit="bytes", legend="")
    panel(infra, "Redis: вытеснения и промахи", [('rate(redis_evicted_keys_total[$__rate_interval])', 'Вытеснения'), ('rate(redis_keyspace_misses_total[$__rate_interval])', 'Промахи')], 0, 44)
    panel(infra, "Перезапуски / начало жизни контейнеров", 'container_start_time_seconds{name!=""}*1000', 12, 44, unit="dateTimeAsIso", legend="{{name}}")
    panel(infra, "Все источники метрик", 'up', 0, 52, 24, 8, legend="{{job}} · {{instance}}")
    panel(infra, "PostgreSQL: подключения по БД", 'pg_stat_database_numbackends{datname!=""}', 0, 60, legend="{{datname}}")
    panel(infra, "PostgreSQL: транзакции и откаты", [('rate(pg_stat_database_xact_commit{datname!=""}[$__rate_interval])', '{{datname}} · commit'), ('rate(pg_stat_database_xact_rollback{datname!=""}[$__rate_interval])', '{{datname}} · rollback')], 12, 60)
    panel(infra, "PgBouncer: активные и ожидающие клиенты", [('sum(pgbouncer_pools_client_active_connections)', 'Активные'), ('sum(pgbouncer_pools_client_waiting_connections)', 'Ожидающие')], 0, 68)
    panel(infra, "PgBouncer: максимальное ожидание", 'max(pgbouncer_pools_client_maxwait_seconds)', 12, 68, unit="s", legend="")
    panel(infra, "MinIO: размер объектов", 'minio_cluster_usage_total_bytes', 0, 76, unit="bytes", legend="")
    panel(infra, "MinIO: доступная ёмкость", 'minio_cluster_capacity_usable_free_bytes', 12, 76, unit="bytes", legend="")
    return [overview, product, reliable, llm, infra]


if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    for d in build():
        (ROOT / (d["uid"] + ".json")).write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n")
    print("Собраны пять дашбордов Grafana")
