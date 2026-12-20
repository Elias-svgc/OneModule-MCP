#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Instala el plugin de este mod en un proyecto Unity."""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

MOD_DIR = Path(__file__).resolve().parent


def install_plugin(project_dir: Path) -> Path:
    project_dir = project_dir.resolve()
    if not (project_dir / "Assets").is_dir():
        raise FileNotFoundError(f"No se encontro la carpeta Assets/ en {project_dir}")
    target = project_dir / "Assets" / "Editor" / "ZeroScriptBridge.cs"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(MOD_DIR / "plugin" / "Editor" / "ZeroScriptBridge.cs", target)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description="Instala el plugin del mod Unity de One Module Script.")
    parser.add_argument("project_dir", help="Raiz del proyecto Unity (contiene Assets/)")
    args = parser.parse_args()
    target = install_plugin(Path(args.project_dir))
    print(f"Bridge instalado en: {target}")
    print("Unity lo compilara y abrira el bridge en 127.0.0.1:17623.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
