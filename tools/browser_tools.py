"""Browser automation tools for Shopify admin intelligence gathering."""

import asyncio
import logging
import re
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from models.schemas import (
    ActionButton,
    ActionFlow,
    BrowserQAContext,
    BrowserSummaryForLLM,
    NetworkRequest,
    PageType,
    ThirdPartyAPICall,
)

logger = logging.getLogger(__name__)

# Lazy import playwright to avoid import errors if not installed
try:
    from playwright.async_api import Page, Browser, async_playwright, Request, Response
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False
    logger.warning("Playwright not installed. Browser tools will not be available.")


# === Content-Based Filtering (No Hardcoded URLs) ===

# Infrastructure patterns to always ignore
ALWAYS_IGNORE_URL_PATTERNS = [
    # Auth endpoints
    r"/auth", r"/oauth", r"/login", r"/sso", r"/token",
    r"accounts\.shopify\.com",  # Shopify login pages
    r"/lookup\?", r"/select\?",  # Shopify account selection
    # Analytics (be specific to avoid catching order tracking)
    r"google.*analytics", r"\.pixel\.", r"/pixel/", r"beacon", r"gtm", r"gtag",
    r"facebook.*tr", r"fb.*pixel",
    r"monorail", r"otlp-http",  # Shopify internal analytics
    # Static assets
    r"\.(js|css|png|jpg|jpeg|gif|svg|woff|woff2|ico|map)(\?|$)",
    # Monitoring
    r"sentry", r"bugsnag", r"datadog", r"newrelic", r"rollbar",
    # Chat widgets
    r"intercom", r"crisp", r"freshdesk", r"zendesk", r"drift", r"tawk",
    # CDN/Static
    r"cdn\.", r"static\.", r"assets\.",
    # Shopify internal
    r"\.well-known/", r"dux$",
]

# Known third-party app domains to track specially
THIRD_PARTY_APP_DOMAINS = {
    "shiprocket": {"name": "Shiprocket", "category": "fulfillment"},
    "unicommerce": {"name": "Unicommerce", "category": "fulfillment"},
    "delhivery": {"name": "Delhivery", "category": "shipping"},
    "easyship": {"name": "Easyship", "category": "shipping"},
    "shipstation": {"name": "ShipStation", "category": "fulfillment"},
    "nimbuspost": {"name": "NimbusPost", "category": "shipping"},
    "pickrr": {"name": "Pickrr", "category": "shipping"},
    "exotel": {"name": "Exotel", "category": "ivr"},
    "ozonetel": {"name": "Ozonetel", "category": "ivr"},
    "knowlarity": {"name": "Knowlarity", "category": "ivr"},
    "gokwik": {"name": "GoKwik", "category": "checkout"},
    "razorpay": {"name": "Razorpay", "category": "payment"},
    "cashfree": {"name": "Cashfree", "category": "payment"},
    "spur": {"name": "Spur", "category": "communication"},
    "limechat": {"name": "LimeChat", "category": "communication"},
    "interakt": {"name": "Interakt", "category": "communication"},
    "wati": {"name": "Wati", "category": "communication"},
}

# Login/Auth page patterns to skip
LOGIN_PAGE_PATTERNS = [
    r"accounts\.shopify\.com",
    r"/login", r"/signin", r"/sign-in",
    r"/auth", r"/oauth",
    r"/lookup", r"/select",
    r"password", r"forgot",
]

# Order-related signals
ORDER_SIGNALS = [
    "order_id", "order_number", "order-id", "orderId", "/orders/", "/orders?",
    "fulfillment", "shipment", "shipping",
    "tracking", "awb", "waybill", "carrier", "dispatch", "/track/",
    "cod", "prepaid", "payment_status", "delivery_status",
    "shipping_address", "billing_address",
    "manifest", "label", "pickup",
]

