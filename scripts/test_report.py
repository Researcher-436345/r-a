"""Автономная HTML-страница с результатами проверок и логами."""

import html
import json


DATA_START = '<script id="report-data" type="application/json">'


def load_saved_report(directory):
    legacy = directory / "summary.json"
    if legacy.exists():
        return json.loads(legacy.read_text(encoding="utf-8"))
    page = (directory / "index.html").read_text(encoding="utf-8")
    return json.loads(page.split(DATA_START, 1)[1].split("</script>", 1)[0])


def write_html_report(data, directory):
    # Встроенные данные позволяют повторно открыть отчёт без сервера и внешних файлов.
    data = dict(data)
    data["run"] = directory.name
    data["logs"] = []
    for path in sorted(directory.glob("*.log")):
        # Полный лог остаётся рядом, страница содержит ограниченный хвост для диагностики.
        with path.open("rb") as stream:
            size = path.stat().st_size
            stream.seek(max(0, size - 200_000))
            text = stream.read().decode("utf-8", errors="replace")
        data["logs"].append(dict(name=path.name, text=text, truncated=size > 200_000))
    payload = json.dumps(data, ensure_ascii=False).replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    page = TEMPLATE.replace("__REPORT_TITLE__", html.escape(directory.name)).replace("__REPORT_DATA__", payload)
    pending = directory / "index.html.tmp"
    pending.write_text(page, encoding="utf-8")
    pending.replace(directory / "index.html")


