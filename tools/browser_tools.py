"""
Browser automation tools using Playwright (async, server-safe).
"""
import time
from langchain_core.tools import tool

_browser = None
_page = None
_pw = None

async def _get_page():
    """Lazy-init browser. Only starts when first browser tool is called."""
    global _browser, _page, _pw
    if _page is None:
        from playwright.async_api import async_playwright
        _pw = await async_playwright().start()
        _browser = await _pw.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-blink-features=AutomationControlled",
            ]
        )
        context = await _browser.new_context(
            viewport={"width": 1280, "height": 800}
        )
        _page = await context.new_page()
    return _page

@tool
async def open_url(url: str) -> str:
    """Open a URL in the browser. Use this to navigate to websites."""
    try:
        page = await _get_page()
        await page.goto(url, timeout=15000)
        await page.wait_for_load_state("domcontentloaded")
        title = await page.title()
        return f"✅ Opened: {url}\nPage title: {title}"
    except Exception as e:
        return f"❌ Failed to open {url}: {e}"

@tool
async def click_element(selector: str) -> str:
    """Click an element on the page using a CSS selector.
    Examples: 'button#submit', 'a.nav-link', 'input[type=submit]', 'text=Sign In'"""
    try:
        page = await _get_page()
        await page.wait_for_selector(selector, timeout=10000)
        await page.click(selector, timeout=10000)
        await page.wait_for_load_state("domcontentloaded")
        return f"✅ Clicked: {selector}"
    except Exception as e:
        return f"❌ Could not click '{selector}': {e}"

@tool
async def type_text(selector: str, text: str) -> str:
    """Type text into an input field. Use CSS selector to find the field.
    Examples: selector='input#email', text='user@example.com'"""
    try:
        page = await _get_page()
        await page.wait_for_selector(selector, timeout=10000)
        await page.fill(selector, text, timeout=10000)
        return f"✅ Typed into {selector}"
    except Exception as e:
        return f"❌ Could not type into '{selector}': {e}"

@tool
async def screenshot() -> str:
    """Take a screenshot of the current browser page. Returns the file path."""
    try:
        import pathlib
        page = await _get_page()
        screenshot_dir = pathlib.Path(__file__).parent.parent / "workspace" / "_screenshots"
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        filename = f"screenshot_{int(time.time())}.png"
        filepath = screenshot_dir / filename
        await page.screenshot(path=str(filepath))
        return f"✅ Screenshot saved: _screenshots/{filename}"
    except Exception as e:
        return f"❌ Screenshot failed: {e}"

@tool
async def get_page_text() -> str:
    """Get the visible text content of the current browser page.
    Useful for reading what's on screen."""
    try:
        page = await _get_page()
        text = await page.inner_text("body")
        if len(text) > 4000:
            text = text[:2000] + "\n\n... (truncated) ...\n\n" + text[-2000:]
        return f"Page text:\n{text}"
    except Exception as e:
        return f"❌ Could not get page text: {e}"

@tool
async def scroll_page(direction: str = "down", amount: int = 500) -> str:
    """Scroll the browser page up or down.
    direction: 'down' or 'up'
    amount: pixels to scroll (default 500)"""
    try:
        page = await _get_page()
        pixels = amount if direction == "down" else -amount
        await page.evaluate(f"window.scrollBy(0, {pixels})")
        return f"✅ Scrolled {direction} by {amount}px"
    except Exception as e:
        return f"❌ Scroll failed: {e}"

@tool
async def wait_seconds(seconds: int = 2) -> str:
    """Wait for a number of seconds. Useful after clicking play on a video.
    seconds: how long to wait (default 2, max 10)"""
    try:
        import asyncio
        secs = min(int(seconds), 10)
        await asyncio.sleep(secs)
        return f"✅ Waited {secs} seconds"
    except Exception as e:
        return f"❌ Wait failed: {e}"
