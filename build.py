"""Builds dist/keep-hearth-card.js: the card with Manrope and Inter embedded (SIL OFL 1.1)."""
import base64, json, sys
from pathlib import Path
here = Path(__file__).parent
fonts = Path(sys.argv[1] if len(sys.argv) > 1 else "/home/claude/keepdash/build/www/keep/fonts")
b64 = lambda f: base64.b64encode((fonts / f).read_bytes()).decode()
css = ("@font-face{font-family:'KEEP Manrope';font-style:normal;font-weight:200 800;font-display:swap;"
       f"src:url(data:font/woff2;base64,{b64('manrope-latin-wght-normal.woff2')}) format('woff2')}}"
       "@font-face{font-family:'KEEP Inter';font-style:normal;font-weight:100 900;font-display:swap;"
       f"src:url(data:font/woff2;base64,{b64('inter-latin-wght-normal.woff2')}) format('woff2')}}")
src = (here / "src/keep-hearth-card.js").read_text()
out = src.replace("/* __FONTS__ */", "const KEEP_FONT_CSS = " + json.dumps(css) + ";", 1)
assert out != src
(here / "dist").mkdir(exist_ok=True)
(here / "dist/keep-hearth-card.js").write_text(out)
print(len(out), "bytes")
