"""Local artwork and presentation shared by the workbench and case export."""

from base64 import b64encode
from functools import lru_cache
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
ASSETS = Path(__file__).resolve().parent / "assets"
ICON = ASSETS / "driftline-icon.webp"
PAPER = "#F7F8FA"
COBALT = "#5B8CFF"
SLATE = "#B3C2D8"
BORDER = "#2B4466"
AMBER = "#F0B97A"
FIGURE_FONT = "JetBrains Mono, Cascadia Mono, Consolas, monospace"


@lru_cache(maxsize=None)
def file_uri(path, mime):
    return f"data:{mime};base64,{b64encode(path.read_bytes()).decode('ascii')}"


def wordmark(*, dark=True):
    return file_uri(ASSETS / ("driftline-logo-dark.webp" if dark else "driftline-logo.webp"), "image/webp")


@lru_cache(maxsize=None)
def stylesheet(name):
    return (ASSETS / f"{name}.css").read_text(encoding="utf-8")


def report_styles():
    fonts = ROOT / "static" / "fonts"
    regular = file_uri(fonts / "SpaceGrotesk_400Regular.ttf", "font/ttf")
    bold = file_uri(fonts / "SpaceGrotesk_700Bold.ttf", "font/ttf")
    return (
        f"@font-face{{font-family:'Space Grotesk';src:url({regular}) format('truetype');font-weight:400}}"
        f"@font-face{{font-family:'Space Grotesk';src:url({bold}) format('truetype');font-weight:700}}"
        + stylesheet("report")
    )
