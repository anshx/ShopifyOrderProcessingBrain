"""Browser Intelligence Agent - Gathers order intelligence via browser automation."""

import asyncio
import logging
from typing import Any, Dict, List, Optional

# Strands SDK is optional - graceful fallback if not installed
try:
    from strands import Agent, tool
    STRANDS_AVAILABLE = True
except ImportError:
    STRANDS_AVAILABLE = False
    def tool(func):
        return func
    Agent = None

from config import SHOPIFY_ADMIN_EMAIL, SHOPIFY_ADMIN_PASSWORD, SHOPIFY_STORE_URL
from models.schemas import (
    ActionButton,
    BrowserQAContext,
    BrowserSummaryForLLM,
    NetworkRequest,
)
from tools.browser_tools import BrowserIntelligence

logger = logging.getLogger(__name__)


class BrowserIntelAgent:
    """Agent for gathering order intelligence via browser automation."""

    def __init__(
        self,
        store_url: Optional[str] = None,
        email: Optional[str] = None,
        password: Optional[str] = None,
    ):
        self.store_url = store_url or SHOPIFY_STORE_URL
        self.email = email or SHOPIFY_ADMIN_EMAIL
        self.password = password or SHOPIFY_ADMIN_PASSWORD

        self.browser: Optional[BrowserIntelligence] = None
        self.qa_context: Optional[BrowserQAContext] = None

    async def run(self, headless: bool = False) -> BrowserQAContext:
        """
        Run the full browser intelligence gathering process.

        Args:
            headless: Whether to run browser in headless mode

        Returns:
            BrowserQAContext with gathered intelligence
        """
        logger.info(f"Starting browser intelligence gathering for {self.store_url}")

        try:
            # Initialize browser
            self.browser = BrowserIntelligence()
            await self.browser.launch(headless=headless)

            # Login to Shopify admin
            logger.info("Logging in to Shopify admin...")
            success = await self.browser.login_to_shopify_admin(
                self.store_url, self.email, self.password
            )
            if not success:
                raise Exception("Failed to login to Shopify admin")

            # Start passive monitoring
            logger.info("Starting passive network monitoring...")
            await self.browser.start_passive_monitoring()

            # Navigate to orders page
            logger.info("Navigating to orders page...")
            await self.browser.navigate_to_orders()

            # Wait for page to load and capture network activity
            await asyncio.sleep(5)

            # Scan for action buttons
            logger.info("Scanning for action buttons...")
            buttons = await self.browser.scan_action_buttons()
            logger.info(f"Found {len(buttons)} order-related buttons")

            # Check if we should capture on this page
            should_capture = await self.browser.should_capture_on_current_page()
            logger.info(f"Should capture: {should_capture}")

            # Detect background syncs
            syncs = await self.browser.detect_background_syncs()
            logger.info(f"Detected {len(syncs)} background sync patterns")

            # Get third-party API calls
            third_party = self.browser.get_third_party_api_calls()
            logger.info(f"Found {len(third_party)} third-party API calls")

            # Generate Q&A context
            logger.info("Generating Q&A context...")
            self.qa_context = await self.browser.generate_qa_context()

            return self.qa_context

        finally:
            # Clean up
            if self.browser:
                await self.browser.close()

    async def inspect_specific_order(self, order_number: str) -> Dict[str, Any]:
        """
        Inspect a specific order in the admin.

        Args:
            order_number: Order number to inspect

        Returns:
            Inspection results
        """
        if not self.browser or not self.browser.page:
            raise Exception("Browser not initialized")

        # Navigate to specific order
        base_url = f"https://{self.store_url}/admin/orders"
        await self.browser.page.goto(f"{base_url}?query={order_number}")
        await asyncio.sleep(2)

        # Click on the order
        order_link = await self.browser.page.query_selector(f'a:has-text("{order_number}")')
        if order_link:
            await order_link.click()
            await self.browser.page.wait_for_load_state("networkidle")

        # Scan buttons on order detail page
        buttons = await self.browser.scan_action_buttons()

        return {
            "order_number": order_number,
            "buttons_found": [b.model_dump() for b in buttons],
            "page_url": self.browser.page.url,
        }

    async def take_annotated_screenshot(self, output_path: str) -> str:
        """Take a screenshot with buttons highlighted."""
        if not self.browser:
            raise Exception("Browser not initialized")

        return await self.browser.screenshot_with_annotations(output_path)

    def run_sync(self, headless: bool = False) -> BrowserQAContext:
        """Synchronous wrapper for run()."""
        return asyncio.get_event_loop().run_until_complete(self.run(headless=headless))


