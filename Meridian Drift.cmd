@echo off
rem Launch the Meridian Drift survival simulation as a standalone game window.
rem Options: -Fullscreen  -NewStory  -NoControlRoom  -Width 1920 -Height 1080
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Tools\SurvivalSim\MeridianDrift.ps1" %*
