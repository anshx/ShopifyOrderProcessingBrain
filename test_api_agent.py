#!/usr/bin/env python3
"""
Test API Intelligence Agent independently.

Run: python test_api_agent.py [command]
"""

import json
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

sys.path.insert(0, str(Path(__file__).parent))

from config import SHOPIFY_ACCESS_TOKEN, SHOPIFY_STORE_URL
from tools.shopify_api import (
    ShopifyAPIClient,
    analyze_order_diversity,
    bucket_orders_by_payment_type,
    fetch_installed_apps_raw,
    fetch_orders_full,
    fetch_orders_metadata,
    get_diversity_summary,
    select_diverse_orders,
)

app = typer.Typer()
console = Console()


@app.command()
def test_connection(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    access_token: str = typer.Option(SHOPIFY_ACCESS_TOKEN, "--token", "-t"),
):
    """Test Shopify API connection."""
    console.print("[bold]Testing: API Connection[/bold]")

    try:
        client = ShopifyAPIClient(store_url, access_token)
        shop = client.get_shop_info()
        console.print(f"✓ Connected to: {shop.get('name', 'Unknown')}")
        console.print(f"  Domain: {shop.get('domain')}")
        console.print(f"  Plan: {shop.get('plan_name')}")
    except Exception as e:
        console.print(f"[red]✗ Connection failed: {e}[/red]")
        raise typer.Exit(1)


@app.command()
def test_fetch(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    access_token: str = typer.Option(SHOPIFY_ACCESS_TOKEN, "--token", "-t"),
    days: int = typer.Option(7, "--days", "-d"),
):
    """Test basic order fetching."""
    console.print("[bold]Testing: Order Fetch[/bold]")

    client = ShopifyAPIClient(store_url, access_token)
    orders = fetch_orders_metadata(client, days=days)

    console.print(f"✓ Fetched {len(orders)} orders")

    buckets = bucket_orders_by_payment_type(orders)
    console.print(f"  Prepaid: {len(buckets['prepaid'])}")
    console.print(f"  COD: {len(buckets['cod'])}")
    console.print(f"  Partial Paid: {len(buckets['partial_paid'])}")


@app.command()
def test_diversity(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    access_token: str = typer.Option(SHOPIFY_ACCESS_TOKEN, "--token", "-t"),
    days: int = typer.Option(7, "--days", "-d"),
    payment_type: str = typer.Option("cod", "--type", "-t", help="prepaid, cod, or partial_paid"),
):
    """Test diversity sampling."""
    console.print("[bold]Testing: Diversity Sampling[/bold]")

    client = ShopifyAPIClient(store_url, access_token)
    orders = fetch_orders_metadata(client, days=days)

    buckets = bucket_orders_by_payment_type(orders)
    type_orders = buckets.get(payment_type, [])

    if not type_orders:
        console.print(f"[yellow]No {payment_type} orders found[/yellow]")
        return

    diverse_ids = select_diverse_orders(type_orders, payment_type, target_count=15)
    console.print(f"✓ Selected {len(diverse_ids)} diverse {payment_type} orders")

    # Show selection details
    table = Table(title="Diverse Order Selection")
    table.add_column("Order ID")
    table.add_column("Tags")
    table.add_column("Financial Status")
    table.add_column("Note Keys")

    selected_orders = [o for o in type_orders if o.id in diverse_ids]
    for order in selected_orders[:10]:
        table.add_row(
            order.id,
            ", ".join(order.tags[:3]) if order.tags else "-",
            order.financial_status,
            ", ".join(order.note_attribute_keys[:2]) if order.note_attribute_keys else "-",
        )

    console.print(table)


@app.command()
def test_diversity_summary(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    access_token: str = typer.Option(SHOPIFY_ACCESS_TOKEN, "--token", "-t"),
    days: int = typer.Option(7, "--days", "-d"),
):
    """Test diversity summary generation."""
    console.print("[bold]Testing: Diversity Summary[/bold]")

    client = ShopifyAPIClient(store_url, access_token)
    orders = fetch_orders_metadata(client, days=days)
    summary = get_diversity_summary(orders)

    console.print(f"\nTotal Orders: {summary['total_orders']}")
    console.print("\nBuckets:")
    for bucket, count in summary["buckets"].items():
        console.print(f"  {bucket}: {count}")

    console.print(f"\nUnique Tags: {summary['unique_tag_count']}")
    if summary["top_tags"]:
        console.print("Top Tags:")
        for tag, count in summary["top_tags"][:5]:
            console.print(f"  {tag}: {count}")

    if summary["note_attribute_keys"]:
        console.print(f"\nNote Attribute Keys: {', '.join(summary['note_attribute_keys'][:5])}")

    console.print("\nTiming Distribution:")
    for bucket, count in summary["timing_distribution"].items():
        console.print(f"  {bucket}: {count}")