TEMPLATE = r'''<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Результаты тестов | __REPORT_TITLE__</title>
<style>
:root{color-scheme:light;--bg:#f5f7fa;--surface:#fff;--ink:#182638;--muted:#526176;--border:#dbe2eb;--error:#a92134;--error-bg:#fff1f3;--pass:#176443;--pass-bg:#edf8f1;--accent:#254f9d}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}main{max-width:1180px;margin:auto;padding:48px 28px 64px}header{display:flex;justify-content:space-between;gap:24px;align-items:center}h1{font-size:30px;letter-spacing:-.8px;margin:0 0 8px}h2{font-size:20px;margin:32px 0 16px}p{margin:0}.muted,small{color:var(--muted)}.metadata{overflow-wrap:anywhere;font-size:13px}.badge{display:inline-block;padding:5px 12px;border-radius:6px;font:600 13px/1.5 ui-monospace,monospace;background:#edf0f5;color:var(--muted)}.badge.error{color:var(--error);background:var(--error-bg)}.badge.pass{color:var(--pass);background:var(--pass-bg)}.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin:28px 0}.card{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:20px}.card span{font:14px ui-monospace,monospace;color:var(--muted)}.card strong{display:block;font-size:32px;line-height:1.3;margin-top:8px;font-variant-numeric:tabular-nums}.card.error strong{color:var(--error)}.card.pass strong{color:var(--pass)}.table-wrap{overflow:auto;background:var(--surface);border:1px solid var(--border);border-radius:10px}table{border-collapse:collapse;width:100%;text-align:left}th,td{padding:13px 18px;border-bottom:1px solid var(--border);white-space:nowrap}th{font-size:13px;color:var(--muted);font-weight:500}td:not(:first-child),th:not(:first-child){text-align:right;font-variant-numeric:tabular-nums}tbody tr:last-child td{border-bottom:0}.controls{display:flex;gap:16px;align-items:end;margin:16px 0}.controls label{display:grid;gap:6px;font-size:13px;color:var(--muted)}.search{flex:1}input,select{min-height:44px;border:1px solid var(--border);border-radius:6px;padding:8px 12px;background:var(--surface);color:var(--ink);font:16px system-ui;width:100%}input:focus-visible,select:focus-visible,summary:focus-visible,a:focus-visible{outline:3px solid var(--accent);outline-offset:3px}details{background:var(--surface);border:1px solid var(--border);border-radius:8px;margin-top:10px;overflow:hidden}summary{list-style:none;cursor:pointer;display:flex;align-items:center;gap:12px;padding:16px;min-height:52px}summary::-webkit-details-marker{display:none}summary::after{content:'Открыть';margin-left:auto;color:var(--accent);font-size:13px}details[open]>summary::after{content:'Скрыть'}summary .name{overflow-wrap:anywhere;min-width:0;font-size:14px}.detail{padding:0 18px 18px}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f6f8fb;padding:16px;border-radius:6px;font:13px/1.65 ui-monospace,monospace;margin:12px 0 0;max-height:600px;overflow:auto}a{color:var(--accent);text-underline-offset:3px}.issue{padding:16px;border:1px solid #efc2cb;background:var(--error-bg);border-radius:8px;margin:8px 0;overflow-wrap:anywhere}.empty{padding:28px;text-align:center;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:var(--muted)}[hidden]{display:none!important}footer{margin-top:36px;color:var(--muted);font-size:13px}.log-note{margin-top:12px}
@media(max-width:650px){main{padding:24px 16px}header{align-items:flex-start}h1{font-size:24px}.cards{grid-template-columns:repeat(2,1fr);gap:10px}.card{padding:16px}.controls{flex-wrap:wrap}.search{flex-basis:100%}.controls label{flex:1}summary{flex-wrap:wrap}summary .name{flex-basis:100%;order:2}th,td{padding:10px 12px}}
</style>
</head>
<body>
<main>
<header><div><h1>Результаты тестов</h1><p class="metadata muted" id="run"></p></div><span id="status" class="badge"></span></header>
<div class="cards" id="cards"></div>
<div class="table-wrap"><table><caption hidden>Результаты по группам</caption><thead><tr><th scope="col">suite</th><th scope="col">all</th><th scope="col">pass</th><th scope="col">error</th><th scope="col">skipped</th><th scope="col">status</th></tr></thead><tbody id="suites"></tbody></table></div>
<section id="issues" hidden><h2>Ошибки запуска</h2><div id="issue-list"></div></section>
<section><h2>Проверки</h2><div class="controls">
<label class="search">Поиск<input id="search" type="search" placeholder="Название теста или текст ошибки"></label>
<label>Группа<select id="suite"><option value="all">Все группы</option></select></label>
<label>Статус<select id="filter"><option value="all">Все статусы</option><option value="error">error</option><option value="pass">pass</option><option value="skipped">skipped</option></select></label>
</div><p id="visible-count" class="muted" aria-live="polite"></p><div id="cases"></div><p id="empty" class="empty" hidden>Проверки не найдены</p></section>
<section><h2>Логи</h2><p class="muted">Содержимое доступно здесь, полный файл можно открыть отдельно</p><div id="logs"></div></section>
<footer id="metadata"></footer>
</main>
<script id="report-data" type="application/json">__REPORT_DATA__</script>
<script>
'use strict';
const data=JSON.parse(document.getElementById('report-data').textContent);
const byId=id=>document.getElementById(id);
function el(tag,text,cls){const node=document.createElement(tag);if(text!==undefined)node.textContent=text;if(cls)node.className=cls;return node}
function badge(status){return el('span',status,'badge '+status)}
byId('run').textContent=data.run;
const state=data.status?'error':'pass';byId('status').textContent=state;byId('status').classList.add(state);
for(const key of ['all','pass','error','skipped']){const card=el('div',undefined,'card '+key);card.append(el('span',key),el('strong',String(data.counts[key])));byId('cards').append(card)}
for(const suite of data.suites){const tr=el('tr');tr.append(el('td',suite.suite));for(const key of ['all','pass','error','skipped'])tr.append(el('td',String(suite.counts[key])));const td=el('td');td.append(badge(suite.exit_code||suite.counts.error?'error':'pass'));tr.append(td);byId('suites').append(tr);const option=el('option',suite.suite);option.value=suite.suite;byId('suite').append(option)}
for(const issue of data.issues){byId('issues').hidden=false;byId('issue-list').append(el('p',issue,'issue'))}
const cases=data.suites.flatMap(suite=>(suite.cases||[]).map(test=>({...test,suite:suite.suite})));
if(cases.some(test=>test.status==='error'))byId('filter').value='error';
function render(){
const query=byId('search').value.toLocaleLowerCase();const group=byId('suite').value;const status=byId('filter').value;
const selected=cases.filter(test=>(group==='all'||test.suite===group)&&(status==='all'||test.status===status)&&(test.name+' '+test.detail).toLocaleLowerCase().includes(query));
byId('cases').replaceChildren();byId('visible-count').textContent='Показано: '+selected.length+' из '+cases.length;byId('empty').hidden=selected.length>0;
for(const test of selected){const detail=el('details');detail.open=test.status==='error';const summary=el('summary');summary.append(badge(test.status),el('small',test.suite),el('span',test.name,'name'));detail.append(summary);const body=el('div',undefined,'detail');if(test.duration)body.append(el('small','duration: '+test.duration+'s'));body.append(el('pre',test.detail||'Дополнительный вывод отсутствует'));detail.append(body);byId('cases').append(detail)}
}
for(const id of ['suite','filter'])byId(id).addEventListener('change',render);byId('search').addEventListener('input',render);render();
for(const log of data.logs){const detail=el('details');const summary=el('summary',log.name);const body=el('div',undefined,'detail');const link=el('a','Открыть полный лог');link.href=encodeURIComponent(log.name);body.append(link);if(log.truncated)body.append(el('p','Показан конец файла','muted log-note'));body.append(el('pre',log.text));detail.append(summary,body);byId('logs').append(detail)}
const metadata=[];if(data.duration_seconds!==undefined)metadata.push('duration: '+data.duration_seconds.toFixed(1)+'s');if(data.commit)metadata.push('commit: '+data.commit);byId('metadata').textContent=metadata.join(' | ');
</script>
</body>
</html>
'''
