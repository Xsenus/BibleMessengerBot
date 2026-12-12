#!/usr/bin/env python3
"""Офлайн-аудит релиза: запись воспроизводимых проверок и явный список невыполненных интеграционных проверок."""
from __future__ import annotations
import argparse
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from datetime import datetime, UTC
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
import yaml

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / 'runtime-evidence' / 'offline'
EXCLUDED = {'.git','__pycache__','.pytest_cache','.ruff_cache','.venv','venv','backups','cache','runtime-evidence','work','.serena','node_modules'}
TOKEN = re.compile(r'\b\d{6,14}:[A-Za-z0-9_-]{30,}\b')


def project_files() -> list[Path]:
    """Список файлов проекта для проверки (без рабочих каталогов, кэшей и байт-кода)."""
    files = []
    for directory, dirs, names in os.walk(ROOT):
        parent = Path(directory)
        dirs[:] = [d for d in dirs if d not in EXCLUDED]
        for name in dirs.copy():
            path = parent / name
            if path.is_symlink() or path.is_junction():
                dirs.remove(name)
                files.append(path)
        files.extend(parent / n for n in names if n not in EXCLUDED)
    return sorted(files)


def private_path(path: Path) -> bool:
    """Обнаружить ссылку или локальный файл окружения до чтения его содержимого."""
    return path.is_symlink() or path.is_junction() or path.name == '.env' or (
        path.name.startswith('.env.') and path.name != '.env.example'
    )


def bash_path() -> str:
    """Выбрать Git Bash в Windows до поиска в PATH, чтобы subprocess не запускал WSL из System32."""
    if os.name == 'nt':
        git_bash = Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Git/bin/bash.exe'
        if git_bash.is_file():
            return str(git_bash)
    return shutil.which('bash') or 'bash'


def command(name: str, args: list[str]) -> dict[str,Any]:
    """Выполнить команду проверки один раз, сохранить полный журнал и записать реальный код возврата."""
    try:
        result = subprocess.run(args,cwd=ROOT,text=True,encoding='utf-8',errors='replace',stdout=subprocess.PIPE,
                                env={**os.environ, 'PYTHONUTF8': '1'},
                                stderr=subprocess.STDOUT,timeout=3600 if name == 'TESTS' else 180,check=False)
        code,output = result.returncode,result.stdout
    except (OSError,subprocess.TimeoutExpired) as exc:
        code,output = 127,repr(exc)
    path = EVIDENCE / f'{name}.txt'
    path.write_text(output,encoding='utf-8')
    return {'name':name,'status':'passed' if code==0 else 'failed',
            'command':args,'returncode':code,'log':str(path.relative_to(ROOT))}


