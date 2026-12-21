# TrueDev Workflow contributor guidance

## Scope

This repository is a Codex plugin containing two reusable skills and deterministic lifecycle hooks.
Keep it cross-platform and stack-neutral.

## Required verification

Run before committing changes:

```text
python -m unittest discover -s tests -v
python -m py_compile scripts/truedev_workflow.py tests/test_truedev_workflow.py tests/test_plugin_layout.py
python <plugin-creator>/scripts/validate_plugin.py .
python <skill-creator>/scripts/quick_validate.py skills/lifecycle
python <skill-creator>/scripts/quick_validate.py skills/project-init
git diff --check
```

Before tagging a version or building a ZIP for upload, also run the release step on the commit being
released, in a clone with full history:

```text
python scripts/validate_release.py --require-current-evidence
```

It fails when the published eval evidence was made on other code. Rerunning the evals is paid, so ask
the owner first; never edit `evals/results/` by hand. An ordinary code change does not need this step.

Live Codex hook behavior requires a fresh-session installation smoke test; do not report it as passed
from unit tests alone.

## Invariants

- Do not edit workflow state directly; use `scripts/truedev_workflow.py`.
- If an active state file exists but is invalid, matched mutation tools fail closed.
- Never inject free-form state or task text as developer context.
- Keep approval transitions ordered and recorded. A completed user gate requires `approved_at` and one
  matching `approve` receipt, with two exceptions that carry their own receipt and no `approved_at`:
  a project-init phase adopted from existing artifacts (`outcome: pre_existing`, one `adopt` receipt)
  and a skipped COMPONENTS step (`outcome: not_applicable`, one `skip` receipt).
- Keep Git actions explicit. Do not add automatic pull, stage-all, push, merge, reset, branch deletion,
  or worktree removal.
- Do not hardcode a language, package manager, frontend framework, test framework, or default branch.
- Hooks are guardrails rather than a security boundary; documentation must preserve that distinction.
- Preserve the original MIT license and upstream attribution in the audit/changelog.

<!-- test-honesty:start -->
### Тесты: правим проект, а не тест
- Тест описывает поведение, которое нужно пользователю, а не повторяет текущий код. Порядок такой: сначала своими словами сформулировать требование (что должно происходить в реальном сценарии), затем написать тест под это требование, затем код.
- Тест на баг сначала воспроизводит баг. На коде без исправления он должен падать, и именно по этой причине. Проверять это по-настоящему: откатить исправление или запустить тест до правки. В отчёте — строка «без исправления падает: …».
- Тест упал — по умолчанию неправ код, чинить надо проект. Менять тест можно, только если доказано, что ошибся сам тест (неверное требование или фикстура). Об этом прямо сказать в отчёте.
- Запрещено «озеленять»: ослаблять или удалять assert, подбирать входные данные, на которых код случайно работает, мокать ту самую логику, которую проверяем, оборачивать падение в skip/xfail/try-except, заводить в коде ветки «для тестов», переписывать ожидание под фактический вывод, удалять неудобный тест.
- Тест-пустышку выбросить и переписать: если он прошёл бы, даже когда проверяемые функции ничего не возвращают или ничего не делают, он ничего не проверяет.
- В коде то же самое: заглушка, которая только прячет падение (`try-except` без обработки, проверка на пустое значение без понимания, откуда оно взялось), — не исправление. Воспроизвести, найти причину, чинить её.
- Фикстуры — как в проде: тот же формат и те же грязные случаи (обрыв посреди записи, пустой файл, чужая кодировка, повторный запуск, сбой на полпути), а не удобный идеальный пример.
- Если проект нельзя честно починить в рамках задачи, тест остаётся красным или помечается как известный баг с причиной, и человек об этом узнаёт. Зелёным его не делать.
- В отчёте по каждому новому тесту — что он проверяет и падает ли без исправления.
<!-- test-honesty:end -->
