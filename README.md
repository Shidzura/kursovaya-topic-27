# Курсовая работа, тема №27

Система импорта и контроля качества данных на Flask, Pandas и Chart.js.

Демонстрация: https://kurs.ksyrox79.men/

## Запуск на macOS в Visual Studio Code

1. Установите Python 3.11 или новее и расширения Python и Python Debugger в VS Code.
2. Нажмите **Code → Download ZIP**, распакуйте архив и откройте папку `kursovaya-topic-27` в VS Code.
3. Откройте **Terminal → New Terminal** и выполните:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m flask --app app db upgrade
python seed.py
python app.py
```

Откройте http://127.0.0.1:5000/. Для остановки нажмите Ctrl+C в терминале. Для последующих запусков активируйте `.venv` командой `source .venv/bin/activate`, затем запустите `python app.py`.

В VS Code можно также выбрать **Run and Debug → Курсовая №27 — Flask** и нажать F5. Запуск из конфигурации включает Flask debug reloader.

## Учебные данные

`admin / admin12345` — администратор, `analyst / analyst12345` — аналитик. Эти демо пароли предназначены для локальной учебной базы, не используйте их на публичном сервере. Команда `python seed.py` создаёт два демонстрационных импорта и указанные учётные записи.

Файлы `sample_data/operations_clean.csv` и `sample_data/operations_problems.csv` содержат соответственно 12 корректных строк и 22 строки с намеренными ошибками.

## Структура

- `import_quality/` — Flask blueprints, модели, проверки CSV, шаблоны и статические файлы.
- `migrations/` — схема базы Alembic.
- `tests/` — автоматические проверки.
- `sample_data/` — примеры CSV.
- `.vscode/launch.json` — конфигурация запуска Flask в VS Code на macOS.
