"""Optional browser acceptance checks against Compose. Requires playwright and Chromium."""

import argparse
from pathlib import Path

from cloud import local_url
from playwright.sync_api import sync_playwright

p = argparse.ArgumentParser()
p.add_argument("--channel", default="chromium")
p.add_argument("--url", default=local_url())
args = p.parse_args()
Path("reports/runs").mkdir(parents=True, exist_ok=True)
with sync_playwright() as engine:
    browser = engine.chromium.launch(channel=args.channel, headless=True)
    for width, height in ((1440, 980), (390, 844)):
        page = browser.new_page(viewport={"width": width, "height": height})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(args.url)
        page.get_by_text("Operational").wait_for()
        page.select_option("#range", "5")
        page.get_by_text("Per 5 sec").wait_for()
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
        page.screenshot(path=f"reports/runs/dashboard-{width}.png", full_page=True)
        page.click("#theme")
        page.click("#history")
        page.get_by_text("Release history").wait_for()
        page.click("#add")
        assert page.locator("dialog").is_visible()
        page.click("#close")
        page.click("#home")
        assert not errors, errors
        print(f"Passed at {width}x{height}")
        page.close()
    browser.close()