# Tool functions for Strands Agent integration
@tool
def gather_browser_intelligence(
    store_url: str,
    email: str,
    password: str,
    headless: bool = False,
) -> Dict[str, Any]:
    """
    Gather order intelligence via browser automation.

    Args:
        store_url: Shopify store URL
        email: Admin email
        password: Admin password
        headless: Run browser in headless mode

    Returns:
        Browser intelligence as dictionary
    """
    agent = BrowserIntelAgent(store_url=store_url, email=email, password=password)
    context = agent.run_sync(headless=headless)
    return context.model_dump()


@tool
def scan_order_page_buttons(
    store_url: str,
    email: str,
    password: str,
) -> List[Dict[str, Any]]:
    """
    Scan the orders page for action buttons.

    Args:
        store_url: Shopify store URL
        email: Admin email
        password: Admin password

    Returns:
        List of detected buttons
    """
    async def _scan():
        browser = BrowserIntelligence()
        await browser.launch(headless=False)

        try:
            await browser.login_to_shopify_admin(store_url, email, password)
            await browser.navigate_to_orders()
            await asyncio.sleep(3)

            buttons = await browser.scan_action_buttons()
            return [b.model_dump() for b in buttons]
        finally:
            await browser.close()

    return asyncio.get_event_loop().run_until_complete(_scan())


@tool
def capture_network_on_order_page(
    store_url: str,
    email: str,
    password: str,
    duration_seconds: int = 10,
) -> Dict[str, Any]:
    """
    Capture network requests on the orders page.

    Args:
        store_url: Shopify store URL
        email: Admin email
        password: Admin password
        duration_seconds: How long to capture

    Returns:
        Network capture summary
    """
    async def _capture():
        browser = BrowserIntelligence()
        await browser.launch(headless=False)

        try:
            await browser.login_to_shopify_admin(store_url, email, password)
            await browser.start_passive_monitoring()
            await browser.navigate_to_orders()

            # Wait for capture duration
            await asyncio.sleep(duration_seconds)

            requests = await browser.stop_passive_monitoring()
            third_party = browser.get_third_party_api_calls()

            return {
                "total_requests": len(requests),
                "third_party_calls": [c.model_dump() for c in third_party],
                "background_syncs": await browser.detect_background_syncs(),
            }
        finally:
            await browser.close()

    return asyncio.get_event_loop().run_until_complete(_capture())


def create_browser_intel_agent() -> Agent:
    """Create a Strands Agent for browser intelligence gathering."""
    system_prompt = """You are a Browser Intelligence Agent for analyzing Shopify admin behavior.

Your role is to:
1. Observe the Shopify admin interface via browser automation
2. Detect order-related buttons and their purposes
3. Capture network requests to identify third-party integrations
4. Identify background syncs and polling patterns

Use your tools to:
- gather_browser_intelligence: Run the full browser inspection process
- scan_order_page_buttons: Quick scan of order page buttons
- capture_network_on_order_page: Capture network activity

Important:
- Do NOT click buttons that could modify data
- Focus on passive observation
- Look for patterns that reveal the merchant's workflow

Report findings including:
- Third-party services detected (Shiprocket, Exotel, etc.)
- Action buttons found (confirm, ship, risk management)
- Background sync patterns"""

    return Agent(
        name="browser_intel_agent",
        system_prompt=system_prompt,
        tools=[
            gather_browser_intelligence,
            scan_order_page_buttons,
            capture_network_on_order_page,
        ],
    )
