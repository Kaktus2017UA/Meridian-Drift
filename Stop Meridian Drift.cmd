@echo off
rem Stop the Meridian Drift simulation: saves the story, closes the game window, stops the AI harness and Ollama.
rem Option: -KeepOllama  (leave the Ollama server running)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Tools\SurvivalSim\StopMeridianDrift.ps1" %*
pause
