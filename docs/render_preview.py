"""Render a README illustration from the actual brief code and synthetic test fixture."""

from pathlib import Path
import textwrap

from PIL import Image, ImageDraw, ImageFont

from driftline.app.brand import ASSETS
from driftline.app.case_brief import brief, export_html
from tests.test_display import REPORT

ROOT = Path(__file__).resolve().parents[1]


def main():
    report = {**REPORT, "customer": {"name": "Synthetic Office Supplier"}}
    summary, observations, ai, checks = brief(report)
    docs = ROOT / "docs"
    (docs / "case-preview.html").write_text(export_html(report, summary, observations, ai, checks), encoding="utf-8")
    fonts = ROOT / "static" / "fonts"
    regular = ImageFont.truetype(str(fonts / "SpaceGrotesk_400Regular.ttf"), 22)
    bold = ImageFont.truetype(str(fonts / "SpaceGrotesk_700Bold.ttf"), 27)
    title = ImageFont.truetype(str(fonts / "SpaceGrotesk_700Bold.ttf"), 41)
    small = ImageFont.truetype(str(fonts / "SpaceGrotesk_400Regular.ttf"), 18)
    canvas = Image.new("RGB", (984, 620), "#091526")
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((30, 26, 954, 591), 17, fill="#101f36", outline="#2b4466", width=2)
    draw.line((48, 27, 936, 27), fill="#5b8cff", width=3)
    # The artwork is drawn at display size in the README figure.
    logo = Image.open(ASSETS / "driftline-logo-dark.webp").convert("RGB")
    logo.thumbnail((200, 67), Image.Resampling.LANCZOS)
    canvas.paste(logo, (47, 44))
    draw.text((73, 120), "Investigation brief", font=title, fill="#f7f8fa")
    draw.text((75, 178), "CASE 1 · SYNTHETIC OFFICE SUPPLIER", font=small, fill="#a5bfff")
    draw.multiline_text((75, 226), "\n".join(textwrap.wrap(summary, 75)), font=regular, fill="#f7f8fa", spacing=6)
    draw.text((75, 300), "Why this case was flagged", font=bold, fill="#f7f8fa")
    offset = 343
    for observation in observations:
        draw.text((75, offset), observation["reference"], font=small, fill="#a5bfff")
        draw.multiline_text((196, offset - 2), "\n".join(textwrap.wrap(observation["text"], 62)),
                            font=regular, fill="#f7f8fa", spacing=3)
        offset += 77
    draw.line((75, 501, 901, 501), fill="#2b4466", width=1)
    draw.text((75, 521), "Recommended next step", font=small, fill="#a5bfff")
    draw.text((75, 547), checks[0][0], font=regular, fill="#f7f8fa")
    canvas.save(docs / "case-preview.png", optimize=True)


if __name__ == "__main__":
    main()
