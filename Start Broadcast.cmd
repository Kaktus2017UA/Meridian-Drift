@echo off
rem Publish the view-only Meridian Drift page (game screen + dialogue + viewer counter) through a free Cloudflare tunnel.
rem Option: -LocalOnly  (only start the viewer page on this PC, no public link)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Tools\SurvivalSim\StartBroadcast.ps1" %*
pause
