@echo off
rem 1) Ollama (Vulkan, CUDA disabled, 4k context)  2) harness + control room
cd /d "%~dp0"
start "Ollama" cmd /c start_ollama.cmd
timeout /t 4 >nul
call start_harness.cmd %*
