"""Shopify API client and tools for order intelligence gathering."""

import logging
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import httpx

from models.schemas import (
    DiversityReport,
    FulfillmentSource,
    InstalledApp,
    OrderMetadata,
)

logger = logging.getLogger(__name__)


class ShopifyAPIClient:
    """Client for Shopify REST and GraphQL Admin API."""

    def __init__(self, store_url: str, access_token: str):
        """
        Initialize Shopify API client.

        Args:
            store_url: Shopify store URL (e.g., "mystore.myshopify.com")
            access_token: Shopify Admin API access token
        """
        self.store_url = store_url.rstrip("/")
        if not self.store_url.startswith("https://"):
            self.store_url = f"https://{self.store_url}"

        self.access_token = access_token
        self.api_version = "2024-01"
        self.base_url = f"{self.store_url}/admin/api/{self.api_version}"
        self.graphql_url = f"{self.store_url}/admin/api/{self.api_version}/graphql.json"

        self.headers = {
            "X-Shopify-Access-Token": access_token,
            "Content-Type": "application/json",
        }

    def _make_request(
        self, method: str, endpoint: str, params: Optional[Dict] = None, data: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """Make an API request to Shopify REST API."""
        url = f"{self.base_url}/{endpoint}"

        with httpx.Client(timeout=30.0) as client:
            response = client.request(
                method=method, url=url, headers=self.headers, params=params, json=data
            )
            response.raise_for_status()
            return response.json()

    def _make_graphql_request(self, query: str, variables: Optional[Dict] = None) -> Dict[str, Any]:
        """Make a GraphQL request to Shopify."""
        payload = {"query": query}
        if variables:
            payload["variables"] = variables

        with httpx.Client(timeout=30.0) as client:
            response = client.post(
                self.graphql_url,
                headers=self.headers,
                json=payload,
            )
            response.raise_for_status()
            result = response.json()

            # Check for GraphQL errors
            if "errors" in result:
                logger.error(f"GraphQL errors: {result['errors']}")

            return result

    def get_orders(
        self,
        status: str = "any",
        financial_status: Optional[str] = None,
        fulfillment_status: Optional[str] = None,
        created_at_min: Optional[datetime] = None,
        created_at_max: Optional[datetime] = None,
        limit: int = 250,
        fields: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Fetch orders from Shopify.

        Args:
            status: Order status filter ("any", "open", "closed", "cancelled")
            financial_status: Payment status filter
            fulfillment_status: Fulfillment status filter
            created_at_min: Minimum creation date
            created_at_max: Maximum creation date
            limit: Maximum orders to fetch per request
            fields: Specific fields to return

        Returns:
            List of order dictionaries
        """
        params = {"status": status, "limit": min(limit, 250)}

        if financial_status:
            params["financial_status"] = financial_status
        if fulfillment_status:
            params["fulfillment_status"] = fulfillment_status
        if created_at_min:
            params["created_at_min"] = created_at_min.isoformat()
        if created_at_max:
            params["created_at_max"] = created_at_max.isoformat()
        if fields:
            params["fields"] = ",".join(fields)

        all_orders = []
        page_info = None

        while True:
            if page_info:
                params = {"page_info": page_info, "limit": 250}

            response = self._make_request("GET", "orders.json", params=params)
            orders = response.get("orders", [])
            all_orders.extend(orders)

            # Check for pagination
            # Shopify uses Link header for cursor-based pagination
            if len(orders) < 250:
                break

            # For simplicity, we'll limit to first page in this implementation
            # Full pagination would require parsing Link headers
            break

        return all_orders

    def get_order(self, order_id: str) -> Dict[str, Any]:
        """Fetch a single order by ID."""
        response = self._make_request("GET", f"orders/{order_id}.json")
        return response.get("order", {})

    def get_order_events(self, order_id: str) -> List[Dict[str, Any]]:
        """Fetch timeline events for an order."""
        response = self._make_request("GET", f"orders/{order_id}/events.json")
        return response.get("events", [])

    def get_fulfillments(self, order_id: str) -> List[Dict[str, Any]]:
        """Fetch fulfillments for an order."""
        response = self._make_request("GET", f"orders/{order_id}/fulfillments.json")
        return response.get("fulfillments", [])

    def get_installed_apps(self) -> List[Dict[str, Any]]:
        """
        Fetch installed apps using GraphQL appInstallations query.

        Returns:
            List of app dictionaries with name, handle, description, etc.
        """
        query = """
        query GetInstalledApps($first: Int!) {
            appInstallations(first: $first) {
                edges {
                    node {
                        id
                        app {
                            id
                            title
                            handle
                            description
                            developerName
                            publicCategory
                        }
                        accessScopes {
                            handle
                            description
                        }
                    }
                }
                pageInfo {
                    hasNextPage
                    endCursor
                }
            }
        }
        """

        all_apps = []
        cursor = None
        has_next = True

        try:
            while has_next:
                variables = {"first": 50}
                if cursor:
                    # Modify query for pagination
                    paginated_query = """
                    query GetInstalledApps($first: Int!, $after: String) {
                        appInstallations(first: $first, after: $after) {
                            edges {
                                node {
                                    id
                                    app {
                                        id
                                        title
                                        handle
                                        description
                                        developerName
                                        publicCategory
                                    }
                                    accessScopes {
                                        handle
                                        description
                                    }
                                }
                            }
                            pageInfo {
                                hasNextPage
                                endCursor
                            }
                        }
                    }
                    """
                    variables["after"] = cursor
                    result = self._make_graphql_request(paginated_query, variables)
                else:
                    result = self._make_graphql_request(query, variables)

                data = result.get("data", {})
                installations = data.get("appInstallations", {})
                edges = installations.get("edges", [])

                for edge in edges:
                    node = edge.get("node", {})
                    app_data = node.get("app", {})
                    access_scopes = node.get("accessScopes", [])

                    app_info = {
                        "installation_id": node.get("id"),
                        "id": app_data.get("id"),
                        "name": app_data.get("title"),
                        "handle": app_data.get("handle"),
                        "description": app_data.get("description"),
                        "developer_name": app_data.get("developerName"),
                        "category": app_data.get("publicCategory"),
                        "access_scopes": [s.get("handle") for s in access_scopes],
                    }
                    all_apps.append(app_info)

                page_info = installations.get("pageInfo", {})
                has_next = page_info.get("hasNextPage", False)
                cursor = page_info.get("endCursor")

            logger.info(f"Fetched {len(all_apps)} installed apps via GraphQL")
            return all_apps

        except Exception as e:
            logger.warning(f"Could not fetch apps via GraphQL: {e}")
            # Fall back to REST API
            try:
                response = self._make_request("GET", "apps.json")
                return response.get("apps", [])
            except httpx.HTTPStatusError:
                logger.warning("Could not fetch apps via REST API either")
                return []

    def get_webhooks(self) -> List[Dict[str, Any]]:
        """Fetch registered webhooks (can reveal installed apps)."""
        try:
            response = self._make_request("GET", "webhooks.json")
            return response.get("webhooks", [])
        except httpx.HTTPStatusError:
            logger.warning("Could not fetch webhooks")
            return []

    def get_shop_info(self) -> Dict[str, Any]:
        """Fetch shop information."""
        response = self._make_request("GET", "shop.json")
        return response.get("shop", {})


def is_cod_order(order: OrderMetadata) -> bool:
    """
    Determine if an order is Cash on Delivery.

    Args:
        order: Order metadata

    Returns:
        True if order appears to be COD
    """
    # Check financial status
    if order.financial_status not in ("pending", "authorized"):
        return False

    # Check payment gateway names
    cod_indicators = ["cash on delivery", "cod", "pay on delivery", "cash"]
    for gateway in order.payment_gateway_names:
        if any(indicator in gateway.lower() for indicator in cod_indicators):
            return True

    # Check tags
    for tag in order.tags:
        if any(indicator in tag.lower() for indicator in cod_indicators):
            return True

    return False


def fetch_orders_metadata(
    client: ShopifyAPIClient,
    days: int = 7,
    fulfilled_only: bool = True,
) -> List[OrderMetadata]:
    """
    Fetch lightweight metadata for orders in last N days.

    Args:
        client: Shopify API client
        days: Number of days to look back
        fulfilled_only: If True, only fetch fulfilled orders (recommended for workflow analysis)

    Returns:
        List of OrderMetadata objects
    """
    created_at_min = datetime.now() - timedelta(days=days)

    # Fetch fulfilled orders for better workflow understanding
    fulfillment_filter = "shipped" if fulfilled_only else None

    orders = client.get_orders(
        status="any",
        fulfillment_status=fulfillment_filter,
        created_at_min=created_at_min,
        fields=[
            "id",
            "order_number",
            "tags",
            "financial_status",
            "fulfillment_status",
            "created_at",
            "payment_gateway_names",
            "note_attributes",
        ],
    )

    logger.info(f"Fetched {len(orders)} {'fulfilled' if fulfilled_only else 'all'} orders from last {days} days")

    metadata_list = []
    for order in orders:
        # Parse tags
        tags = []
        if order.get("tags"):
            tags = [t.strip() for t in order["tags"].split(",") if t.strip()]

        # Parse note attribute keys
        note_keys = []
        if order.get("note_attributes"):
            note_keys = [attr.get("name", "") for attr in order["note_attributes"]]

        # Parse dates
        created_at = datetime.fromisoformat(order["created_at"].replace("Z", "+00:00"))
        fulfilled_at = None
        if order.get("fulfilled_at"):
            fulfilled_at = datetime.fromisoformat(order["fulfilled_at"].replace("Z", "+00:00"))

        metadata = OrderMetadata(
            id=str(order["id"]),
            order_number=str(order.get("order_number", order["id"])),
            tags=tags,
            financial_status=order.get("financial_status", "unknown"),
            fulfillment_status=order.get("fulfillment_status"),
            created_at=created_at,
            fulfilled_at=fulfilled_at,
            payment_gateway_names=order.get("payment_gateway_names", []),
            note_attribute_keys=note_keys,
        )
        metadata_list.append(metadata)

    logger.info(f"Fetched metadata for {len(metadata_list)} orders")
    return metadata_list


def bucket_orders_by_payment_type(
    orders_metadata: List[OrderMetadata],
) -> Dict[str, List[OrderMetadata]]:
    """
    Bucket orders into payment types.

    Args:
        orders_metadata: List of order metadata

    Returns:
        Dictionary with keys: "prepaid", "cod", "partial_paid"
    """
    buckets: Dict[str, List[OrderMetadata]] = {
        "prepaid": [],
        "cod": [],
        "partial_paid": [],
    }

    for order in orders_metadata:
        if order.financial_status in ("partially_paid", "partially_refunded"):
            buckets["partial_paid"].append(order)
        elif order.financial_status == "paid":
            buckets["prepaid"].append(order)
        elif order.financial_status in ("pending", "authorized"):
            if is_cod_order(order):
                buckets["cod"].append(order)
            else:
                # Other pending orders might be awaiting payment
                buckets["prepaid"].append(order)

    return buckets


def _group_by_tag_combo(orders: List[OrderMetadata]) -> Dict[str, List[OrderMetadata]]:
    """Group orders by their unique tag combinations."""
    groups: Dict[str, List[OrderMetadata]] = defaultdict(list)
    for order in orders:
        key = ",".join(sorted(order.tags)) if order.tags else "__no_tags__"
        groups[key].append(order)
    return dict(groups)


def _calculate_fulfillment_time(order: OrderMetadata) -> Optional[float]:
    """Calculate time to fulfillment in hours."""
    if order.fulfilled_at and order.created_at:
        delta = order.fulfilled_at - order.created_at
        return delta.total_seconds() / 3600
    return None


def select_diverse_orders(
    orders_metadata: List[OrderMetadata],
    payment_type: str,
    target_count: int = 15,
) -> List[str]:
    """
    Select diverse order IDs that maximize coverage of different patterns.

    Args:
        orders_metadata: List of order metadata
        payment_type: "prepaid", "cod", or "partial_paid"
        target_count: Target number of orders to select

    Returns:
        List of order IDs to fetch in full
    """
    if not orders_metadata:
        return []

    selected: List[str] = []
    selected_ids: set = set()

    # Group by tag combinations
    tag_groups = _group_by_tag_combo(orders_metadata)

    # Pick 1-2 from each tag group
    for combo, orders in tag_groups.items():
        for order in orders[:2]:
            if order.id not in selected_ids:
                selected.append(order.id)
                selected_ids.add(order.id)

    # Find edge cases

    # Orders with no tags
    no_tag_orders = [o for o in orders_metadata if not o.tags and o.id not in selected_ids]
    if no_tag_orders:
        selected.append(no_tag_orders[0].id)
        selected_ids.add(no_tag_orders[0].id)

    # Orders with many tags (complex workflow)
    many_tags = sorted(orders_metadata, key=lambda o: len(o.tags), reverse=True)
    for order in many_tags[:2]:
        if order.id not in selected_ids:
            selected.append(order.id)
            selected_ids.add(order.id)

    # Orders with unusual fulfillment timing
    fulfilled_orders = [o for o in orders_metadata if o.fulfilled_at]
    if fulfilled_orders:
        # Very fast fulfillment
        fast = sorted(
            fulfilled_orders, key=lambda o: _calculate_fulfillment_time(o) or float("inf")
        )
        if fast and fast[0].id not in selected_ids:
            selected.append(fast[0].id)
            selected_ids.add(fast[0].id)

        # Very slow fulfillment
        slow = sorted(
            fulfilled_orders,
            key=lambda o: _calculate_fulfillment_time(o) or 0,
            reverse=True,
        )
        if slow and slow[0].id not in selected_ids:
            selected.append(slow[0].id)
            selected_ids.add(slow[0].id)

    # For partial_paid: look for specific patterns
    if payment_type == "partial_paid":
        # Orders fulfilled despite partial payment
        fulfilled_partial = [o for o in orders_metadata if o.fulfillment_status == "fulfilled"]
        for order in fulfilled_partial[:2]:
            if order.id not in selected_ids:
                selected.append(order.id)
                selected_ids.add(order.id)

        # Orders NOT fulfilled (waiting for full payment?)
        unfulfilled_partial = [o for o in orders_metadata if o.fulfillment_status != "fulfilled"]
        for order in unfulfilled_partial[:2]:
            if order.id not in selected_ids:
                selected.append(order.id)
                selected_ids.add(order.id)

    # Orders with note attributes
    with_notes = [o for o in orders_metadata if o.note_attribute_keys and o.id not in selected_ids]
    for order in with_notes[:3]:
        selected.append(order.id)
        selected_ids.add(order.id)

    # Limit to target count
    return selected[:target_count]


def fetch_orders_full(client: ShopifyAPIClient, order_ids: List[str]) -> List[Dict[str, Any]]:
    """
    Fetch full order details for selected orders including events and fulfillment attribution.

    Args:
        client: Shopify API client
        order_ids: List of order IDs to fetch

    Returns:
        List of complete order dictionaries with events and attribution
    """
    orders = []
    for order_id in order_ids:
        try:
            order = client.get_order(order_id)

            # Fetch events/timeline - critical for understanding who fulfilled
            events = client.get_order_events(order_id)
            order["timeline_events"] = events

            # Extract fulfillment attribution from events
            order["fulfillment_attribution"] = extract_fulfillment_attribution(events)

            # Fetch fulfillments with details
            fulfillments = client.get_fulfillments(order_id)
            order["fulfillments_detail"] = fulfillments

            # Analyze each fulfillment source
            order["fulfillment_sources"] = [
                detect_fulfillment_source(f).model_dump() for f in fulfillments
            ]

            orders.append(order)
            logger.debug(f"Fetched order {order_id} with {len(events)} events, {len(fulfillments)} fulfillments")
        except Exception as e:
            logger.error(f"Error fetching order {order_id}: {e}")

    return orders


def fetch_installed_apps_raw(client: ShopifyAPIClient) -> List[InstalledApp]:
    """
    Fetch installed apps information.

    First tries GraphQL API, then falls back to REST API and webhook detection.

    Args:
        client: Shopify API client

    Returns:
        List of InstalledApp objects
    """
    apps = []

    # Fetch apps via GraphQL appInstallations query
    raw_apps = client.get_installed_apps()
    logger.info(f"Raw apps fetched: {len(raw_apps)}")

    for app in raw_apps:
        # Handle both old REST format and new GraphQL format
        name = app.get("name") or app.get("title", "Unknown")
        handle = app.get("handle")
        description = app.get("description")
        category = app.get("category") or app.get("publicCategory")
        permissions = app.get("access_scopes", [])

        # Skip if no name
        if not name or name == "Unknown":
            continue

        apps.append(
            InstalledApp(
                name=name,
                handle=handle,
                description=description,
                category=category,
                permissions=permissions if isinstance(permissions, list) else [],
            )
        )

    # Also check webhooks for app clues (as a backup)
    try:
        webhooks = client.get_webhooks()
        webhook_apps = set()
        for webhook in webhooks:
            # Extract app info from webhook address
            address = webhook.get("address", "")
            if "shiprocket" in address.lower():
                webhook_apps.add("Shiprocket")
            elif "unicommerce" in address.lower():
                webhook_apps.add("Unicommerce")
            elif "delhivery" in address.lower():
                webhook_apps.add("Delhivery")
            elif "exotel" in address.lower():
                webhook_apps.add("Exotel")
            elif "ozonetel" in address.lower():
                webhook_apps.add("Ozonetel")
            elif "gokwik" in address.lower():
                webhook_apps.add("GoKwik")
            elif "nimbuspost" in address.lower():
                webhook_apps.add("NimbusPost")

        # Add detected apps from webhooks if not already found
        existing_names = {a.name.lower() for a in apps}
        for app_name in webhook_apps:
            if app_name.lower() not in existing_names:
                apps.append(InstalledApp(name=app_name, category="detected_from_webhooks"))
    except Exception as e:
        logger.warning(f"Could not fetch webhooks: {e}")

    logger.info(f"Total apps found: {len(apps)}")
    return apps


def fetch_events_for_orders(
    client: ShopifyAPIClient,
    order_ids: List[str],
    max_orders: int = 100,
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Fetch events for multiple orders efficiently.

    Args:
        client: Shopify API client
        order_ids: List of order IDs to fetch events for
        max_orders: Maximum orders to fetch events for

    Returns:
        Dictionary mapping order_id -> events list
    """
    events_by_order = {}

    for order_id in order_ids[:max_orders]:
        try:
            events = client.get_order_events(order_id)
            events_by_order[order_id] = events
        except Exception as e:
            logger.debug(f"Failed to fetch events for order {order_id}: {e}")

    logger.info(f"Fetched events for {len(events_by_order)} orders")
    return events_by_order


def find_unique_order_patterns(
    orders_metadata: List[OrderMetadata],
    events_by_order: Dict[str, List[Dict[str, Any]]],
) -> Dict[str, List[str]]:
    """
    Find unique order patterns based on event authors and tags.

    Groups orders by their unique "fingerprint" of:
    - Event authors (which apps/entities touched the order)
    - Significant tags (excluding common status tags)

    Args:
        orders_metadata: List of order metadata
        events_by_order: Dictionary mapping order_id -> events

    Returns:
        Dictionary mapping pattern_key -> list of order_ids
    """
    patterns: Dict[str, List[str]] = {}

    # Common status tags to exclude from pattern matching
    # (these don't indicate different app interactions)
    status_tags = {
        "low", "high", "medium", "very-high", "standard", "express",
        "cod", "prepaid", "paid", "pending", "confirmed", "shipped",
        "sr_standard", "sr_express",  # Shipping service levels
        "rto_prediction_high", "rto_prediction_low", "rto_prediction_very-high",
        "rto_prediction_medium",  # RTO predictions
    }

    for order in orders_metadata:
        # Get event authors for this order
        events = events_by_order.get(order.id, [])
        authors = set()
        for event in events:
            author = event.get("author", "")
            if author and author.lower() not in ["shopify", "system"]:
                authors.add(author)

        # Get significant tags (potential app-related tags)
        significant_tags = []
        for tag in order.tags:
            tag_lower = tag.lower()
            # Include tag if it's not a common status tag
            if tag_lower not in status_tags:
                significant_tags.append(tag)

        # Pattern key = sorted authors + sorted significant tags
        pattern_key = "|".join(sorted(authors)) + "||" + "|".join(sorted(significant_tags))

        if pattern_key not in patterns:
            patterns[pattern_key] = []
        patterns[pattern_key].append(order.id)

    logger.info(f"Found {len(patterns)} unique order patterns")
    return patterns


def find_orders_with_rare_tags(
    orders_metadata: List[OrderMetadata],
    tag_threshold: int = 5,
) -> List[str]:
    """
    Find orders that have rare/unique tags (appearing <= threshold times).

    These orders are important because rare tags often indicate
    specific app interactions that we want to capture.

    Args:
        orders_metadata: List of order metadata
        tag_threshold: Tags appearing <= this many times are considered rare

    Returns:
        List of order IDs with rare tags
    """
    # Count all tags
    tag_counts: Dict[str, int] = {}
    for order in orders_metadata:
        for tag in order.tags:
            tag_counts[tag] = tag_counts.get(tag, 0) + 1

    # Find rare tags
    rare_tags = {tag for tag, count in tag_counts.items() if count <= tag_threshold}
    logger.info(f"Found {len(rare_tags)} rare tags (appearing <= {tag_threshold} times): {rare_tags}")

    # Find orders with rare tags
    orders_with_rare_tags = []
    for order in orders_metadata:
        if any(tag in rare_tags for tag in order.tags):
            orders_with_rare_tags.append(order.id)

    logger.info(f"Found {len(orders_with_rare_tags)} orders with rare tags")
    return orders_with_rare_tags


def select_orders_by_unique_patterns(
    patterns: Dict[str, List[str]],
    orders_per_pattern: int = 2,
) -> List[str]:
    """
    Select representative orders from each unique pattern.

    Args:
        patterns: Dictionary mapping pattern_key -> list of order_ids
        orders_per_pattern: Number of orders to select per pattern

    Returns:
        List of selected order IDs
    """
    selected = []

    for pattern_key, order_ids in patterns.items():
        # Select up to orders_per_pattern from each pattern
        selected.extend(order_ids[:orders_per_pattern])

    logger.info(f"Selected {len(selected)} representative orders from {len(patterns)} patterns")
    return selected


def collect_app_signals_from_orders(orders: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Collect all potential app signals from order data for LLM analysis.

    This extracts raw data without making decisions about what is/isn't an app.
    The LLM will analyze this data to identify apps.

    Args:
        orders: List of full order dictionaries with events

    Returns:
        Dictionary with collected signals for LLM analysis
    """
    signals = {
        "event_authors": {},  # author -> {actions: [], count: int, sample_messages: []}
        "unique_tags": {},    # tag -> count
        "note_attribute_keys": {},  # key -> {count: int, sample_values: []}
        "fulfillment_services": {},  # service -> count
        "tracking_companies": {},  # company -> count
        "payment_gateways": set(),
        "checkout_sources": set(),  # Where orders were placed from
        "address_signals": [],  # Special: address-related data found in orders
    }

    for order in orders:
        # ===== 1. Collect all tags =====
        tags_str = order.get("tags", "")
        if isinstance(tags_str, str):
            tags = [t.strip() for t in tags_str.split(",") if t.strip()]
        else:
            tags = []

        for tag in tags:
            signals["unique_tags"][tag] = signals["unique_tags"].get(tag, 0) + 1

            # Check for address-related tags
            address_keywords = ["address", "addr", "pincode", "edit", "update", "modified", "changed", "location"]
            tag_lower = tag.lower()
            if any(kw in tag_lower for kw in address_keywords):
                signals["address_signals"].append({
                    "order_number": order.get("order_number") or order.get("name"),
                    "tag": tag,
                    "source": "tag"
                })

        # ===== 2. Collect event authors and their actions =====
        events = order.get("timeline_events", [])
        for event in events:
            author = event.get("author", "")
            message = event.get("message", "")
            verb = event.get("verb", "")

            # Check for address-related events
            message_lower = message.lower()
            if any(kw in message_lower for kw in ["address", "shipping", "delivery location", "pincode", "edited", "updated"]):
                signals["address_signals"].append({
                    "order_number": order.get("order_number") or order.get("name"),
                    "event_message": message[:200],
                    "event_author": author,
                    "source": "timeline_event"
                })

            if author:
                if author not in signals["event_authors"]:
                    signals["event_authors"][author] = {
                        "actions": [],
                        "count": 0,
                        "sample_messages": [],
                    }
                signals["event_authors"][author]["count"] += 1
                if verb and verb not in signals["event_authors"][author]["actions"]:
                    signals["event_authors"][author]["actions"].append(verb)
                if message and len(signals["event_authors"][author]["sample_messages"]) < 3:
                    signals["event_authors"][author]["sample_messages"].append(message[:200])

                # Track checkout sources
                if verb == "placed" and "placed this order on" in message:
                    # Extract checkout source from message
                    signals["checkout_sources"].add(author)

        # ===== 3. Collect note attribute keys =====
        note_attrs = order.get("note_attributes", [])
        for attr in note_attrs:
            key = attr.get("name", "")
            value = attr.get("value", "")
            if key:
                if key not in signals["note_attribute_keys"]:
                    signals["note_attribute_keys"][key] = {"count": 0, "sample_values": []}
                signals["note_attribute_keys"][key]["count"] += 1
                if value and len(signals["note_attribute_keys"][key]["sample_values"]) < 2:
                    signals["note_attribute_keys"][key]["sample_values"].append(str(value)[:100])

                # ===== 3b. Detect address-related note attributes =====
                address_keywords = ["address", "addr", "pincode", "pin_code", "postal", "zip", "city", "state", "location", "edit", "update", "new_", "modified", "changed"]
                key_lower = key.lower()
                if any(kw in key_lower for kw in address_keywords):
                    signals["address_signals"].append({
                        "order_number": order.get("order_number") or order.get("name"),
                        "attribute_key": key,
                        "attribute_value": str(value)[:200] if value else None,
                        "source": "note_attribute"
                    })

        # ===== 4. Collect fulfillment services and tracking companies =====
        fulfillments = order.get("fulfillments_detail", []) or order.get("fulfillments", [])
        for f in fulfillments:
            service = f.get("service")
            tracking_company = f.get("tracking_company")

            if service:
                signals["fulfillment_services"][service] = signals["fulfillment_services"].get(service, 0) + 1
            if tracking_company:
                signals["tracking_companies"][tracking_company] = signals["tracking_companies"].get(tracking_company, 0) + 1

        # ===== 5. Collect payment gateways =====
        gateways = order.get("payment_gateway_names", [])
        for gw in gateways:
            if gw:
                signals["payment_gateways"].add(gw)

    # Convert sets to lists for JSON serialization
    signals["payment_gateways"] = list(signals["payment_gateways"])
    signals["checkout_sources"] = list(signals["checkout_sources"])

    # Log address signals for debugging
    if signals["address_signals"]:
        logger.info(f"Found {len(signals['address_signals'])} address-related signals")
        for sig in signals["address_signals"][:5]:  # Log first 5
            logger.info(f"  Address signal: {sig}")
    else:
        logger.info("No address-related signals found in orders")

    # Log all note attribute keys for debugging
    if signals["note_attribute_keys"]:
        logger.info(f"All note attribute keys: {list(signals['note_attribute_keys'].keys())}")

    return signals


def extract_apps_from_orders(orders: List[Dict[str, Any]]) -> List[InstalledApp]:
    """
    Extract app information from order data using signal collection.

    This collects all potential signals and returns them for LLM analysis.
    The actual app identification is done by the LLM in analysis_tools.

    Args:
        orders: List of full order dictionaries with events

    Returns:
        List of InstalledApp objects (basic extraction, LLM refines later)
    """
    signals = collect_app_signals_from_orders(orders)

    # Basic extraction: Event authors that are not "Shopify" or "System"
    # LLM will refine this list and add proper categorization
    detected_apps: Dict[str, Dict[str, Any]] = {}

    system_authors = {"shopify", "system", "customer"}

    for author, info in signals["event_authors"].items():
        author_lower = author.lower()

        # Skip system authors
        if author_lower in system_authors:
            continue

        # Include all non-system authors - LLM will filter
        detected_apps[author] = {
            "name": author,
            "category": "unknown",
            "detected_tags": info["actions"][:5],
            "occurrence_count": info["count"],
        }

    # Convert to InstalledApp objects
    apps = []
    for name, info in detected_apps.items():
        apps.append(
            InstalledApp(
                name=info.get("name", name),
                category=info.get("category"),
                detected_tags=info.get("detected_tags", []),
            )
        )

    logger.info(f"Collected {len(apps)} potential apps from order events")
    logger.info(f"Collected {len(signals['unique_tags'])} unique tags for LLM analysis")

    return apps


def fetch_order_timeline(client: ShopifyAPIClient, order_id: str) -> List[Dict[str, Any]]:
    """
    Fetch order timeline/events.

    Args:
        client: Shopify API client
        order_id: Order ID

    Returns:
        List of event dictionaries
    """
    return client.get_order_events(order_id)


def analyze_order_diversity(orders_metadata: List[OrderMetadata]) -> DiversityReport:
    """
    Analyze orders to find diversity signals.

    Args:
        orders_metadata: List of order metadata

    Returns:
        DiversityReport with recommendations
    """
    # Count all tags
    all_tags: Dict[str, int] = defaultdict(int)
    for order in orders_metadata:
        for tag in order.tags:
            all_tags[tag] += 1

    # Collect all note attribute keys with sample values
    all_note_keys: Dict[str, List[str]] = defaultdict(list)
    for order in orders_metadata:
        for key in order.note_attribute_keys:
            if len(all_note_keys[key]) < 3:  # Keep max 3 samples
                all_note_keys[key].append(order.id)

    # Fulfillment timing buckets
    timing_buckets: Dict[str, int] = defaultdict(int)
    for order in orders_metadata:
        time = _calculate_fulfillment_time(order)
        if time is None:
            timing_buckets["unfulfilled"] += 1
        elif time < 1:
            timing_buckets["< 1 hour"] += 1
        elif time < 4:
            timing_buckets["1-4 hours"] += 1
        elif time < 24:
            timing_buckets["4-24 hours"] += 1
        else:
            timing_buckets["> 24 hours"] += 1

    # Bucket and select diverse orders
    buckets = bucket_orders_by_payment_type(orders_metadata)

    return DiversityReport(
        all_tags=dict(all_tags),
        all_note_keys=dict(all_note_keys),
        fulfillment_methods={},  # Would need full order data
        timing_buckets=dict(timing_buckets),
        recommended_prepaid_ids=select_diverse_orders(buckets["prepaid"], "prepaid"),
        recommended_cod_ids=select_diverse_orders(buckets["cod"], "cod"),
        recommended_partial_paid_ids=select_diverse_orders(buckets["partial_paid"], "partial_paid"),
    )


def get_diversity_summary(orders_metadata: List[OrderMetadata]) -> Dict[str, Any]:
    """
    Get a summary of diversity across all orders.

    Args:
        orders_metadata: List of order metadata

    Returns:
        Summary dictionary
    """
    report = analyze_order_diversity(orders_metadata)
    buckets = bucket_orders_by_payment_type(orders_metadata)

    return {
        "total_orders": len(orders_metadata),
        "buckets": {
            "prepaid": len(buckets["prepaid"]),
            "cod": len(buckets["cod"]),
            "partial_paid": len(buckets["partial_paid"]),
        },
        "unique_tag_count": len(report.all_tags),
        "top_tags": sorted(report.all_tags.items(), key=lambda x: x[1], reverse=True)[:10],
        "note_attribute_keys": list(report.all_note_keys.keys()),
        "timing_distribution": report.timing_buckets,
    }


def detect_fulfillment_source(fulfillment: Dict[str, Any]) -> FulfillmentSource:
    """
    Analyze a fulfillment to determine who created it.

    Args:
        fulfillment: Fulfillment dictionary from Shopify API

    Returns:
        FulfillmentSource with source details
    """
    # Determine source based on available data
    source = "unknown"
    source_app_name = None

    # Check service field
    service = fulfillment.get("service")
    if service:
        if service == "manual":
            source = "manual"
        else:
            source = "app"
            source_app_name = service

    # Check origin_address for fulfillment service hints
    origin = fulfillment.get("origin_address", {})
    if origin:
        company = origin.get("company", "")
        if "shiprocket" in company.lower():
            source_app_name = "Shiprocket"
        elif "delhivery" in company.lower():
            source_app_name = "Delhivery"

    # Parse dates
    fulfilled_at = datetime.now()
    if fulfillment.get("created_at"):
        fulfilled_at = datetime.fromisoformat(
            fulfillment["created_at"].replace("Z", "+00:00")
        )

    return FulfillmentSource(
        order_id=str(fulfillment.get("order_id", "")),
        fulfillment_id=str(fulfillment.get("id", "")),
        fulfilled_at=fulfilled_at,
        source=source,
        source_app_name=source_app_name,
        fulfillment_service=service,
        tracking_company=fulfillment.get("tracking_company"),
        tracking_number=fulfillment.get("tracking_number"),
    )


def extract_fulfillment_attribution(events: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Extract fulfillment attribution details from order events.

    Looks for events like:
    - "Fulfilled by [Staff Name]"
    - "Fulfillment created by [App Name]"
    - "Shipment created via [Service]"

    Args:
        events: List of order events from Shopify API

    Returns:
        Dictionary with attribution details
    """
    attribution = {
        "fulfilled_by_staff": None,
        "fulfilled_by_app": None,
        "fulfillment_method": None,
        "fulfillment_events": [],
        "tracking_added_by": None,
    }

    fulfillment_keywords = [
        "fulfilled", "fulfillment", "shipped", "shipment",
        "tracking", "dispatched", "label created"
    ]

    for event in events:
        message = event.get("message", "").lower()
        author = event.get("author", "")

        # Check if this is a fulfillment-related event
        is_fulfillment_event = any(kw in message for kw in fulfillment_keywords)

        if is_fulfillment_event:
            event_summary = {
                "message": event.get("message", ""),
                "author": author,
                "created_at": event.get("created_at"),
                "verb": event.get("verb"),
            }
            attribution["fulfillment_events"].append(event_summary)

            # Extract who fulfilled
            if "fulfilled" in message or "fulfillment" in message:
                if author and author not in ["Shopify", "System"]:
                    # Could be staff name or app name
                    if "@" in author or " " in author:
                        attribution["fulfilled_by_staff"] = author
                    else:
                        attribution["fulfilled_by_app"] = author

            # Check for app-based fulfillment
            app_indicators = ["shiprocket", "delhivery", "easyship", "shipstation", "unicommerce"]
            for app in app_indicators:
                if app in message or app in author.lower():
                    attribution["fulfilled_by_app"] = app.capitalize()
                    break

            # Extract tracking info
            if "tracking" in message:
                attribution["tracking_added_by"] = author

    return attribution


def analyze_order_fulfillment_patterns(orders: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Analyze fulfillment patterns across a list of orders.

    Args:
        orders: List of full order dictionaries with events and fulfillments

    Returns:
        Summary of fulfillment patterns
    """
    patterns = {
        "total_orders": len(orders),
        "fulfilled_by_staff": [],
        "fulfilled_by_app": [],
        "fulfillment_services": [],
        "tracking_companies": [],
        "avg_time_to_fulfillment_hours": None,
        "fulfillment_attribution_summary": {},
    }

    fulfillment_times = []

    for order in orders:
        # Analyze events for attribution
        events = order.get("timeline_events", [])
        attribution = extract_fulfillment_attribution(events)

        if attribution["fulfilled_by_staff"]:
            patterns["fulfilled_by_staff"].append(attribution["fulfilled_by_staff"])
        if attribution["fulfilled_by_app"]:
            patterns["fulfilled_by_app"].append(attribution["fulfilled_by_app"])

        # Analyze fulfillments
        fulfillments = order.get("fulfillments_detail", []) or order.get("fulfillments", [])
        for f in fulfillments:
            source = detect_fulfillment_source(f)
            if source.fulfillment_service:
                patterns["fulfillment_services"].append(source.fulfillment_service)
            if source.tracking_company:
                patterns["tracking_companies"].append(source.tracking_company)

            # Calculate time to fulfillment
            if order.get("created_at") and f.get("created_at"):
                try:
                    order_created = datetime.fromisoformat(order["created_at"].replace("Z", "+00:00"))
                    fulfilled = datetime.fromisoformat(f["created_at"].replace("Z", "+00:00"))
                    hours = (fulfilled - order_created).total_seconds() / 3600
                    fulfillment_times.append(hours)
                except Exception:
                    pass

    # Calculate averages and summarize
    if fulfillment_times:
        patterns["avg_time_to_fulfillment_hours"] = sum(fulfillment_times) / len(fulfillment_times)

    # Count unique values
    patterns["fulfillment_attribution_summary"] = {
        "staff_members": list(set(patterns["fulfilled_by_staff"])),
        "apps_used": list(set(patterns["fulfilled_by_app"])),
        "services": list(set(patterns["fulfillment_services"])),
        "carriers": list(set(patterns["tracking_companies"])),
    }

    return patterns
