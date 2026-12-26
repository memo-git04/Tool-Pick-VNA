@echo off
pyinstaller --noconfirm --clean --onefile --windowed --name VNA_Outbound_Master --icon assets\icon.ico --add-data "assets;assets" --collect-all playwright main.py
echo Hoan tat: dist\VNA_Outbound_Master.exe
