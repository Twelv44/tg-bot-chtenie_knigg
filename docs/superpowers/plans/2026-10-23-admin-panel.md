# Admin Panel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Русская панель наблюдения и управления книжным ботом.
**Architecture:** Django templates + authenticated JSON polling; общий сервис аудита, структурированные Activity и heartbeat компонентов. Существующие Mini App и бот инструментируются на границах операций.
**Tech Stack:** Django 5.2, SQLite, vanilla JavaScript.
**Spec:** docs/superpowers/specs/2026-10-23-admin-panel-design.md

## Global Constraints
- Сохранять старые данные и доступ Mini App; отдельные frontend-сервисы не добавлять.
- Запросы изменения — POST с CSRF; API защищено теми же правами.
- Автообновление каждые 5 секунд; позиции объединять за 5 минут, сессии входа — 30 минут, поиск — 30 секунд.
- Не сохранять токены, initData, подписанные ссылки и содержимое файлов в журнал.

## Review Focus
- Staff без модельных прав не получает личные данные или управление: тест прав страницы/API.
- Неверный прогресс и чужой объект не изменяют данные: тест формы и адресата.
- Аудит не сохраняет секреты исключений: тест редактирования и маскирования.
- Падение базы не рекурсирует в обработчике ошибок: тест best-effort диагностики.
- Устаревший heartbeat не отображается как работающее соединение: тест времени.

### Task 1: Журнал и состояния компонентов
Files: diary/models.py, diary/audit.py, diary/migrations/0008_*, diary/test_admin_panel.py.
Interface: log_event(action, *, reader=None, source='system', result='ok', detail='', actor=None, object_type='', object_id='', metadata=None, correlation_id='', dedupe_seconds=0); heartbeat(component, status, detail='').
- [x] Написать тесты сохранения события, объединения, маскирования, старого события и просроченного heartbeat; увидеть ожидаемый FAIL.
- [x] Добавить поля, модель ComponentState, миграцию, сервис аудита и best-effort системную диагностику.
- [x] Проверить тесты этого блока.

### Task 2: Действия бота и Mini App
Files: diary/miniapp_auth.py, diary/miniapp_downloads.py, diary/bot_commands.py, diary/management/commands/runbot.py, diary/management/commands/runminiapp.py.
Interface: использовать log_event/heartbeat; атомарный аудит Mini App и операций бота, отдельная запись ошибок после rollback.
- [x] Написать и запустить падающие тесты действий, сессий, ошибок, запрета заблокированному и отсутствия подписанной ссылки в аудите.
- [x] Инструментировать API, загрузки, бот и процессы; ошибки писать безопасно, независимо от транзакции изменения.
- [x] Проверить новые и существующие тесты бота/Mini App.

### Task 3: Панель и управление
Files: diary/views.py, diary/panel_forms.py, diary/panel_urls.py, diary/admin.py, config/urls.py, templates/diary/panel/*, static/diary/panel.*.
Interface: /, /events/, /users/, /users/<pk>/, /system/, /panel/api/overview/; POST moderation and object edit/delete.
- [x] Написать и запустить падающие тесты прав, фильтров, пагинации, блокировки с причиной, неверного прогресса, исправления и удаления с аудитом.
- [x] Реализовать защищённые представления/формы, адаптивные шаблоны, polling с паузой/сообщением о разрыве и подтверждением удаления.
- [x] Запретить изменение аудита и обеспечить аудит поддерживаемых операций Django Admin.
- [x] Проверить весь Django test suite и browser smoke.

### Task 4: Документация и итоговая проверка
Files: README.md, docs/admin-panel.md, tests/admin_panel_browser.py.
- [x] Описать права, адреса панели, Linux systemd user service и ограничение временного туннеля.
- [x] Проверить миграции на копии существующей базы, system check, полные тесты и основные экраны браузером.
- [x] Независимый итоговый review; исправить существенные замечания с regression tests.

Git недоступен в предоставленной среде; commits/worktree не выполняются. План исполняется в текущей папке по прямому поручению пользователя «делай», без дополнительного согласования.
