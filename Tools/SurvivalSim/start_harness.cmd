@echo off
rem Starts the survival-simulation harness (control room: http://127.0.0.1:8765, overlay: /overlay).
rem It launches "ollama serve" itself with the configured environment if Ollama is not running yet.
cd /d "%~dp0"
start "" http://127.0.0.1:8765
.venv\Scripts\python.exe harness\server.py %*