# Button purpose keywords
ORDER_BUTTON_PURPOSES = {
    "confirmation": ["confirm", "verify", "validate", "call", "ivr", "whatsapp", "sms"],
    "fulfillment": ["ship", "fulfill", "dispatch", "create shipment", "label", "manifest", "pickup"],
    "address": ["address", "edit address", "update address", "pincode", "location"],
    "risk": ["hold", "risk", "rto", "fraud", "flag", "block", "suspicious", "verify"],
    "status_change": ["cancel", "refund", "return", "complete", "close", "archive"],
    "bulk_action": ["bulk", "select all", "batch", "multiple", "export"],
}

# Buttons to always ignore
ALWAYS_IGNORE_BUTTON_PATTERNS = [
    # Navigation
    r"^(home|back|menu|close|×|x)$",
    # Support
    r"(help|support|chat with|contact|feedback)",
    # Auth
    r"(login|logout|sign in|sign out|register)",
    # Marketing
    r"(upgrade|premium|subscribe|learn more|watch|tutorial)",
    # Pagination
    r"^(next|previous|show more|load more|\d+)$",
    # Generic UI
    r"^(ok|cancel|save|apply|reset|clear)$",
]


def is_order_related_request(request: NetworkRequest) -> bool:
    """
    Dynamically detect if request is order-related.
    NO hardcoded app URLs - works with any 3rd party app.

    Args:
        request: Network request to analyze

    Returns:
        True if request appears to be order-related
    """
    url_lower = request.url.lower()

    # Step 1: Check if should always ignore
    for pattern in ALWAYS_IGNORE_URL_PATTERNS:
        if re.search(pattern, url_lower):
            return False

    # Step 2: Check URL for order signals
    if any(signal in url_lower for signal in ORDER_SIGNALS):
        return True

    # Step 3: Check request body
    if request.request_body:
        body_str = str(request.request_body).lower()
        if any(signal in body_str for signal in ORDER_SIGNALS):
            return True

    # Step 4: Check response body (sample first 2KB)
    if request.response_body:
        body_sample = str(request.response_body)[:2000].lower()
        if any(signal in body_sample for signal in ORDER_SIGNALS):
            return True

    return False


def is_order_related_button(text: str, aria_label: str = "", title: str = "") -> Tuple[bool, Optional[str]]:
    """
    Dynamically detect if button is order-related.

    Args:
        text: Button text
        aria_label: Button aria-label
        title: Button title attribute

    Returns:
        Tuple of (is_relevant, inferred_purpose)
    """
    combined_text = f"{text} {aria_label} {title}".lower().strip()

    if not combined_text:
        return False, None

    # Check if should always ignore
    for pattern in ALWAYS_IGNORE_BUTTON_PATTERNS:
        if re.search(pattern, combined_text):
            return False, None

    # Check for order-related purposes
    for purpose, keywords in ORDER_BUTTON_PURPOSES.items():
        if any(kw in combined_text for kw in keywords):
            return True, purpose

    return False, None


def is_login_page(url: str) -> bool:
    """Check if URL is a login/auth page that should be skipped."""
    url_lower = url.lower()
    for pattern in LOGIN_PAGE_PATTERNS:
        if re.search(pattern, url_lower):
            return True
    return False


def detect_third_party_app(url: str) -> Optional[Dict[str, str]]:
    """
    Detect if URL belongs to a known third-party app.

    Returns:
        Dict with app info if detected, None otherwise
    """
    url_lower = url.lower()
    for domain_key, app_info in THIRD_PARTY_APP_DOMAINS.items():
        if domain_key in url_lower:
            return app_info
    return None


