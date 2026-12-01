"""Ponto de entrada do executável gerado pelo PyInstaller (inventory-agent.exe)."""
import sys

from agent.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
