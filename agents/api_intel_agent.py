"""API Intelligence Agent - Gathers order intelligence via Shopify API."""

import logging
from datetime import datetime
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

from config import ANTHROPIC_API_KEY, SHOPIFY_ACCESS_TOKEN, SHOPIFY_STORE_URL
from models.schemas import (
    DiversityReport,
    InstalledApp,
    IntelReport,
    LLMInferredInsight,
    OrderMetadata,
    OrderPattern,
)
from tools.analysis_tools import AnalysisTools
from tools.shopify_api import (
    ShopifyAPIClient,
    analyze_order_diversity,
    analyze_order_fulfillment_patterns,
    bucket_orders_by_payment_type,
    collect_app_signals_from_orders,
    fetch_events_for_orders,
    fetch_installed_apps_raw,
    fetch_orders_full,
    fetch_orders_metadata,
    find_orders_with_rare_tags,
    find_unique_order_patterns,
    get_diversity_summary,
    select_diverse_orders,
    select_orders_by_unique_patterns,
)

logger = logging.getLogger(__name__)


class APIIntelAgent:
    """Agent for gathering order intelligence via Shopify API."""

    def __init__(
        self,
        store_url: Optional[str] = None,
        access_token: Optional[str] = None,
        api_key: Optional[str] = None,
    ):
        self.store_url = store_url or SHOPIFY_STORE_URL
        self.access_token = access_token or SHOPIFY_ACCESS_TOKEN
        self.api_key = api_key or ANTHROPIC_API_KEY

        self.client = ShopifyAPIClient(self.store_url, self.access_token)
        self.analysis_tools = AnalysisTools(self.api_key)

        # State
        self.orders_metadata: List[OrderMetadata] = []
        self.diversity_report: Optional[DiversityReport] = None
        self.full_orders: Dict[str, List[Dict[str, Any]]] = {}
        self.installed_apps: List[InstalledApp] = []
        self.insights: List[LLMInferredInsight] = []
        self.fulfillment_patterns: Dict[str, Any] = {}

    def run(self, days: int = 7) -> IntelReport:
        """
        Run the full API intelligence gathering process.

        Args:
            days: Number of days of orders to analyze

        Returns:
            IntelReport with all gathered intelligence
        """
        logger.info(f"Starting API intelligence gathering for {self.store_url}")

        # Step 1: Fetch FULFILLED orders metadata (for meaningful workflow analysis)
        logger.info("Fetching fulfilled orders metadata...")
        self.orders_metadata = fetch_orders_metadata(self.client, days=days, fulfilled_only=True)
        logger.info(f"Fetched {len(self.orders_metadata)} fulfilled orders")

        # Step 2: Fetch events for a larger sample to discover unique patterns
        logger.info("Fetching events for orders to discover unique patterns...")
        sample_order_ids = [o.id for o in self.orders_metadata[:100]]  # Sample up to 100 orders
        events_by_order = fetch_events_for_orders(self.client, sample_order_ids, max_orders=100)

        # Step 3: Find unique order patterns based on event authors + tags
        logger.info("Finding unique order patterns...")
        patterns = find_unique_order_patterns(self.orders_metadata[:100], events_by_order)
        logger.info(f"Found {len(patterns)} unique patterns")

        # Step 4: Select representative orders from each unique pattern
        unique_order_ids = select_orders_by_unique_patterns(patterns, orders_per_pattern=2)

        # Step 4b: Also include orders with rare tags (important for capturing uncommon app interactions)
        rare_tag_order_ids = find_orders_with_rare_tags(self.orders_metadata, tag_threshold=5)
        # Add rare tag orders if not already included
        for order_id in rare_tag_order_ids:
            if order_id not in unique_order_ids:
                unique_order_ids.append(order_id)
        logger.info(f"Total unique orders to fetch: {len(unique_order_ids)}")

        # Also analyze diversity for the report
        self.diversity_report = analyze_order_diversity(self.orders_metadata)
        diversity_summary = get_diversity_summary(self.orders_metadata)
        logger.info(f"Diversity summary: {diversity_summary['buckets']}")

        # Step 5: Fetch full details for unique pattern orders
        logger.info(f"Fetching full details for {len(unique_order_ids)} unique pattern orders...")
        self._fetch_orders_by_pattern(unique_order_ids)

        # Step 6: Analyze fulfillment patterns (who fulfilled, how, timing)
        logger.info("Analyzing fulfillment patterns...")
        self._analyze_fulfillment_patterns()

        # Step 7: Detect installed apps using LLM (from order data signals)
        logger.info("Detecting installed apps from order data...")

        # Collect all orders for analysis
        all_orders = []
        for orders in self.full_orders.values():
            all_orders.extend(orders)

        if all_orders:
            # Collect signals from order data
            app_signals = collect_app_signals_from_orders(all_orders)
            logger.info(f"Collected signals: {len(app_signals.get('event_authors', {}))} event authors, "
                       f"{len(app_signals.get('unique_tags', {}))} tags, "
                       f"{len(app_signals.get('note_attribute_keys', {}))} note attributes")

            # Use LLM to detect apps from signals
            detected_apps = self.analysis_tools.detect_apps_with_llm(app_signals)

            # Convert to InstalledApp objects
            for app_data in detected_apps:
                self.installed_apps.append(InstalledApp(
                    name=app_data.get("name", "Unknown"),
                    category=app_data.get("category"),
                    detected_tags=app_data.get("actions", []),
                ))

        # Also try API-based detection (fallback/supplement)
        api_apps = fetch_installed_apps_raw(self.client)
        existing_names = {app.name.lower() for app in self.installed_apps}
        for app in api_apps:
            if app.name.lower() not in existing_names:
                self.installed_apps.append(app)
                existing_names.add(app.name.lower())

        logger.info(f"Total apps found: {len(self.installed_apps)}")

        # Step 6: Run LLM analysis (now includes fulfillment attribution data)
        logger.info("Running LLM analysis on order data...")
        self.insights = self.analysis_tools.analyze_orders_with_llm(
            self.full_orders,
            [app.model_dump() for app in self.installed_apps],
        )
        logger.info(f"Generated {len(self.insights)} insights")

        # Step 7: Build report
        return self._build_report()

    def _fetch_orders_by_pattern(self, order_ids: List[str]) -> None:
        """
        Fetch full details for orders selected by unique patterns.

        Categorizes orders into prepaid/cod/partial_paid buckets.
        """
        if not order_ids:
            return

        # Create a lookup for order metadata
        metadata_lookup = {o.id: o for o in self.orders_metadata}

        # Fetch all orders
        all_fetched = fetch_orders_full(self.client, order_ids)

        # Categorize into buckets based on financial status
        for order in all_fetched:
            order_id = str(order.get("id"))
            meta = metadata_lookup.get(order_id)

            if meta:
                if meta.financial_status == "paid":
                    if "prepaid" not in self.full_orders:
                        self.full_orders["prepaid"] = []
                    self.full_orders["prepaid"].append(order)
                elif meta.financial_status in ("pending", "authorized"):
                    if "cod" not in self.full_orders:
                        self.full_orders["cod"] = []
                    self.full_orders["cod"].append(order)
                elif meta.financial_status in ("partially_paid", "partially_refunded"):
                    if "partial_paid" not in self.full_orders:
                        self.full_orders["partial_paid"] = []
                    self.full_orders["partial_paid"].append(order)
            else:
                # Fallback: check order directly
                fin_status = order.get("financial_status", "")
                if fin_status == "paid":
                    if "prepaid" not in self.full_orders:
                        self.full_orders["prepaid"] = []
                    self.full_orders["prepaid"].append(order)
                else:
                    if "cod" not in self.full_orders:
                        self.full_orders["cod"] = []
                    self.full_orders["cod"].append(order)

        logger.info(f"Fetched orders: prepaid={len(self.full_orders.get('prepaid', []))}, "
                   f"cod={len(self.full_orders.get('cod', []))}, "
                   f"partial_paid={len(self.full_orders.get('partial_paid', []))}")

    def _fetch_diverse_order_details(self) -> None:
        """Fetch full details for diverse order samples (legacy method)."""
        if not self.diversity_report:
            return

        buckets = bucket_orders_by_payment_type(self.orders_metadata)

        # Fetch prepaid orders
        prepaid_ids = self.diversity_report.recommended_prepaid_ids
        if prepaid_ids:
            logger.info(f"Fetching {len(prepaid_ids)} diverse prepaid orders")
            self.full_orders["prepaid"] = fetch_orders_full(self.client, prepaid_ids)

        # Fetch COD orders
        cod_ids = self.diversity_report.recommended_cod_ids
        if cod_ids:
            logger.info(f"Fetching {len(cod_ids)} diverse COD orders")
            self.full_orders["cod"] = fetch_orders_full(self.client, cod_ids)

        # Fetch partial paid orders
        partial_ids = self.diversity_report.recommended_partial_paid_ids
        if partial_ids:
            logger.info(f"Fetching {len(partial_ids)} diverse partial paid orders")
            self.full_orders["partial_paid"] = fetch_orders_full(self.client, partial_ids)

    def _analyze_fulfillment_patterns(self) -> None:
        """Analyze fulfillment patterns across all fetched orders."""
        all_orders = []
        for order_type, orders in self.full_orders.items():
            all_orders.extend(orders)

        if not all_orders:
            return

        self.fulfillment_patterns = analyze_order_fulfillment_patterns(all_orders)

        # Log key findings
        summary = self.fulfillment_patterns.get("fulfillment_attribution_summary", {})
        if summary.get("staff_members"):
            logger.info(f"Fulfillment staff detected: {summary['staff_members']}")
        if summary.get("apps_used"):
            logger.info(f"Fulfillment apps detected: {summary['apps_used']}")
        if summary.get("carriers"):
            logger.info(f"Carriers detected: {summary['carriers']}")
        if self.fulfillment_patterns.get("avg_time_to_fulfillment_hours"):
            logger.info(f"Avg time to fulfillment: {self.fulfillment_patterns['avg_time_to_fulfillment_hours']:.1f} hours")

    def _build_report(self) -> IntelReport:
        """Build the final intel report."""
        buckets = bucket_orders_by_payment_type(self.orders_metadata)

        # Build patterns for each order type
        prepaid_patterns = self._build_order_pattern("prepaid", buckets["prepaid"])
        cod_patterns = self._build_order_pattern("cod", buckets["cod"])
        partial_paid_patterns = self._build_order_pattern("partial_paid", buckets["partial_paid"])

        # Extract detected workflows from insights
        detected_workflows = []
        for insight in self.insights:
            if insight.insight_type == "workflow_step":
                detected_workflows.append(insight.description)

        # Generate questions based on insights
        questions = self._generate_questions_from_insights()

        return IntelReport(
            store_url=self.store_url,
            collected_at=datetime.now(),
            total_orders_analyzed=len(self.orders_metadata),
            prepaid_patterns=prepaid_patterns,
            cod_patterns=cod_patterns,
            partial_paid_patterns=partial_paid_patterns,
            installed_apps=self.installed_apps,
            detected_workflows=detected_workflows,
            llm_insights=self.insights,
            questions_for_merchant=questions,
            diversity_report=self.diversity_report,
            raw_orders_sample=self.full_orders,
            fulfillment_patterns=self.fulfillment_patterns,
        )

    def _build_order_pattern(
        self, payment_type: str, orders: List[OrderMetadata]
    ) -> Optional[OrderPattern]:
        """Build order pattern from metadata."""
        if not orders:
            return None

        # Collect all tags
        all_tags: Dict[str, int] = {}
        for order in orders:
            for tag in order.tags:
                all_tags[tag] = all_tags.get(tag, 0) + 1

        # Get common tags (appearing in >20% of orders)
        threshold = len(orders) * 0.2
        common_tags = [tag for tag, count in all_tags.items() if count >= threshold]

        # Calculate average fulfillment time
        fulfillment_times = []
        for order in orders:
            if order.fulfilled_at and order.created_at:
                delta = order.fulfilled_at - order.created_at
                fulfillment_times.append(delta.total_seconds() / 3600)

        avg_time = sum(fulfillment_times) / len(fulfillment_times) if fulfillment_times else None

        # Check for address modifications
        has_address_mods = any("address" in tag.lower() for tag in all_tags.keys())

        # Collect note attribute keys
        all_note_keys = set()
        for order in orders:
            all_note_keys.update(order.note_attribute_keys)

        return OrderPattern(
            payment_type=payment_type,
            common_tags=common_tags[:10],
            avg_fulfillment_time_hours=avg_time,
            has_address_modifications=has_address_mods,
            note_attribute_keys=list(all_note_keys)[:10],
            sample_order_count=len(orders),
        )

    def _generate_questions_from_insights(self) -> List[str]:
        """Generate questions based on LLM insights."""
        questions = []

        for insight in self.insights:
            if insight.confidence < 0.7:
                # Low confidence insights need clarification
                if "cod" in insight.description.lower():
                    questions.append("How do you confirm COD orders before shipping?")
                elif "address" in insight.description.lower():
                    questions.append("How are addresses updated after order placement?")
                elif "fulfillment" in insight.description.lower():
                    questions.append("What triggers order fulfillment in your workflow?")

        # Deduplicate
        return list(dict.fromkeys(questions))[:5]


