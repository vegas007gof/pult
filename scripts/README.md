Скрипты лежат в корне проекта. Для сборки exe нужен PyInstaller и установленные зависимости агента:

```powershell
python -m pip install pyinstaller
.\scripts\build_agent.ps1
```

Результат: `server\downloads\PultAgent-win64.zip`.