@app.command()
def test_apps(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    access_token: str = typer.Option(SHOPIFY_ACCESS_TOKEN, "--token", "-t"),
):
    """Test installed apps fetching."""
    console.print("[bold]Testing: Installed Apps[/bold]")

    client = ShopifyAPIClient(store_url, access_token)
    apps = fetch_installed_apps_raw(client)

    console.print(f"✓ Found {len(apps)} apps")

    table = Table(title="Installed Apps")
    table.add_column("Name")
    table.add_column("Category")
    table.add_column("Detected Tags")

    for app in apps:
        table.add_row(
            app.name,
            app.category or "-",
            ", ".join(app.detected_tags[:3]) if app.detected_tags else "-",
        )

    console.print(table)


@app.command()
def test_full_fetch(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    access_token: str = typer.Option(SHOPIFY_ACCESS_TOKEN, "--token", "-t"),
    order_ids: str = typer.Option("", "--orders", "-o", help="Comma-separated order IDs"),
):
    """Test fetching full order details."""
    console.print("[bold]Testing: Full Order Fetch[/bold]")

    if not order_ids:
        # Get first few order IDs
        client = ShopifyAPIClient(store_url, access_token)
        orders = fetch_orders_metadata(client, days=7)
        order_ids = ",".join([o.id for o in orders[:3]])

    ids = [id.strip() for id in order_ids.split(",")]
    client = ShopifyAPIClient(store_url, access_token)
    full_orders = fetch_orders_full(client, ids)

    console.print(f"✓ Fetched {len(full_orders)} full orders")

    for order in full_orders[:2]:
        console.print(f"\nOrder #{order.get('order_number')}:")
        console.print(f"  Tags: {order.get('tags', '')}")
        console.print(f"  Financial Status: {order.get('financial_status')}")
        console.print(f"  Fulfillments: {len(order.get('fulfillments', []))}")
        console.print(f"  Timeline Events: {len(order.get('timeline_events', []))}")


@app.command()
def test_llm_analysis(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    access_token: str = typer.Option(SHOPIFY_ACCESS_TOKEN, "--token", "-t"),
    days: int = typer.Option(7, "--days", "-d"),
):
    """Test LLM analysis of orders."""
    console.print("[bold]Testing: LLM Analysis[/bold]")

    from agents.api_intel_agent import APIIntelAgent

    agent = APIIntelAgent(store_url=store_url, access_token=access_token)
    report = agent.run(days=days)

    console.print(f"✓ Generated {len(report.llm_insights)} insights")

    for insight in report.llm_insights:
        console.print(f"\n[cyan]{insight.insight_type}[/cyan]: {insight.description}")
        console.print(f"  Confidence: {insight.confidence:.0%}")
        if insight.related_app:
            console.print(f"  Related App: {insight.related_app}")
        console.print(f"  Affects: {', '.join(insight.affects_order_types)}")


@app.command()
def test_full_agent(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    access_token: str = typer.Option(SHOPIFY_ACCESS_TOKEN, "--token", "-t"),
    days: int = typer.Option(7, "--days", "-d"),
    output: str = typer.Option("", "--output", "-o", help="Save report to file"),
):
    """Test full API intelligence agent."""
    console.print("[bold]Testing: Full API Intel Agent[/bold]")

    from agents.api_intel_agent import APIIntelAgent

    agent = APIIntelAgent(store_url=store_url, access_token=access_token)
    report = agent.run(days=days)

    console.print(f"\n✓ Analysis Complete")
    console.print(f"  Total Orders: {report.total_orders_analyzed}")
    console.print(f"  Apps Found: {len(report.installed_apps)}")
    console.print(f"  Insights: {len(report.llm_insights)}")
    console.print(f"  Detected Workflows: {len(report.detected_workflows)}")

    if output:
        Path(output).write_text(report.model_dump_json(indent=2))
        console.print(f"\n[green]Report saved to: {output}[/green]")


if __name__ == "__main__":
    app()
