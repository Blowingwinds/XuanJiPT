@echo off
setlocal
cd /d "%~dp0.."
python -m ptt_orchestrator.app %*
