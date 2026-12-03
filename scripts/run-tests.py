#!/usr/bin/env python3
"""Запуск проверок с сохранением отчётов и общей сводкой."""

import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

from test_report import load_saved_report, write_html_report


ROOT = Path(__file__).resolve().parents[1]
COMPOSE = [
    "docker", "compose", "--progress", "plain", "-p", "r-a-test",
    "-f", "docker-compose.yml", "-f", "docker-compose.test.yml",
]
GROUPS = {
    "test": ["backend", "parser", "websearch", "frontend"],
    "python": ["parser", "websearch"],
}


def format_summary(data, directory):
    rows = [["suite", "all", "pass", "error", "skipped", "status"]]
    for result in data["suites"]:
        counts = result["counts"]
        rows.append([
            result["suite"], *(str(counts[key]) for key in ("all", "pass", "error", "skipped")),
            "error" if result["exit_code"] or counts["error"] else "pass",
        ])
    rows.append([
        "total", *(str(data["counts"][key]) for key in ("all", "pass", "error", "skipped")),
        "error" if data["status"] else "pass",
    ])
    widths = [max(len(row[column]) for row in rows) for column in range(6)]
    lines = []
    for index, row in enumerate(rows):
        if index == len(rows) - 1:
            lines.append("")
        lines.append("  ".join(
            value.rjust(widths[column]) if column in (1, 2, 3, 4) else value.ljust(widths[column])
            for column, value in enumerate(row)
        ).rstrip())
    for result in data["suites"]:
        if result["failed"] or result["exit_code"]:
            lines += ["", f"{result['suite']} errors"]
            lines.extend("  " + name for name in result["failed"])
            lines.append(f"  log: {result['suite']}.log")
    if data["issues"]:
        lines += ["", "run errors", *("  " + issue for issue in data["issues"])]
    lines.append("")
    if "duration_seconds" in data:
        lines.append(f"duration: {data['duration_seconds']:.1f}s")
    lines.append(f"report: {directory / 'index.html'}")
    return "\n".join(lines) + "\n"


def run(command, cwd, log):
    with log.open("a", encoding="utf-8") as output:
        output.write("command: " + shlex.join(command) + "\n")
        output.flush()
        try:
            return subprocess.run(command, cwd=cwd, stdout=output, stderr=subprocess.STDOUT).returncode
        except OSError as exc:
            output.write(str(exc) + "\n")
            return 127


def read_report(path):
    counts = {"all": 0, "pass": 0, "error": 0, "skipped": 0}
    failed = []
    cases = []
    root = ET.parse(path).getroot()
    for case in root.iter("testcase"):
        name = " / ".join(filter(None, [case.get("classname"), case.get("name")]))
        detail = case.find("failure")
        if detail is None:
            detail = case.find("error")
        skipped = case.find("skipped")
        state = "error" if detail is not None else "skipped" if skipped is not None else "pass"
        texts = []
        for element in (detail, skipped, case.find("system-out"), case.find("system-err")):
            if element is not None:
                texts.append("\n".join(filter(None, [element.get("message"), element.text])))
        cases.append(dict(name=name, status=state, duration=case.get("time", ""), detail="\n\n".join(texts)))
        counts["all"] += 1
        if case.find("failure") is not None or case.find("error") is not None:
            counts["error"] += 1
            failed.append(" / ".join(filter(None, [case.get("classname"), case.get("name")])))
        elif case.find("skipped") is not None:
            counts["skipped"] += 1
        else:
            counts["pass"] += 1
    return counts, failed, cases