def main() -> int:
    """Запустить офлайн-проверки (компиляция, тесты, синтаксис скриптов, разбор JSON/YAML, поиск токенов) и сохранить отчёт; код возврата 0, если ошибок нет."""
    EVIDENCE.mkdir(parents=True,exist_ok=True)
    junit = EVIDENCE / 'TESTS.xml'
    junit.unlink(missing_ok=True)
    checks = [command('COMPILE',[sys.executable,'-m','compileall','-q','app','tests','scripts']),
              command('TESTS',[sys.executable,'-m','pytest','-o','addopts=','-q','-rs',
                     '--junitxml='+str(junit),'-p','no:cacheprovider'])]
    try:
        cases = ElementTree.parse(junit).findall('.//testcase')
    except (OSError, ElementTree.ParseError):
        cases = []
    if not cases:
        checks[-1].update(status='failed', error='Missing, empty or invalid pytest XML')
    skipped = [{'name':case.attrib.get('name'),'reason':case.find('skipped').attrib.get('message',''), 'detail':case.find('skipped').text}
               for case in cases if case.find('skipped') is not None]
    failed = sum(case.find('failure') is not None or case.find('error') is not None for case in cases)
    tests = {'passed':len(cases)-len(skipped)-failed,'failed':failed,
             'skipped_collection_units_or_cases':len(skipped),'skipped':skipped}
    files = project_files()
    shell = bash_path()
    for path in files:
        if path.suffix == '.sh' and not private_path(path):
            relative = path.relative_to(ROOT)
            checks.append(command('SHELL-' + '-'.join(relative.with_suffix('').parts),
                                  [shell, '-n', relative.as_posix()]))
    structured_errors = []
    parsed_files = []
    for path in files:
        if private_path(path) or 'history' in path.parts or path.name.startswith('RELEASE-AUDIT'):
            continue
        try:
            if path.suffix=='.json':json.loads(path.read_text(encoding='utf-8'))
            elif path.suffix in {'.yml','.yaml'}:yaml.safe_load(path.read_text(encoding='utf-8'))
            else:continue
            parsed_files.append(str(path.relative_to(ROOT)))
        except (OSError, ValueError, yaml.YAMLError) as exc:
            structured_errors.append(f'{path.relative_to(ROOT)}: {type(exc).__name__}')
    checks.append({'name':'JSON_YAML_PARSE_ONLY','status':'failed' if structured_errors else 'passed',
                   'files':parsed_files,'errors':structured_errors,
                   'limitation':'This is not docker compose config/build or execution of SQL.'})
    unsafe = []
    for path in files:
        rel = str(path.relative_to(ROOT))
        if private_path(path):
            unsafe.append(rel)
            continue
        if path.suffix in {'.bundle','.zip','.pyc'} or 'history' in path.parts:continue
        if path.stat().st_size<5_000_000:
            text=path.read_text(encoding='utf-8',errors='ignore')
            if TOKEN.search(text) or re.search(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----',text):
                unsafe.append(rel)
    checks.append({'name':'BASIC_SECRET_AND_PATH_SCAN','status':'failed' if unsafe else 'passed',
                   'matches':unsafe,'limitation':'A basic pattern scan, not a full security audit.'})
    required=['README.md','VERSION','Dockerfile','docker-compose.yml','.env.example','install.sh',
              'sql/schema.sql','sql/migrations/002_hardening.sql','sql/migrations/003_multisource.sql','fill_database.sh','app/catalog/multisource/cli.py','docs/reference/multisource-import.md','app/bootstrap.py','app/bot/main.py',
              'app/worker/main.py','app/web/main.py','docs/reference/limitations.md','docs/reference/language-matrix.md',
              'tests/test_postgres_integration.py','tests/test_aiogram_contracts.py']
    missing=[p for p in required if not (ROOT/p).is_file()]
    checks.append({'name':'REQUIRED_FILES','status':'failed' if missing else 'passed','missing':missing})
    env={'python':sys.version,'platform':platform.platform(),
         'modules':{m:importlib.util.find_spec(m) is not None for m in ['pytest','aiogram','asyncpg','yaml','httpx']},
         'executables':{m:shutil.which(m) for m in ['docker','postgres','initdb','ruff','git']}}
    env['executables']['bash'] = shutil.which(shell)
    (EVIDENCE/'ENVIRONMENT.json').write_text(json.dumps(env,indent=2)+'\n')
    not_executed=[
        'Docker image build and docker compose config/runtime on target VPS.',
        'Full authentic Bible download/import; no complete edition is physically bundled.',
        'Real Telegram Bot API requests, channel/group/private delivery and scheduled live acceptance.',
        'Real backup/restore, sustained load/soak tests, independent textual/native-language review.',
        'Ruff, dependency vulnerability audit and fully hash-locked reproducible image build.'
    ]
    if not env['modules']['aiogram']:
        not_executed.insert(0,'Actual aiogram model/authorization integration suite: missing library.')
    if not env['modules']['asyncpg'] or os.getenv('RUN_DB_TESTS')!='1':
        not_executed.insert(0,'Actual PostgreSQL/asyncpg integration: missing asyncpg or RUN_DB_TESTS is not enabled.')
    ok = not failed and all(c['status'] == 'passed' for c in checks)
    profiles=json.loads((ROOT/'data/language_profiles.json').read_text(encoding='utf-8'))
    report={'project':'BibleMessengerBot','version':(ROOT/'VERSION').read_text().strip(),
            'generated_at_machine_clock':datetime.now(UTC).isoformat(),
            'status':'OFFLINE_PASS_LIVE_UNVERIFIED' if ok else 'OFFLINE_FAILED',
            'tests':tests,'checks':checks,'environment':env,
            'ui_catalogs':len(list((ROOT/'locales').glob('*.json'))),
            'extended_profile_language_codes':len(profiles['extended']),
            'default_profile':'all-open','default_language_limit':None,'source_adapters':['biblenlp','getbible','helloao'],
            'network_source_tests':'synthetic httpx streams; not real downloads',
            'shell_tests':'fake Docker executable; not actual containers',
            'bundled_authentic_complete_editions':0,'prebuilt_database_dump_included':False,
            'not_executed':not_executed,
            'runtime_gate':'install.sh executes installed-library and disposable PostgreSQL tests, then real import+database audit before starting services; not run here.'}
    (EVIDENCE/'RELEASE-AUDIT.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    lines=['# Проверка BibleMessengerBot '+report['version'],'',
           '**Статус: '+report['status']+'**. Это отчёт офлайн-проверок, а не приёмка production.',
           '',f"Выполнено тестов успешно: **{tests['passed']}**. Ошибок: **{tests['failed']}**. Пропущено единиц сбора/тестов: **{len(skipped)}**.",
           'Пропуски перечислены ниже и в XML/JSON; они не посчитаны как прошедшие. ' + '; '.join(x['name'] or '' for x in skipped),
           '', '## Выполненные проверки','']
    lines += [f"- {c['status'].upper()} — {c['name']}" for c in checks]
    lines += ['', 'Полные команды, причины пропусков и результаты: RELEASE-AUDIT.json, TESTS.txt и TESTS.xml. Разбор YAML не является запуском Docker Compose. Компиляция Python не проверяет отсутствующие зависимости или SQL на сервере.',
              '', '## Не выполнено','']+[f'- {x}' for x in not_executed]
    lines += ['', '## Фактическое наполнение', '',
              f"Каталогов UI: {report['ui_catalogs']}. Источников: 3. Профиль all-open не ограничен списком из 56 языков, но фильтрует лицензии и формат. Полностью скачанных изданий в ZIP: **0**. Готового дампа нет.",
              '', 'Установщик должен выполнить реальные интеграционные тесты, импорт и аудит на VPS. До их успешного завершения публикации не запускаются. Это дополнительная проверка на сервере, а не уже выполненная здесь работа. Гарантии отсутствия всех ошибок нет.']
    (EVIDENCE/'RELEASE-AUDIT.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    print(json.dumps({'status':report['status'],'tests':{key:value for key,value in tests.items() if key!='skipped'},'report':str((EVIDENCE/'RELEASE-AUDIT.json').relative_to(ROOT))},ensure_ascii=False,indent=2))
    return 0 if ok else 1

if __name__=='__main__':
    argparse.ArgumentParser(description=__doc__).parse_args()
    raise SystemExit(main())
