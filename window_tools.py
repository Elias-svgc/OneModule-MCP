#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# window_tools.py
# ──────────────────────────────────────────────────────────────────────────
#  Ver los programas abiertos de Windows sin tocarlos.
#
#  - list_windows():          ventanas visibles (programa, PID, titulo), de arriba a abajo.
#  - match_windows():         busca un programa por texto en el titulo o en el nombre del proceso.
#  - TargetSet:               conjunto de programas "fijados"; solo esos se pueden mirar.
#  - capture_window_bgra():   captura UNA ventana (PrintWindow; si sale negra, copia de la pantalla).
#  - ocr_png():               lee el texto de una imagen con el OCR que trae Windows 10/11.
#  - ask_permission():        ventana Si/No en el escritorio, "No" por defecto.
#
#  Solo MIRA: no hace clics, no escribe teclas y no cambia el tamano ni el
#  estado de ninguna ventana. Solo biblioteca estandar. Lo que usa la API de
#  Windows importa ctypes dentro de la funcion, asi que el modulo se importa en
#  cualquier sistema y los tests usan datos falsos.
# ──────────────────────────────────────────────────────────────────────────
from __future__ import annotations

import base64
import contextlib
import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Iterator

# Programas cuyas ventanas nunca se listan ni se capturan (gestores de
# contrasenas y billeteras). Se compara con el nombre del proceso sin ".exe".
DEFAULT_BLOCKED_PROCESSES = [
    "keepass", "bitwarden", "1password", "lastpass", "dashlane", "enpass",
    "roboform", "nordpass", "protonpass",
    "monero-wallet", "electrum", "exodus", "ledger", "trezor",
]

PERMISSION_TIMEOUT_S = 60


# ── Texto y coincidencias (sin Windows) ──────────────────────────────────
def _words(text: Any) -> list[str]:
    return [w for w in re.split(r"\s+", str(text or "").casefold().strip()) if w]


def is_blocked(proc: str, blocked: list[str]) -> bool:
    stem = str(proc or "").casefold()
    if stem.endswith(".exe"):
        stem = stem[:-4]
    return any(b.strip() and b.strip().casefold() in stem for b in blocked)


def process_key(win: dict[str, Any]) -> str:
    """Identifica el programa (no la ventana) sin mezclar procesos desconocidos.

    Windows puede negar la ruta/nombre de algun proceso. En ese caso no usamos
    una clave vacia: el PID mantiene juntas sus ventanas, pero evita que una IA
    que fijo un programa termine viendo por accidente otra ventana sin nombre.
    """
    known = str(win.get("exe") or win.get("proc") or "").strip()
    if known:
        return known.casefold()
    return f"pid:{int(win.get('pid') or 0)}"