# Tool functions for Strands Agent integration
@tool
def gather_api_intelligence(
    store_url: str,
    access_token: str,
    days: int = 7,
) -> Dict[str, Any]:
    """
    Gather order intelligence via Shopify API.

    Args:
        store_url: Shopify store URL
        access_token: API access token
        days: Days of history to analyze

    Returns:
        Intelligence report as dictionary
    """
    agent = APIIntelAgent(store_url=store_url, access_token=access_token)
    report = agent.run(days=days)
    return report.model_dump()


@tool
def fetch_order_diversity_summary(
    store_url: str,
    access_token: str,
    days: int = 7,
) -> Dict[str, Any]:
    """
    Fetch a summary of order diversity.

    Args:
        store_url: Shopify store URL
        access_token: API access token
        days: Days of history to analyze

    Returns:
        Diversity summary
    """
    client = ShopifyAPIClient(store_url, access_token)
    metadata = fetch_orders_metadata(client, days=days)
    return get_diversity_summary(metadata)


@tool
def get_installed_apps(
    store_url: str,
    access_token: str,
) -> List[Dict[str, Any]]:
    """
    Get list of installed Shopify apps.

    Args:
        store_url: Shopify store URL
        access_token: API access token

    Returns:
        List of installed apps
    """
    client = ShopifyAPIClient(store_url, access_token)
    apps = fetch_installed_apps_raw(client)
    return [app.model_dump() for app in apps]


def create_api_intel_agent() -> Agent:
    """Create a Strands Agent for API intelligence gathering."""
    system_prompt = """You are an API Intelligence Agent for analyzing Shopify order data.

Your role is to:
1. Gather order data via the Shopify API
2. Analyze patterns in prepaid, COD, and partial paid orders
3. Identify installed apps and correlate them with order tags
4. Detect workflow patterns without using hardcoded rules

Use your tools to:
- gather_api_intelligence: Run the full intelligence gathering process
- fetch_order_diversity_summary: Get a quick overview of order diversity
- get_installed_apps: List installed apps

Always provide insights with confidence levels and evidence from the data.
Focus on understanding HOW the merchant processes different order types."""

    return Agent(
        name="api_intel_agent",
        system_prompt=system_prompt,
        tools=[
            gather_api_intelligence,
            fetch_order_diversity_summary,
            get_installed_apps,
        ],
    )