def suite(name, directory, raw_directory):
    print(f"running: {name}", flush=True)
    report = raw_directory / f"{name}.xml"
    log = directory / f"{name}.log"
    if name in ("backend", "integration"):
        executable = os.environ.get("GOTESTSUM", "gotestsum")
        if not shutil.which(executable):
            raise RuntimeError("gotestsum не найден, выполните make test-tools")
        flags = shlex.split(os.environ.get(
            "GO_TEST_FLAGS" if name == "integration" else "UNIT_GO_TEST_FLAGS",
            "-count=1 -timeout 40m -v" if name == "integration" else "-count=1 -timeout 3m",
        ))
        command = [
            executable, "--no-color", "--format", "testname",
            "--junitfile", str(report),
            "--", *flags, "-run", os.environ.get("RUN", "."),
        ]
        if name == "integration":
            command += ["-tags", "integration"]
        command += ["./..."] if name == "backend" else ["./integration/..."]
        cwd = ROOT / ("backend" if name == "backend" else "tests")
    elif name in ("parser", "websearch"):
        command = [
            sys.executable, "-m", "pytest", *shlex.split(os.environ.get("PYTEST_FLAGS", "-q")),
            f"--junitxml={report}", "tests",
        ]
        cwd = ROOT / "services" / name
    else:
        command = [
            "node", "--test", "--test-reporter=junit",
            f"--test-reporter-destination={report}", "scripts/test-conversation-store.mjs",
        ]
        cwd = ROOT / "frontend"
    status = run(command, cwd, log)
    try:
        counts, failed, cases = read_report(report)
    except (OSError, ET.ParseError) as exc:
        raise RuntimeError(f"отчёт недоступен, exit_code: {status}, log: {log}") from exc
    # Пустой выбор тестов и сбои сборки не должны выглядеть успешным прогоном.
    if counts["all"] == 0 and status == 0:
        status = 1
        failed.append("тесты не выбраны")
    return status, counts, failed, cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=[*GROUPS, "backend", "parser", "websearch", "frontend", "integration", "report"])
    parser.add_argument("--report-dir", type=Path, help="каталог сохранённого отчёта")
    parser.add_argument("--stand", action="store_true", help="создать и удалить интеграционный стенд")
    args = parser.parse_args()
    if args.target == "report":
        if args.report_dir is None:
            parser.error("укажите --report-dir")
        directory = args.report_dir.resolve()
        data = load_saved_report(directory)
        for result in data["suites"]:
            xml = directory / f"{result['suite']}.xml"
            if xml.exists():
                _, _, result["cases"] = read_report(xml)
        write_html_report(data, directory)
        # Старые технические отчёты удаляются только после успешной записи HTML.
        for filename in ("summary.json", "summary.txt", "backend.jsonl", "integration.jsonl"):
            (directory / filename).unlink(missing_ok=True)
        for result in data["suites"]:
            (directory / f"{result['suite']}.xml").unlink(missing_ok=True)
        print(format_summary(data, directory), end="")
        return 0
    if args.stand and args.target != "integration":
        parser.error("--stand доступен только для integration")

    base = Path(os.environ.get("TEST_RESULTS_DIR", ROOT / "test-results")).resolve()
    base = base / ("integration" if args.target == "integration" else "unit")
    base.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M%S_UTC")
    directory = Path(tempfile.mkdtemp(prefix=stamp + "_", dir=base))
    raw_reports = tempfile.TemporaryDirectory(prefix="r-a-test-reports-")
    started = time.monotonic()
    total = {"all": 0, "pass": 0, "error": 0, "skipped": 0}
    results = []
    problems = []
    status = 0
    stage = "preflight"
    stand_attempted = False
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)

    try:
        # Проверка инструмента до создания стенда экономит время и сохраняет окружение.
        if args.target in ("test", "backend", "integration"):
            if not shutil.which(os.environ.get("GOTESTSUM", "gotestsum")):
                raise RuntimeError("gotestsum не найден, выполните make test-tools")
        if args.stand:
            stage = "stand-up"
            print("running: stand-up", flush=True)
            stand_attempted = True
            if run(COMPOSE + ["up", "-d", "--build", "--remove-orphans"], ROOT, directory / "docker.log"):
                raise RuntimeError("не удалось запустить тестовый стенд, см. docker.log")
        for name in GROUPS.get(args.target, [args.target]):
            stage = name
            try:
                code, counts, failed, cases = suite(name, directory, Path(raw_reports.name))
                for key in total:
                    total[key] += counts[key]
                results.append(dict(suite=name, exit_code=code, counts=counts, failed=failed, cases=cases))
                status = max(status, int(code != 0 or counts["error"] > 0))
                if code != 0 and not failed:
                    problems.append(f"{name}: ошибка запуска, см. {name}.log")
            except (OSError, ET.ParseError, RuntimeError, ValueError) as exc:
                status = 1
                problems.append(f"{name}: {exc}")
    except KeyboardInterrupt:
        status = 130
        problems.append(f"{stage}: запуск прерван")
    except (OSError, RuntimeError, ValueError) as exc:
        status = 1
        problems.append(f"{stage}: {exc}")
    finally:
        if args.target == "integration" and (not args.stand or stand_attempted) and status:
            print("running: service-logs", flush=True)
            try:
                code = run(COMPOSE + ["logs", "--no-color", "--timestamps", "--tail", "1000"], ROOT, directory / "services.log")
                if code:
                    problems.append("service-logs: не удалось получить логи сервисов")
            except KeyboardInterrupt:
                problems.append("service-logs: сбор логов прерван")
        if stand_attempted:
            print("running: stand-down", flush=True)
            try:
                code = run(COMPOSE + ["down", "-v", "--remove-orphans"], ROOT, directory / "docker.log")
                if code:
                    status = status or 1
                    problems.append("stand-down: не удалось удалить тестовый стенд")
            except KeyboardInterrupt:
                status = 130
                problems.append("stand-down: удаление прервано, выполните make stand-down")

        data = dict(
            status=status, counts=total, suites=results, issues=problems,
            commit=commit.stdout.strip(), duration_seconds=time.monotonic() - started,
        )
        summary = format_summary(data, directory)
        write_html_report(data, directory)
        raw_reports.cleanup()
        print("\n" + summary, end="", flush=True)
    return status


if __name__ == "__main__":
    sys.exit(main())
