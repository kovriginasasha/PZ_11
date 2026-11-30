# FitLife — тестирование без Docker

Распакуйте архив и откройте терминал в папке проекта (рядом с requirements.txt).

macOS / Linux:

```bash
python3 -m venv venv
source venv/bin/activate
python3 -m pip install -r requirements.txt
python3 -m pytest -v
```

Windows (PowerShell):

```powershell
py -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pytest -v
```

Сервисы, Docker и браузер отдельно запускать не нужно. Тесты обращаются к реальным приложениям FastAPI через TestClient, создают временные базы SQLite. Вызов проверки абонемента в booking-сервисе подменяется заглушкой, как в исходных тестах. Платёжный шлюз проекта — учебная заглушка.

## Вариант на 34 теста

В исходном архиве было 15 комплексных тестов. Этот вариант воссоздан по названиям сценариев со скриншотов отчёта, исходному коду сервисов и существующим тестам. 12 позитивных, 22 негативных. Это не дословная копия отсутствующей версии.

```bash
python3 -m pytest -v -m positive
python3 -m pytest -v -m negative
```