async def detect_page_type(page: "Page") -> PageType:
    """
    Detect page type by CONTENT, not URL.
    Works with any app - Shopify, 3rd party, custom.

    Args:
        page: Playwright page object

    Returns:
        PageType enum value
    """
    # First check URL for login pages - skip immediately
    current_url = page.url
    if is_login_page(current_url):
        return PageType.INTERSTITIAL

    # Wait for page to stabilize
    try:
        await page.wait_for_load_state("networkidle", timeout=10000)
    except Exception:
        pass  # Continue even if timeout

    await asyncio.sleep(0.5)  # Extra buffer for JS rendering

    try:
        page_text = await page.inner_text("body")
    except Exception:
        return PageType.OTHER

    page_text_lower = page_text.lower()

    # Detect INTERSTITIAL pages (skip these)
    interstitial_signals = [
        ("loading" in page_text_lower and len(page_text_lower) < 500),
        "please wait" in page_text_lower,
        "redirecting" in page_text_lower,
        ("sign in" in page_text_lower and "password" in page_text_lower),
        "log in to continue" in page_text_lower,
        "something went wrong" in page_text_lower,
        "page not found" in page_text_lower,
        "access denied" in page_text_lower,
        ("no orders" in page_text_lower and "create" in page_text_lower),
        ("get started" in page_text_lower and len(page_text_lower) < 1000),
    ]

    if any(interstitial_signals):
        return PageType.INTERSTITIAL

    # Detect ORDER CONTENT pages
    order_content_signals = [
        "order #", "order id", "#ord-", "order_",
        "fulfillment status", "payment status",
        "shipping address", "billing address",
        "tracking number", "awb",
        "cod", "prepaid", "partially paid",
    ]

    order_signal_count = sum(1 for signal in order_content_signals if signal in page_text_lower)

    if order_signal_count >= 2:
        return PageType.ORDER_CONTENT

    return PageType.OTHER


