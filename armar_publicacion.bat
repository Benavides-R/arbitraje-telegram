@echo off
cd /d "%~dp0"
title Armador de ofertas - publicar a mano
".venv\Scripts\python.exe" -X utf8 armar_publicacion.py %*
if errorlevel 1 pause
