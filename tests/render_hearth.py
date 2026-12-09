"""Screenshots of the KEEP Hearth card in a running HA (default theme, like Jack's).
Run:  python render_hearth.py <out-dir> [path]"""
import asyncio
import sys

sys.path.insert(0, "/home/claude/keepdash/tests")
from render import BASE, tokens  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402

SIZES = [("tablet", 1280, 800, 1, False), ("phone", 390, 844, 2, False), ("tablet-dark", 1280, 800, 1, True), ("desktop", 1920, 1080, 1, False)]


async def main(out, path):
    tok = tokens()
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        for name, w, h, scale, dark in SIZES:
            ctx = await browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=scale, color_scheme="dark" if dark else "light")
            page = await ctx.new_page()
            errors = []
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(BASE + "/auth/authorize?response_type=code")
            await page.evaluate("""([t, d]) => {
                localStorage.setItem('hassTokens', JSON.stringify(t));
                localStorage.setItem('dockedSidebar', JSON.stringify('always_hidden'));
                localStorage.setItem('selectedTheme', JSON.stringify({theme: 'default', dark: d}));
            }""", [tok, dark])
            await page.goto(BASE + path)
            await page.wait_for_timeout(7000)
            await page.screenshot(path=f"{out}/hearth-{name}.png", full_page=False)
            if name == "tablet":
                await page.locator("keep-hearth-card").locator("button.tile").first.click()
                await page.wait_for_timeout(1200)
                await page.screenshot(path=f"{out}/hearth-room-sheet.png")
            bad = [e for e in errors if "favicon" not in e]
            print(name, "errors:", len(bad), bad[:3])
            await ctx.close()
        await browser.close()

asyncio.run(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "/hearth-test/home"))