class BrowserIntelligence:
    """Browser-based intelligence gathering using Playwright."""

    def __init__(self):
        if not PLAYWRIGHT_AVAILABLE:
            raise ImportError("Playwright is not installed. Run: pip install playwright && playwright install")

        self.browser: Optional["Browser"] = None
        self.context: Optional[Any] = None  # Browser context - holds all pages/tabs
        self.page: Optional["Page"] = None
        self.captured_requests: List[NetworkRequest] = []
        self.is_monitoring = False

        # Track visited apps and their findings
        self.visited_apps: Dict[str, Dict[str, Any]] = {}  # app_name -> {buttons, requests, screenshots}
        self.current_app: Optional[str] = None
        self.page_history: List[Dict[str, Any]] = []  # Track page visits

    async def launch(self, headless: bool = True, use_system_chrome: bool = True) -> None:
        """Launch browser with persistent context to save login sessions.

        Args:
            headless: Run in headless mode
            use_system_chrome: Use system Chrome instead of bundled Chromium (recommended)
        """
        import os
        self._playwright = await async_playwright().start()

        # Use persistent context to save cookies/login state between sessions
        user_data_dir = os.path.expanduser("~/.shopify-intel-browser")
        os.makedirs(user_data_dir, exist_ok=True)

        logger.info(f"Launching with persistent context at {user_data_dir}")

        try:
            # Use launch_persistent_context to preserve login sessions
            self.context = await self._playwright.chromium.launch_persistent_context(
                user_data_dir,
                headless=headless,
                channel="chrome",  # Use installed Chrome
                viewport={"width": 1440, "height": 900},
                slow_mo=0,
            )
            self.browser = None  # Persistent context doesn't have separate browser object
        except Exception as e:
            logger.warning(f"Could not use persistent Chrome: {e}")
            # Fallback to regular context
            logger.info("Falling back to non-persistent context")
            self.browser = await self._playwright.chromium.launch(headless=headless)
            self.context = await self.browser.new_context(
                viewport={"width": 1440, "height": 900},
            )

        # Get or create page
        if self.context.pages:
            self.page = self.context.pages[0]
        else:
            self.page = await self.context.new_page()

    async def close(self) -> None:
        """Close browser."""
        if self.context:
            await self.context.close()
        if self.browser:
            await self.browser.close()
        if hasattr(self, "_playwright"):
            await self._playwright.stop()

    async def login_to_shopify_admin(
        self, store_url: str, email: str, password: str
    ) -> bool:
        """
        Log in to Shopify admin.

        Args:
            store_url: Store URL (e.g., "mystore.myshopify.com")
            email: Admin email
            password: Admin password

        Returns:
            True if login successful
        """
        if not self.page:
            await self.launch(headless=False)

        admin_url = f"https://{store_url}/admin"
        await self.page.goto(admin_url)

        # Wait for login form or dashboard
        try:
            # Check if already logged in
            await self.page.wait_for_selector("[data-polaris-topbar]", timeout=5000)
            logger.info("Already logged in to Shopify admin")
            return True
        except Exception:
            pass

        try:
            # Fill login form
            await self.page.fill('input[name="account[email]"]', email)
            await self.page.click('button[type="submit"]')

            # Wait for password field
            await self.page.wait_for_selector('input[name="account[password]"]', timeout=10000)
            await self.page.fill('input[name="account[password]"]', password)
            await self.page.click('button[type="submit"]')

            # Wait for dashboard
            await self.page.wait_for_selector("[data-polaris-topbar]", timeout=30000)
            logger.info("Successfully logged in to Shopify admin")
            return True
        except Exception as e:
            logger.error(f"Login failed: {e}")
            return False

    async def navigate_to_orders(self) -> bool:
        """Navigate to orders page."""
        if not self.page:
            return False

        try:
            await self.page.goto(f"{self.page.url.split('/admin')[0]}/admin/orders")
            await self.page.wait_for_load_state("networkidle")
            return True
        except Exception as e:
            logger.error(f"Failed to navigate to orders: {e}")
            return False

    async def navigate_to_app_dashboard(self, app_name: str) -> bool:
        """Navigate to a third-party app's dashboard."""
        if not self.page:
            return False

        try:
            # Try to find app in sidebar or apps menu
            await self.page.goto(f"{self.page.url.split('/admin')[0]}/admin/apps")
            await self.page.wait_for_load_state("networkidle")

            # Look for app link
            app_link = await self.page.query_selector(f'a:has-text("{app_name}")')
            if app_link:
                await app_link.click()
                await self.page.wait_for_load_state("networkidle")
                return True

            logger.warning(f"App '{app_name}' not found in apps list")
            return False
        except Exception as e:
            logger.error(f"Failed to navigate to app: {e}")
            return False

    def _handle_request(self, request: "Request") -> None:
        """Handle captured request during monitoring."""
        if not self.is_monitoring:
            return

        try:
            url = request.url

            # Skip login/auth page requests entirely
            if is_login_page(url):
                return

            # Skip infrastructure noise
            url_lower = url.lower()
            for pattern in ALWAYS_IGNORE_URL_PATTERNS:
                if re.search(pattern, url_lower):
                    return

            net_request = NetworkRequest(
                url=url,
                method=request.method,
                request_headers=dict(request.headers),
                request_body=request.post_data,
                timestamp=datetime.now(),
            )

            # Check if this belongs to a third-party app
            app_info = detect_third_party_app(url)
            if app_info:
                net_request.triggered_by = app_info["name"]
                # Track request under the app
                app_name = app_info["name"]
                if app_name not in self.visited_apps:
                    self.visited_apps[app_name] = {
                        "category": app_info["category"],
                        "requests": [],
                        "buttons": [],
                        "pages_visited": [],
                    }
                self.visited_apps[app_name]["requests"].append(net_request)

            self.captured_requests.append(net_request)
        except Exception as e:
            logger.debug(f"Error capturing request: {e}")

    def _handle_response(self, response: "Response") -> None:
        """Handle captured response during monitoring."""
        if not self.is_monitoring:
            return

        try:
            # Find matching request and update with response
            for req in reversed(self.captured_requests):
                if req.url == response.url and req.response_status == 0:
                    req.response_status = response.status
                    break
        except Exception as e:
            logger.debug(f"Error capturing response: {e}")

    async def start_passive_monitoring(self) -> None:
        """Begin capturing all network requests."""
        if not self.page:
            return

        self.captured_requests = []
        self.is_monitoring = True

        self.page.on("request", self._handle_request)
        self.page.on("response", self._handle_response)

        logger.info("Started passive network monitoring")

    async def stop_passive_monitoring(self) -> List[NetworkRequest]:
        """Stop monitoring and return captured requests."""
        self.is_monitoring = False

        if self.page:
            self.page.remove_listener("request", self._handle_request)
            self.page.remove_listener("response", self._handle_response)

        logger.info(f"Stopped monitoring. Captured {len(self.captured_requests)} requests")
        return self.captured_requests

    def get_passive_network_log(self) -> List[NetworkRequest]:
        """Get all requests captured during passive monitoring."""
        return self.captured_requests

    async def detect_background_syncs(self) -> List[Dict[str, Any]]:
        """Identify background API calls (polling, webhooks, syncs)."""
        # Filter captured requests for background-type patterns
        syncs = []
        url_counts: Dict[str, int] = {}

        for req in self.captured_requests:
            # Count occurrences of each URL pattern
            base_url = re.sub(r"/\d+", "/{id}", req.url)
            url_counts[base_url] = url_counts.get(base_url, 0) + 1

        # Requests that occur multiple times are likely polling
        for url, count in url_counts.items():
            if count >= 3:
                syncs.append({
                    "url_pattern": url,
                    "count": count,
                    "likely_type": "polling" if count > 5 else "sync",
                })

        return syncs

    async def scan_action_buttons(self) -> List[ActionButton]:
        """Find all actionable buttons on current page."""
        if not self.page:
            return []

        buttons = []

        # Query for various button-like elements
        selectors = [
            "button",
            "a[role='button']",
            "[onclick]",
            "[data-action]",
            ".Polaris-Button",
            "[type='submit']",
        ]

        for selector in selectors:
            try:
                elements = await self.page.query_selector_all(selector)

                for element in elements:
                    try:
                        text = (await element.inner_text()).strip()
                        aria_label = await element.get_attribute("aria-label") or ""
                        title = await element.get_attribute("title") or ""

                        is_relevant, purpose = is_order_related_button(text, aria_label, title)

                        if is_relevant and purpose:
                            # Get a unique selector for this element
                            element_id = await element.get_attribute("id")
                            if element_id:
                                sel = f"#{element_id}"
                            else:
                                sel = f"{selector}:has-text('{text[:20]}')"

                            buttons.append(ActionButton(
                                selector=sel,
                                text=text[:100],
                                likely_purpose=purpose,
                                aria_label=aria_label,
                                title=title,
                            ))
                    except Exception:
                        continue
            except Exception:
                continue

        # Deduplicate by text
        seen_texts = set()
        unique_buttons = []
        for btn in buttons:
            if btn.text not in seen_texts:
                seen_texts.add(btn.text)
                unique_buttons.append(btn)

        return unique_buttons

    def categorize_buttons(self, buttons: List[ActionButton]) -> Dict[str, List[ActionButton]]:
        """Group buttons by likely purpose."""
        categorized: Dict[str, List[ActionButton]] = {}

        for button in buttons:
            purpose = button.likely_purpose
            if purpose not in categorized:
                categorized[purpose] = []
            categorized[purpose].append(button)

        return categorized

    async def screenshot_with_annotations(
        self, output_path: str, highlight_buttons: bool = True
    ) -> str:
        """Take a screenshot with detected buttons highlighted."""
        if not self.page:
            return ""

        if highlight_buttons:
            # Add highlight styling to order-related buttons
            buttons = await self.scan_action_buttons()
            for btn in buttons:
                try:
                    await self.page.evaluate(f"""
                        const el = document.querySelector('{btn.selector}');
                        if (el) {{
                            el.style.outline = '3px solid red';
                            el.style.outlineOffset = '2px';
                        }}
                    """)
                except Exception:
                    pass

        await self.page.screenshot(path=output_path, full_page=False)
        return output_path

    async def capture_action_flow(self, button: ActionButton) -> ActionFlow:
        """Click a button and capture all resulting API calls."""
        if not self.page:
            return ActionFlow(
                action_name=button.text,
                button_selector=button.selector,
                button_text=button.text,
            )

        # Start capturing
        pre_capture_count = len(self.captured_requests)

        try:
            # Click the button
            await self.page.click(button.selector)
            await asyncio.sleep(2)  # Wait for API calls
            await self.page.wait_for_load_state("networkidle", timeout=5000)
        except Exception as e:
            logger.warning(f"Error during button click: {e}")

        # Get new requests triggered by click
        new_requests = self.captured_requests[pre_capture_count:]
        order_requests = [r for r in new_requests if is_order_related_request(r)]

        return ActionFlow(
            action_name=button.text,
            button_selector=button.selector,
            button_text=button.text,
            api_calls_triggered=order_requests,
        )

    def get_third_party_api_calls(self) -> List[ThirdPartyAPICall]:
        """Filter captured requests to external (non-Shopify) endpoints."""
        third_party = []

        for req in self.captured_requests:
            if not is_order_related_request(req):
                continue

            parsed = urlparse(req.url)
            domain = parsed.netloc.lower()

            # Skip Shopify domains
            if "shopify" in domain or "myshopify" in domain:
                continue

            # Infer app name from domain
            app_name = "Unknown"
            if "shiprocket" in domain:
                app_name = "Shiprocket"
            elif "unicommerce" in domain:
                app_name = "Unicommerce"
            elif "delhivery" in domain:
                app_name = "Delhivery"
            elif "exotel" in domain:
                app_name = "Exotel"
            elif "ozonetel" in domain:
                app_name = "Ozonetel"
            elif "knowlarity" in domain:
                app_name = "Knowlarity"
            elif "twilio" in domain:
                app_name = "Twilio"

            # Infer purpose
            purpose = "unknown"
            url_lower = req.url.lower()
            if "shipment" in url_lower or "dispatch" in url_lower:
                purpose = "create_shipment"
            elif "track" in url_lower:
                purpose = "tracking"
            elif "call" in url_lower or "ivr" in url_lower:
                purpose = "ivr_call"
            elif "verify" in url_lower or "address" in url_lower:
                purpose = "address_verification"

            third_party.append(ThirdPartyAPICall(
                app_name=app_name,
                endpoint=req.url,
                purpose=purpose,
                data_sent={},
            ))

        return third_party

    async def generate_qa_context(self) -> BrowserQAContext:
        """Package browser findings for Q&A agent."""
        buttons = await self.scan_action_buttons()
        third_party = self.get_third_party_api_calls()

        # Extract unique third-party services
        services = list(set(call.app_name for call in third_party if call.app_name != "Unknown"))

        # Generate suggested questions based on findings
        suggested = []
        if any(btn.likely_purpose == "confirmation" for btn in buttons):
            suggested.append("How do you confirm orders before shipping?")
        if len([btn for btn in buttons if btn.likely_purpose == "fulfillment"]) > 1:
            suggested.append("How do you choose between different shipping options?")
        if any(btn.likely_purpose == "risk" for btn in buttons):
            suggested.append("How do you handle orders flagged as risky?")
        if any(call.purpose == "ivr_call" for call in third_party):
            suggested.append("How do you handle failed IVR calls?")

        # Create summary for LLM
        summary = self._create_summary_for_llm(buttons, third_party)

        return BrowserQAContext(
            detected_buttons=buttons,
            passive_network_calls=self.captured_requests,
            third_party_services_detected=services,
            suggested_questions=suggested,
            screenshots=[],
            summary_for_llm=summary,
        )

    def _create_summary_for_llm(
        self, buttons: List[ActionButton], third_party: List[ThirdPartyAPICall]
    ) -> BrowserSummaryForLLM:
        """Create minimal summary for LLM analysis."""
        # Dedupe and summarize external services
        services_seen = {}
        for call in third_party:
            domain = urlparse(call.endpoint).netloc
            if domain not in services_seen:
                services_seen[domain] = call.purpose

        external_services = [
            {"domain": domain, "purpose": purpose}
            for domain, purpose in services_seen.items()
        ]

        # Summarize buttons
        action_buttons = [
            {"text": btn.text[:50], "purpose": btn.likely_purpose}
            for btn in buttons
        ]

        # Detect high-level patterns
        patterns = []

        # IVR detection
        ivr_domains = ["exotel", "ozonetel", "knowlarity", "twilio"]
        if any(d in str(external_services).lower() for d in ivr_domains):
            patterns.append("ivr_confirmation_service_detected")

        # Multiple fulfillment options
        fulfillment_buttons = [b for b in buttons if b.likely_purpose == "fulfillment"]
        if len(fulfillment_buttons) > 1:
            patterns.append("multiple_fulfillment_options_available")

        # Risk management
        if any(b.likely_purpose == "risk" for b in buttons):
            patterns.append("risk_management_ui_present")

        # Address update capability
        if any(b.likely_purpose == "address" for b in buttons):
            patterns.append("address_update_ui_present")

        return BrowserSummaryForLLM(
            external_services_detected=external_services[:10],
            action_buttons_found=action_buttons[:15],
            patterns_detected=patterns[:10],
        )

    async def should_capture_on_current_page(self) -> bool:
        """Decide whether to capture data on current page."""
        if not self.page:
            return False

        # Skip login pages entirely
        if is_login_page(self.page.url):
            logger.debug("Skipping login page")
            return False

        page_type = await detect_page_type(self.page)

        if page_type == PageType.INTERSTITIAL:
            logger.debug("Skipping interstitial page")
            return False

        if page_type == PageType.ORDER_CONTENT:
            logger.info("Order content detected, capturing...")
            return True

        # For OTHER pages, check for recent order-related requests
        recent = self.captured_requests[-20:] if self.captured_requests else []
        order_requests = [r for r in recent if is_order_related_request(r)]

        if order_requests:
            logger.info(f"Order API calls detected ({len(order_requests)}), capturing...")
            return True

        return False

    async def track_current_page(self) -> Optional[Dict[str, Any]]:
        """
        Track the current page and detect if it's a third-party app.

        Returns:
            Dict with page info if relevant, None if login/skip page
        """
        if not self.page:
            return None

        current_url = self.page.url

        # Skip login pages
        if is_login_page(current_url):
            return None

        # Check if this is a third-party app
        app_info = detect_third_party_app(current_url)

        page_info = {
            "url": current_url,
            "timestamp": datetime.now(),
            "app": app_info,
            "is_shopify_admin": "admin.shopify.com" in current_url or "myshopify.com/admin" in current_url,
        }

        # Track app visit
        if app_info:
            app_name = app_info["name"]
            if app_name not in self.visited_apps:
                self.visited_apps[app_name] = {
                    "category": app_info["category"],
                    "requests": [],
                    "buttons": [],
                    "pages_visited": [],
                }
            self.visited_apps[app_name]["pages_visited"].append(current_url)
            self.current_app = app_name
            logger.info(f"Detected third-party app: {app_name} ({app_info['category']})")
        else:
            self.current_app = None

        self.page_history.append(page_info)
        return page_info

    async def scan_app_buttons(self) -> List[ActionButton]:
        """
        Scan for buttons on the current page, especially for third-party apps.
        More permissive than order-only button scanning.
        """
        if not self.page:
            return []

        buttons = []
        app_info = detect_third_party_app(self.page.url)

        # For third-party apps, capture more button types
        selectors = [
            "button",
            "a[role='button']",
            "[onclick]",
            "[data-action]",
            ".btn", ".button",
            "[type='submit']",
            "a.action", "a.primary",
        ]

        for selector in selectors:
            try:
                elements = await self.page.query_selector_all(selector)

                for element in elements:
                    try:
                        text = (await element.inner_text()).strip()
                        if not text or len(text) > 100:
                            continue

                        aria_label = await element.get_attribute("aria-label") or ""
                        title = await element.get_attribute("title") or ""

                        # For third-party apps, be more permissive
                        if app_info:
                            # Skip only navigation/generic buttons
                            skip_patterns = [r"^(home|back|menu|close|×|x|ok|cancel)$", r"^\d+$"]
                            should_skip = any(re.search(p, text.lower()) for p in skip_patterns)
                            if should_skip:
                                continue

                            # Infer purpose from text
                            purpose = self._infer_button_purpose(text, app_info["category"])

                            buttons.append(ActionButton(
                                selector=f"{selector}:has-text('{text[:20]}')",
                                text=text[:100],
                                likely_purpose=purpose,
                                aria_label=aria_label,
                                title=title,
                                associated_app=app_info["name"],
                            ))
                        else:
                            # For non-app pages, use standard order-related detection
                            is_relevant, purpose = is_order_related_button(text, aria_label, title)
                            if is_relevant and purpose:
                                buttons.append(ActionButton(
                                    selector=f"{selector}:has-text('{text[:20]}')",
                                    text=text[:100],
                                    likely_purpose=purpose,
                                    aria_label=aria_label,
                                    title=title,
                                ))
                    except Exception:
                        continue
            except Exception:
                continue

        # Deduplicate
        seen_texts = set()
        unique_buttons = []
        for btn in buttons:
            if btn.text not in seen_texts:
                seen_texts.add(btn.text)
                unique_buttons.append(btn)

        # Store buttons under current app
        if self.current_app and self.current_app in self.visited_apps:
            self.visited_apps[self.current_app]["buttons"].extend(unique_buttons)

        return unique_buttons

    def _infer_button_purpose(self, text: str, app_category: str) -> str:
        """Infer button purpose based on text and app category."""
        text_lower = text.lower()

        # Fulfillment app buttons
        if app_category == "fulfillment":
            if any(w in text_lower for w in ["ship", "dispatch", "create shipment", "manifest"]):
                return "create_shipment"
            if any(w in text_lower for w in ["print", "label", "awb"]):
                return "print_label"
            if any(w in text_lower for w in ["track", "status"]):
                return "tracking"
            if any(w in text_lower for w in ["sync", "import", "fetch"]):
                return "sync_orders"
            if any(w in text_lower for w in ["cancel", "rto", "return"]):
                return "cancel_return"
            if any(w in text_lower for w in ["pickup", "schedule"]):
                return "schedule_pickup"

        # IVR app buttons
        if app_category == "ivr":
            if any(w in text_lower for w in ["call", "dial", "initiate"]):
                return "make_call"
            if any(w in text_lower for w in ["confirm", "verify"]):
                return "confirm_order"

        # Communication app buttons
        if app_category == "communication":
            if any(w in text_lower for w in ["send", "message", "whatsapp", "sms"]):
                return "send_message"
            if any(w in text_lower for w in ["template", "broadcast"]):
                return "broadcast"

        # Generic actions
        if any(w in text_lower for w in ["save", "update", "submit"]):
            return "save_action"
        if any(w in text_lower for w in ["export", "download"]):
            return "export"
        if any(w in text_lower for w in ["filter", "search"]):
            return "filter_search"

        return "app_action"

    def get_visited_apps_summary(self) -> Dict[str, Any]:
        """Get a summary of all visited third-party apps and their findings."""
        summary = {}

        for app_name, app_data in self.visited_apps.items():
            # Deduplicate buttons by text
            unique_buttons = {}
            for btn in app_data.get("buttons", []):
                if btn.text not in unique_buttons:
                    unique_buttons[btn.text] = btn

            # Count request types
            request_types = {}
            for req in app_data.get("requests", []):
                method = req.method
                request_types[method] = request_types.get(method, 0) + 1

            summary[app_name] = {
                "category": app_data.get("category", "unknown"),
                "pages_visited": len(set(app_data.get("pages_visited", []))),
                "total_requests": len(app_data.get("requests", [])),
                "request_methods": request_types,
                "buttons_found": [
                    {"text": btn.text, "purpose": btn.likely_purpose}
                    for btn in unique_buttons.values()
                ][:15],  # Limit to 15
            }

        return summary
