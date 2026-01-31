#!/usr/bin/env python3
"""
Test Browser Intelligence Agent independently.

Run: python test_browser_agent.py [command]
"""

import asyncio
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

sys.path.insert(0, str(Path(__file__).parent))

from config import SHOPIFY_ADMIN_EMAIL, SHOPIFY_ADMIN_PASSWORD, SHOPIFY_STORE_URL

app = typer.Typer()
console = Console()


@app.command()
def test_browser_launch():
    """Test browser can launch."""
    console.print("[bold]Testing: Browser Launch[/bold]")

    async def _launch():
        from tools.browser_tools import BrowserIntelligence

        browser = BrowserIntelligence()
        await browser.launch(headless=False)
        console.print("✓ Browser launched")
        await asyncio.sleep(2)
        await browser.close()
        console.print("✓ Browser closed")

    asyncio.get_event_loop().run_until_complete(_launch())


@app.command()
def test_shopify_login(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    email: str = typer.Option(SHOPIFY_ADMIN_EMAIL, "--email", "-e"),
    password: str = typer.Option(SHOPIFY_ADMIN_PASSWORD, "--password", "-p", hide_input=True),
):
    """Test Shopify admin login."""
    console.print("[bold]Testing: Shopify Login[/bold]")

    if not all([store_url, email, password]):
        console.print("[red]Store URL, email, and password are required[/red]")
        raise typer.Exit(1)

    async def _login():
        from tools.browser_tools import BrowserIntelligence

        browser = BrowserIntelligence()
        await browser.launch(headless=False)

        try:
            success = await browser.login_to_shopify_admin(store_url, email, password)
            if success:
                console.print(f"✓ Logged in, current URL: {browser.page.url}")
            else:
                console.print("[red]✗ Login failed[/red]")

            await asyncio.sleep(3)
        finally:
            await browser.close()

    asyncio.get_event_loop().run_until_complete(_login())


@app.command()
def test_network_filtering(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    email: str = typer.Option(SHOPIFY_ADMIN_EMAIL, "--email", "-e"),
    password: str = typer.Option(SHOPIFY_ADMIN_PASSWORD, "--password", "-p", hide_input=True),
    duration: int = typer.Option(10, "--duration", "-d", help="Capture duration in seconds"),
):
    """Test network capture with filtering."""
    console.print("[bold]Testing: Network Filtering[/bold]")

    if not all([store_url, email, password]):
        console.print("[red]Store URL, email, and password are required[/red]")
        raise typer.Exit(1)

    async def _capture():
        from tools.browser_tools import BrowserIntelligence, is_order_related_request

        browser = BrowserIntelligence()
        await browser.launch(headless=False)

        try:
            await browser.login_to_shopify_admin(store_url, email, password)
            await browser.start_passive_monitoring()
            await browser.navigate_to_orders()

            console.print(f"Capturing for {duration} seconds...")
            await asyncio.sleep(duration)

            requests = await browser.stop_passive_monitoring()
            filtered = [r for r in requests if is_order_related_request(r)]

            console.print(f"\nRaw requests: {len(requests)}")
            console.print(f"After filtering: {len(filtered)}")
            if requests:
                console.print(f"Filter ratio: {len(filtered)/len(requests):.1%}")

            if filtered:
                table = Table(title="Filtered Requests (sample)")
                table.add_column("Method")
                table.add_column("URL (truncated)")
                table.add_column("Status")

                for r in filtered[:10]:
                    table.add_row(r.method, r.url[:60] + "...", str(r.response_status))

                console.print(table)

        finally:
            await browser.close()

    asyncio.get_event_loop().run_until_complete(_capture())


@app.command()
def test_button_detection(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    email: str = typer.Option(SHOPIFY_ADMIN_EMAIL, "--email", "-e"),
    password: str = typer.Option(SHOPIFY_ADMIN_PASSWORD, "--password", "-p", hide_input=True),
):
    """Test order-related button detection."""
    console.print("[bold]Testing: Button Detection[/bold]")

    if not all([store_url, email, password]):
        console.print("[red]Store URL, email, and password are required[/red]")
        raise typer.Exit(1)

    async def _detect():
        from tools.browser_tools import BrowserIntelligence

        browser = BrowserIntelligence()
        await browser.launch(headless=False)

        try:
            await browser.login_to_shopify_admin(store_url, email, password)
            await browser.navigate_to_orders()
            await asyncio.sleep(3)

            buttons = await browser.scan_action_buttons()

            console.print(f"\n✓ Found {len(buttons)} order-related buttons")

            if buttons:
                table = Table(title="Detected Order Buttons")
                table.add_column("Text")
                table.add_column("Purpose")
                table.add_column("Selector")

                for b in buttons:
                    table.add_row(b.text[:30], b.likely_purpose, b.selector[:40])

                console.print(table)

        finally:
            await browser.close()

    asyncio.get_event_loop().run_until_complete(_detect())


