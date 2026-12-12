@echo off
title Geta Sync & KataBump Bundle Builder
cd /d "%~dp0"
python "%~dp0sync_geta_bundle.py"
echo.
echo Opening folder with Geta_KataBump_FULL.zip selected...
explorer /select,"%~dp0Geta_KataBump_FULL.zip"
pause