def match_windows(windows: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """Ventanas cuyo titulo o proceso contiene TODAS las palabras de `query`."""
    words = _words(query)
    if not words:
        return []
    out = []
    for win in windows:
        hay = f"{win.get('title', '')} {win.get('proc', '')}".casefold()
        if all(w in hay for w in words):
            out.append(win)
    return out


def group_by_process(windows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for win in windows:
        groups.setdefault(process_key(win), []).append(win)
    return groups


def target_matches(entry: dict[str, Any], text: str) -> bool:
    words = _words(text)
    if not words:
        return False
    hay = f"{entry.get('label', '')} {entry.get('proc', '')} {entry.get('query', '')}".casefold()
    return all(w in hay for w in words)


def _area(win: dict[str, Any]) -> int:
    left, top, right, bottom = win["rect"]
    return max(0, right - left) * max(0, bottom - top)


def resolve_window(entry: dict[str, Any], windows: list[dict[str, Any]],
                   title_hint: str = "") -> dict[str, Any] | None:
    """Ventana actual de un programa fijado, o None si no esta abierto.

    Un programa puede tener varias ventanas: se prefiere una no minimizada, luego
    la que mejor coincide con lo que se pidio y luego la mas grande. `title_hint`
    limita la eleccion a ventanas cuyo titulo contiene esas palabras.
    """
    mine = [w for w in windows if process_key(w) == entry["key"] and not w.get("blocked")]
    hint = _words(title_hint)
    if hint:
        mine = [w for w in mine if all(x in w["title"].casefold() for x in hint)]
    if not mine:
        return None
    query_words = _words(entry.get("query", ""))

    def score(win: dict[str, Any]) -> tuple[bool, int, int]:
        title = win["title"].casefold()
        return (not win["minimized"], sum(1 for x in query_words if x in title), _area(win))

    return max(mine, key=score)


def covering_windows(target: dict[str, Any], windows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ventanas visibles POR ENCIMA de `target` que tapan parte de ella.

    `windows` viene de arriba hacia abajo (orden Z), asi que todo lo que aparece
    antes que `target` esta delante.
    """
    tl, tt, tr, tb = target["rect"]
    out = []
    for win in windows:
        if win["hwnd"] == target["hwnd"]:
            break
        if win["minimized"]:
            continue
        left, top, right, bottom = win["rect"]
        if min(right, tr) - max(left, tl) > 0 and min(bottom, tb) - max(top, tt) > 0:
            out.append(win)
    return out


def describe(win: dict[str, Any], limit: int = 90) -> str:
    title = " ".join(str(win.get("title", "")).split())
    if len(title) > limit:
        title = title[:limit - 1] + "…"
    return f'{win.get("proc") or "?"} (PID {win.get("pid", 0)}) - "{title}"'


class TargetSet:
    """Programas fijados de UN proceso del agente (cada IA tiene el suyo)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: list[dict[str, Any]] = []

    def items(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._items]

    def add(self, entry: dict[str, Any], limit: int) -> bool:
        """True si es nuevo; False si ese programa ya estaba fijado (se actualiza)."""
        with self._lock:
            for i, item in enumerate(self._items):
                if item["key"] == entry["key"]:
                    self._items[i] = dict(entry)
                    return False
            if len(self._items) >= limit:
                raise ValueError(
                    f"{len(self._items)} programs are already fixed (limit {limit}); "
                    "remove one with pc_target_remove first")
            self._items.append(dict(entry))
            return True

    def remove(self, text: str) -> list[dict[str, Any]]:
        with self._lock:
            gone = [i for i in self._items if target_matches(i, text)]
            self._items = [i for i in self._items if i not in gone]
            return gone

    def clear(self) -> int:
        with self._lock:
            count = len(self._items)
            self._items = []
            return count


# ── Windows: lista de ventanas ───────────────────────────────────────────
@contextlib.contextmanager
def _dpi_aware() -> Iterator[None]:
    """Pixeles reales en pantallas con escala, solo para este hilo."""
    set_dpi = None
    old = None
    try:
        import ctypes

        set_dpi = getattr(ctypes.WinDLL("user32", use_last_error=True),
                          "SetThreadDpiAwarenessContext", None)
        if set_dpi is not None:
            set_dpi.restype = ctypes.c_void_p
            set_dpi.argtypes = [ctypes.c_void_p]
            old = set_dpi(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    except Exception:
        set_dpi = None
    try:
        yield
    finally:
        if set_dpi is not None and old:
            set_dpi(old)


def list_windows(blocked: list[str] | None = None) -> list[dict[str, Any]]:
    """Ventanas de programas visibles, de arriba hacia abajo (orden Z).

    Cada una: hwnd, pid, proc, exe, title, rect=(izq, arriba, der, abajo),
    minimized, blocked. Se omiten las ventanas ocultas, sin titulo, de
    herramientas y las "cloaked" de apps UWP suspendidas.
    """
    if os.name != "nt":
        raise OSError("window listing is only available on Windows")
    import ctypes
    from ctypes import wintypes

    blocked_list = DEFAULT_BLOCKED_PROCESSES if blocked is None else list(blocked)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        dwm = ctypes.WinDLL("dwmapi")
    except OSError:
        dwm = None

    def proto(fn: Any, restype: Any, *argtypes: Any) -> Any:
        fn.restype, fn.argtypes = restype, list(argtypes)
        return fn

    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    H = wintypes.HANDLE
    enum_windows = proto(user32.EnumWindows, wintypes.BOOL, enum_proc, wintypes.LPARAM)
    enum_children = proto(user32.EnumChildWindows, wintypes.BOOL, wintypes.HWND, enum_proc, wintypes.LPARAM)
    is_visible = proto(user32.IsWindowVisible, wintypes.BOOL, wintypes.HWND)
    is_iconic = proto(user32.IsIconic, wintypes.BOOL, wintypes.HWND)
    text_len = proto(user32.GetWindowTextLengthW, ctypes.c_int, wintypes.HWND)
    text_of = proto(user32.GetWindowTextW, ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    pid_of = proto(user32.GetWindowThreadProcessId, wintypes.DWORD, wintypes.HWND,
                   ctypes.POINTER(wintypes.DWORD))
    rect_of = proto(user32.GetWindowRect, wintypes.BOOL, wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    style_of = proto(user32.GetWindowLongW, ctypes.c_long, wintypes.HWND, ctypes.c_int)
    open_process = proto(kernel32.OpenProcess, H, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    query_name = proto(kernel32.QueryFullProcessImageNameW, wintypes.BOOL, H, wintypes.DWORD,
                       wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    close_handle = proto(kernel32.CloseHandle, wintypes.BOOL, H)
    dwm_attr = None
    if dwm is not None:
        dwm_attr = proto(dwm.DwmGetWindowAttribute, ctypes.c_long, wintypes.HWND, wintypes.DWORD,
                         ctypes.c_void_p, wintypes.DWORD)

    exe_cache: dict[int, str] = {}

    def exe_of(pid: int) -> str:
        if pid in exe_cache:
            return exe_cache[pid]
        path = ""
        handle = open_process(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if handle:
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(1024)
                if query_name(handle, 0, buf, ctypes.byref(size)):
                    path = buf.value
            finally:
                close_handle(handle)
        exe_cache[pid] = path
        return path

    def title_of(hwnd: Any) -> str:
        n = text_len(hwnd)
        if n <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(n + 1)
        text_of(hwnd, buf, n + 1)
        return buf.value

    def cloaked(hwnd: Any) -> bool:
        if dwm_attr is None:
            return False
        value = wintypes.DWORD(0)
        return dwm_attr(hwnd, 14, ctypes.byref(value), ctypes.sizeof(value)) == 0 and value.value != 0

    def inner_pid(parent: Any, host_pid: int) -> int:
        """Las apps UWP viven dentro de ApplicationFrameHost: busca el proceso real."""
        found: list[int] = []

        def on_child(child: Any, _lparam: Any) -> bool:
            pid = wintypes.DWORD(0)
            pid_of(child, ctypes.byref(pid))
            if pid.value and pid.value != host_pid:
                found.append(pid.value)
                return False
            return True

        enum_children(parent, enum_proc(on_child), 0)
        return found[0] if found else 0

    result: list[dict[str, Any]] = []

    def on_window(hwnd: Any, _lparam: Any) -> bool:
        try:
            if not hwnd or not is_visible(hwnd):
                return True
            title = title_of(hwnd).strip()
            if not title:
                return True
            style = style_of(hwnd, -20) & 0xFFFFFFFF  # GWL_EXSTYLE
            if (style & 0x80) and not (style & 0x40000):  # TOOLWINDOW sin APPWINDOW
                return True
            if cloaked(hwnd):
                return True
            rect = wintypes.RECT()
            if not rect_of(hwnd, ctypes.byref(rect)):
                return True
            minimized = bool(is_iconic(hwnd))
            if not minimized and (rect.right - rect.left < 2 or rect.bottom - rect.top < 2):
                return True
            pid = wintypes.DWORD(0)
            pid_of(hwnd, ctypes.byref(pid))
            real_pid = pid.value
            exe = exe_of(real_pid)
            if Path(exe).name.casefold() == "applicationframehost.exe":
                inner = inner_pid(hwnd, real_pid)
                if inner:
                    real_pid, exe = inner, exe_of(inner)
            proc = Path(exe).name if exe else ""
            result.append({
                "hwnd": int(hwnd),
                "pid": int(real_pid),
                "proc": proc,
                "exe": exe,
                "title": title,
                "rect": (rect.left, rect.top, rect.right, rect.bottom),
                "minimized": minimized,
                "blocked": is_blocked(proc, blocked_list),
            })
        except Exception:
            pass
        return True

    with _dpi_aware():
        enum_windows(enum_proc(on_window), 0)
    return result


# ── Windows: captura de una ventana ──────────────────────────────────────
def black_ratio(bgra: bytes) -> float:
    """Parte de pixeles negros en una muestra (detecta capturas vacias)."""
    n = len(bgra) // 4
    if n == 0:
        return 1.0
    step = max(1, n // 5000)
    total = dark = 0
    for i in range(0, n, step):
        o = i * 4
        total += 1
        if bgra[o] == 0 and bgra[o + 1] == 0 and bgra[o + 2] == 0:
            dark += 1
    return dark / total


def capture_window_bgra(hwnd: int, max_dim: int = 1600,
                        screen_fallback: bool = True) -> dict[str, Any]:
    """Captura una ventana y la reduce para que su lado mayor sea <= max_dim.

    Primero PrintWindow (funciona aunque otra ventana la tape). Si sale vacia o
    casi negra, y `screen_fallback` es True, copia esa zona de la pantalla. Esa
    copia incluiria lo que tape la ventana, por eso quien llama la permite solo
    si nada la cubre. Devuelve width, height, bgra, method, black_ratio y note.
    """
    if os.name != "nt":
        raise OSError("window capture is only available on Windows")
    import ctypes
    from ctypes import wintypes

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD), ("bmiColors", wintypes.DWORD * 3),
        ]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    def proto(fn: Any, restype: Any, *argtypes: Any) -> Any:
        fn.restype, fn.argtypes = restype, list(argtypes)
        return fn

    H, I = wintypes.HANDLE, ctypes.c_int
    rect_of = proto(user32.GetWindowRect, wintypes.BOOL, wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    print_window = proto(user32.PrintWindow, wintypes.BOOL, wintypes.HWND, H, wintypes.UINT)
    get_dc = proto(user32.GetDC, H, H)
    release_dc = proto(user32.ReleaseDC, I, H, H)
    create_dc = proto(gdi32.CreateCompatibleDC, H, H)
    create_bmp = proto(gdi32.CreateCompatibleBitmap, H, H, I, I)
    select = proto(gdi32.SelectObject, H, H, H)
    set_mode = proto(gdi32.SetStretchBltMode, I, H, I)
    brush_org = proto(gdi32.SetBrushOrgEx, wintypes.BOOL, H, I, I, ctypes.c_void_p)
    stretch = proto(gdi32.StretchBlt, wintypes.BOOL, H, I, I, I, I, H, I, I, I, I, wintypes.DWORD)
    get_bits = proto(gdi32.GetDIBits, I, H, H, wintypes.UINT, wintypes.UINT,
                     ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT)
    delete_obj = proto(gdi32.DeleteObject, wintypes.BOOL, H)
    delete_dc = proto(gdi32.DeleteDC, wintypes.BOOL, H)

    srccopy = 0x00CC0020
    captureblt = 0x40000000
    with _dpi_aware():
        rect = wintypes.RECT()
        if not rect_of(hwnd, ctypes.byref(rect)):
            raise OSError("the window no longer exists")
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if w < 2 or h < 2:
            raise ValueError("the window has no visible size")
        scale = min(1.0, max_dim / max(w, h))
        tw, th = max(1, round(w * scale)), max(1, round(h * scale))
        resized = (tw, th) != (w, h)

        screen = get_dc(None)
        full_dc = create_dc(screen)
        out_dc = create_dc(screen)
        full_bmp = create_bmp(screen, w, h)
        out_bmp = create_bmp(screen, tw, th) if resized else full_bmp
        try:
            if not (screen and full_dc and out_dc and full_bmp and out_bmp):
                raise MemoryError("Windows could not allocate the capture buffers")

            def read_bits() -> bytes:
                buf = ctypes.create_string_buffer(tw * th * 4)
                info = BITMAPINFO(biSize=40, biWidth=tw, biHeight=-th, biPlanes=1, biBitCount=32)
                if get_bits(screen, out_bmp, 0, th, buf, ctypes.byref(info), 0) != th:
                    raise OSError("Windows could not read the window pixels")
                return buf.raw

            # 1) PrintWindow con PW_RENDERFULLCONTENT (0x2).
            previous = select(full_dc, full_bmp)
            printed = bool(print_window(hwnd, full_dc, 0x2))
            select(full_dc, previous)
            if resized:
                prev_full = select(full_dc, full_bmp)
                prev_out = select(out_dc, out_bmp)
                set_mode(out_dc, 4)  # HALFTONE: reduccion suave
                brush_org(out_dc, 0, 0, None)
                stretch(out_dc, 0, 0, tw, th, full_dc, 0, 0, w, h, srccopy)
                select(out_dc, prev_out)
                select(full_dc, prev_full)
            data = read_bits()
            ratio = black_ratio(data)
            method, note = "PrintWindow", ""

            # 2) Copia de la pantalla si PrintWindow fallo o salio casi negra.
            if (not printed or ratio > 0.5) and screen_fallback:
                prev_out = select(out_dc, out_bmp)
                set_mode(out_dc, 4)
                brush_org(out_dc, 0, 0, None)
                stretch(out_dc, 0, 0, tw, th, screen, rect.left, rect.top, w, h, srccopy | captureblt)
                select(out_dc, prev_out)
                data2 = read_bits()
                ratio2 = black_ratio(data2)
                if not printed or ratio2 < ratio:
                    data, ratio, method = data2, ratio2, "screen copy"
            elif not printed:
                raise RuntimeError(
                    "Windows could not draw this window by itself and another window covers it, "
                    "so a screen copy would show that window too.")
            if ratio > 0.5:
                note = ("The capture is mostly black: the program may draw with the GPU and hide "
                        "its content from Windows. Ask the user to bring the window to the front "
                        "and try again.")
            return {"width": tw, "height": th, "bgra": data, "method": method,
                    "black_ratio": ratio, "note": note}
        finally:
            if resized and out_bmp:
                delete_obj(out_bmp)
            if full_bmp:
                delete_obj(full_bmp)
            if out_dc:
                delete_dc(out_dc)
            if full_dc:
                delete_dc(full_dc)
            if screen:
                release_dc(None, screen)


# ── Windows: OCR ─────────────────────────────────────────────────────────
_OCR_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
[void][Windows.Storage.FileAccessMode, Windows.Storage, ContentType = WindowsRuntime]
[void][Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
[void][Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
[void][Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType = WindowsRuntime]
[void][Windows.Media.Ocr.OcrResult, Windows.Media.Ocr, ContentType = WindowsRuntime]
[void][Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$type) {
  $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
  [void]$task.Wait(-1)
  $task.Result
}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:ZS_OCR_IMG)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$lang = $env:ZS_OCR_LANG
if ($lang) {
  $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new($lang))
} else {
  $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if (-not $engine) { throw 'NO_OCR_ENGINE' }
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$lines = @($result.Lines | ForEach-Object { $_.Text })
[IO.File]::WriteAllText($env:ZS_OCR_OUT, ($lines -join "`n"), (New-Object System.Text.UTF8Encoding($false)))
'''

_LANG_RE = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$")


def ocr_png(png: bytes, language: str = "", timeout: int = 60) -> str:
    """Lee el texto de un PNG con el OCR de Windows (Windows.Media.Ocr).

    `language` es una etiqueta BCP-47 ("es", "en-US"); vacio usa los idiomas del
    perfil del usuario. Lanza RuntimeError con una explicacion si no se puede.
    """
    if os.name != "nt":
        raise OSError("OCR is only available on Windows")
    language = str(language or "").strip()
    if language and not _LANG_RE.match(language):
        raise ValueError("language must be a BCP-47 tag such as 'es' or 'en-US'")
    root = Path(os.environ.get("SystemRoot") or r"C:\Windows")
    powershell = root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if not powershell.is_file():
        raise RuntimeError("Windows PowerShell was not found; OCR needs it")
    encoded = base64.b64encode(_OCR_SCRIPT.encode("utf-16-le")).decode("ascii")
    with tempfile.TemporaryDirectory(prefix="zs_ocr_") as tmp:
        image = Path(tmp) / "window.png"
        out = Path(tmp) / "text.txt"
        image.write_bytes(png)
        env = dict(os.environ, ZS_OCR_IMG=str(image), ZS_OCR_OUT=str(out), ZS_OCR_LANG=language)
        try:
            proc = subprocess.run(
                [str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-EncodedCommand", encoded],
                capture_output=True, timeout=timeout, env=env, creationflags=0x08000000)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"OCR did not finish in {timeout} s") from None
        if proc.returncode != 0 or not out.is_file():
            err = proc.stderr.decode("utf-8", "replace") + proc.stdout.decode("utf-8", "replace")
            if "NO_OCR_ENGINE" in err:
                which = f"language '{language}'" if language else "the user's languages"
                raise RuntimeError(
                    f"Windows has no OCR engine for {which}. The user can add it in Settings > "
                    "Time & language > Language & region (language pack with 'Optical character "
                    "recognition'). Meanwhile use pc_window_capture if you can read images.")
            raise RuntimeError("OCR failed: " + " ".join(err.split())[:300])
        return out.read_text(encoding="utf-8").strip()


# ── Windows: permiso del usuario ─────────────────────────────────────────
def ask_permission(agent: str, reason: str, what: str, detail: str, delay: int,
                   timeout_s: int = PERMISSION_TIMEOUT_S) -> bool:
    """Si/No en el escritorio antes de CADA captura. Sin respuesta a tiempo es No."""
    if os.environ.get("ZS_PC_OUTSIDE_PROMPT_MODE", "").strip().lower() == "deny":
        return False
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        ask = ctypes.WinDLL("user32", use_last_error=True).MessageBoxTimeoutW
        ask.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                        wintypes.UINT, wintypes.WORD, wintypes.DWORD]
        ask.restype = ctypes.c_int
        msg = (
            f"La IA '{agent}' quiere {what}.\n\n"
            f"Motivo que dice: {reason or 'no indicado'}\n\n"
            f"{detail}\n"
            f"Se toma {delay} s despues de aceptar. Sin respuesta en {timeout_s} s cuenta como No.\n\n"
            "¿Autorizas ESTA vez?"
        )
        # Si/No | icono de aviso | "No" por defecto | siempre encima | en primer plano
        flags = 0x4 | 0x30 | 0x100 | 0x40000 | 0x10000
        return ask(None, msg, "ZeroScript - Ver un programa", flags, 0, timeout_s * 1000) == 6
    except Exception:
        return False