@app.command()
def test_page_type_detection(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    email: str = typer.Option(SHOPIFY_ADMIN_EMAIL, "--email", "-e"),
    password: str = typer.Option(SHOPIFY_ADMIN_PASSWORD, "--password", "-p", hide_input=True),
):
    """Test page type detection."""
    console.print("[bold]Testing: Page Type Detection[/bold]")

    if not all([store_url, email, password]):
        console.print("[red]Store URL, email, and password are required[/red]")
        raise typer.Exit(1)

    async def _detect():
        from tools.browser_tools import BrowserIntelligence, detect_page_type

        browser = BrowserIntelligence()
        await browser.launch(headless=False)

        try:
            await browser.login_to_shopify_admin(store_url, email, password)

            # Test various pages
            pages = [
                ("Orders", f"https://{store_url}/admin/orders"),
                ("Products", f"https://{store_url}/admin/products"),
                ("Home", f"https://{store_url}/admin"),
            ]

            for name, url in pages:
                await browser.page.goto(url)
                await asyncio.sleep(2)
                page_type = await detect_page_type(browser.page)
                console.print(f"  {name}: {page_type.value}")

        finally:
            await browser.close()

    asyncio.get_event_loop().run_until_complete(_detect())


@app.command()
def test_third_party_detection(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    email: str = typer.Option(SHOPIFY_ADMIN_EMAIL, "--email", "-e"),
    password: str = typer.Option(SHOPIFY_ADMIN_PASSWORD, "--password", "-p", hide_input=True),
    duration: int = typer.Option(15, "--duration", "-d"),
):
    """Test third-party API call detection."""
    console.print("[bold]Testing: Third-Party API Detection[/bold]")

    if not all([store_url, email, password]):
        console.print("[red]Store URL, email, and password are required[/red]")
        raise typer.Exit(1)

    async def _detect():
        from tools.browser_tools import BrowserIntelligence

        browser = BrowserIntelligence()
        await browser.launch(headless=False)

        try:
            await browser.login_to_shopify_admin(store_url, email, password)
            await browser.start_passive_monitoring()
            await browser.navigate_to_orders()

            console.print(f"Monitoring for {duration} seconds...")
            await asyncio.sleep(duration)

            await browser.stop_passive_monitoring()
            third_party = browser.get_third_party_api_calls()

            console.print(f"\n✓ Found {len(third_party)} third-party API calls")

            if third_party:
                table = Table(title="Third-Party API Calls")
                table.add_column("App")
                table.add_column("Purpose")
                table.add_column("Endpoint")

                for call in third_party[:10]:
                    table.add_row(call.app_name, call.purpose, call.endpoint[:50])

                console.print(table)

        finally:
            await browser.close()

    asyncio.get_event_loop().run_until_complete(_detect())


@app.command()
def test_full_agent(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    email: str = typer.Option(SHOPIFY_ADMIN_EMAIL, "--email", "-e"),
    password: str = typer.Option(SHOPIFY_ADMIN_PASSWORD, "--password", "-p", hide_input=True),
    output: str = typer.Option("", "--output", "-o", help="Save context to file"),
):
    """Test full browser intelligence agent."""
    console.print("[bold]Testing: Full Browser Intel Agent[/bold]")

    if not all([store_url, email, password]):
        console.print("[red]Store URL, email, and password are required[/red]")
        raise typer.Exit(1)

    from agents.browser_intel_agent import BrowserIntelAgent

    agent = BrowserIntelAgent(store_url=store_url, email=email, password=password)
    context = agent.run_sync(headless=False)

    console.print(f"\n✓ Browser Intelligence Complete")
    console.print(f"  Buttons Found: {len(context.detected_buttons)}")
    console.print(f"  Third-Party Services: {context.third_party_services_detected}")
    console.print(f"  Suggested Questions: {len(context.suggested_questions)}")

    if context.summary_for_llm:
        console.print(f"\nPatterns Detected:")
        for pattern in context.summary_for_llm.patterns_detected:
            console.print(f"  • {pattern}")

    if output:
        Path(output).write_text(context.model_dump_json(indent=2))
        console.print(f"\n[green]Context saved to: {output}[/green]")


@app.command()
def test_screenshot(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    email: str = typer.Option(SHOPIFY_ADMIN_EMAIL, "--email", "-e"),
    password: str = typer.Option(SHOPIFY_ADMIN_PASSWORD, "--password", "-p", hide_input=True),
    output: str = typer.Option("screenshot.png", "--output", "-o"),
):
    """Take annotated screenshot of orders page."""
    console.print("[bold]Testing: Annotated Screenshot[/bold]")

    if not all([store_url, email, password]):
        console.print("[red]Store URL, email, and password are required[/red]")
        raise typer.Exit(1)

    async def _screenshot():
        from tools.browser_tools import BrowserIntelligence

        browser = BrowserIntelligence()
        await browser.launch(headless=False)

        try:
            await browser.login_to_shopify_admin(store_url, email, password)
            await browser.navigate_to_orders()
            await asyncio.sleep(3)

            path = await browser.screenshot_with_annotations(output, highlight_buttons=True)
            console.print(f"✓ Screenshot saved to: {path}")

        finally:
            await browser.close()

    asyncio.get_event_loop().run_until_complete(_screenshot())


if __name__ == "__main__":
    app()
