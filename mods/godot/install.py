#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Instala el plugin de este mod en un proyecto Godot."""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

MOD_DIR = Path(__file__).resolve().parent


def install_plugin(project_dir: Path) -> Path:
    project_dir = project_dir.resolve()
    if not (project_dir / "project.godot").is_file():
        raise FileNotFoundError(f"No se encontro project.godot en {project_dir}")
    target = project_dir / "addons" / "zeroscript_bridge"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(MOD_DIR / "plugin", target)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description="Instala el plugin del mod Godot de One Module Script.")
    parser.add_argument("project_dir", help="Raiz del proyecto Godot (contiene project.godot)")
    args = parser.parse_args()
    target = install_plugin(Path(args.project_dir))
    print(f"Plugin instalado en: {target}")
    print("Activalo en Proyecto > Configuracion del Proyecto > Plugins > ZeroScript Bridge.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
