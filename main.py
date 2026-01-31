#!/usr/bin/env python3
"""
Shopify Order Intelligence Agent - Main Entry Point

A multi-agent AI system that understands how a Shopify merchant processes orders
(prepaid, COD, confirmations, address updates) so your fulfillment app can
co-exist with other apps like Shiprocket, Unicommerce, etc.
"""

import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.prompt import Confirm, Prompt
from rich.table import Table

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))

from config import (
    ANTHROPIC_API_KEY,
    SHOPIFY_ACCESS_TOKEN,
    SHOPIFY_ADMIN_EMAIL,
    SHOPIFY_ADMIN_PASSWORD,
    SHOPIFY_STORE_URL,
)
from models.database import init_db
from models.schemas import IntelligentQuestion, IntelReport, MerchantWorkflow

app = typer.Typer(
    name="shopify-order-intel",
    help="Shopify Order Intelligence Agent - Understand merchant order processing workflows",
)
console = Console()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


def extract_end_to_end_flows(intel: IntelReport) -> dict:
    """Extract end-to-end processing flows from raw order data."""
    flows = {"prepaid": {}, "cod": {}}

    for order_type in ["prepaid", "cod"]:
        orders = intel.raw_orders_sample.get(order_type, [])
        if not orders:
            continue

        # Group orders by fulfillment path
        paths = {}
        for order in orders:
            tags = order.get("tags", "")
            fulfillments = order.get("fulfillments_detail", [])
            events = order.get("timeline_events", [])

            # Determine path key
            if "Buy with Amazon" in tags or "buywithamazon" in str(fulfillments).lower():
                path_key = "amazon"
            else:
                path_key = "standard"

            if path_key not in paths:
                paths[path_key] = {"orders": [], "steps": [], "has_ivr": False, "risk_tags": []}

            # Check for IVR confirmation (COD specific)
            if "Order confirmed on IVR" in tags or "IVR" in tags:
                paths[path_key]["has_ivr"] = True

            # Check for risk tags
            for risk in ["High Risk", "Medium Risk", "Low Risk", "Control"]:
                if risk in tags and risk not in paths[path_key]["risk_tags"]:
                    paths[path_key]["risk_tags"].append(risk)

            # Extract flow steps from events
            flow_steps = []
            for e in events:
                msg = e.get("message", "")
                author = e.get("author", "")

                # Identify key steps
                if "placed this order" in msg or "created this order" in msg:
                    # Extract checkout platform
                    if "Gokwik" in msg:
                        flow_steps.append(("checkout", "GoKwik"))
                    elif author:
                        flow_steps.append(("checkout", f"{author} (manual)"))
                elif "captured" in msg.lower() and "Gokwik" in msg:
                    flow_steps.append(("payment", "GoKwik Payment"))
                elif "requested fulfillment" in msg:
                    flow_steps.append(("orchestrator", author))
                elif "accepted the request for fulfillment" in msg:
                    flow_steps.append(("fulfillment_accept", author))
                elif "fulfilled" in msg.lower() and "item" in msg:
                    flow_steps.append(("fulfilled", author))
                elif "marked" in msg and "fulfilled" in msg:
                    # Extract app name (e.g., "unicommerce marked 2 items as fulfilled")
                    parts = msg.split()
                    if parts:
                        flow_steps.append(("fulfilled", parts[0]))

            # Add carrier info
            for f in fulfillments:
                carrier = f.get("tracking_company", "Unknown")
                service = f.get("service", "manual")
                flow_steps.append(("carrier", carrier))
                if service and service != "manual":
                    flow_steps.append(("service", service))

            paths[path_key]["orders"].append(order.get("order_number"))
            if flow_steps:
                paths[path_key]["steps"] = flow_steps

        flows[order_type] = paths

    return flows


def display_end_to_end_flows(flows: dict) -> None:
    """Display end-to-end processing flows."""
    console.print("\n[bold green]END-TO-END ORDER PROCESSING FLOWS[/bold green]")
    console.print("=" * 60)

    for order_type in ["prepaid", "cod"]:
        paths = flows.get(order_type, {})
        if not paths:
            continue

        console.print(f"\n[bold cyan]{order_type.upper()} ORDERS:[/bold cyan]")

        for path_name, path_data in paths.items():
            order_count = len(path_data.get("orders", []))
            steps = path_data.get("steps", [])
            has_ivr = path_data.get("has_ivr", False)
            risk_tags = path_data.get("risk_tags", [])

            if path_name == "amazon":
                console.print(f"\n  [yellow]→ Amazon Fulfillment Path[/yellow] ({order_count} orders)")
            else:
                console.print(f"\n  [yellow]→ Standard Fulfillment Path[/yellow] ({order_count} orders)")

            # Show COD-specific info
            if order_type == "cod":
                extras = []
                if has_ivr:
                    extras.append("[green]IVR Confirmed[/green]")
                if risk_tags:
                    extras.append(f"Risk: {', '.join(risk_tags)}")
                if extras:
                    console.print(f"    [dim]({' | '.join(extras)})[/dim]")

            # Build flow string
            flow_parts = []
            seen = set()
            for step_type, step_value in steps:
                if step_value and step_value not in seen and step_value != "Unknown":
                    if step_type == "checkout":
                        flow_parts.append(f"[green]{step_value}[/green]")
                    elif step_type == "payment":
                        if "GoKwik" not in seen:
                            flow_parts.append(f"[green]{step_value}[/green]")
                    elif step_type == "orchestrator":
                        flow_parts.append(f"[blue]{step_value}[/blue]")
                    elif step_type == "fulfillment_accept" or step_type == "fulfilled":
                        # Avoid duplicates
                        if step_value not in ["BuyWithAmazon", "Flow Platform"] or step_type == "fulfillment_accept":
                            if step_value not in [p.split("]")[1].split("[")[0].strip() for p in flow_parts if "]" in p]:
                                flow_parts.append(f"[magenta]{step_value}[/magenta]")
                    elif step_type == "carrier":
                        flow_parts.append(f"[red]{step_value}[/red]")
                    seen.add(step_value)

            if flow_parts:
                console.print(f"    Flow: {' → '.join(flow_parts)}")


def display_api_findings(intel: IntelReport) -> None:
    """Display API intelligence findings in a nice format."""
    console.print("\n")
    console.print("=" * 60)
    console.print("[bold blue]API FINDINGS[/bold blue]")
    console.print("=" * 60)

    # Order buckets table
    table = Table(title="Order Buckets Analyzed")
    table.add_column("Type", style="cyan")
    table.add_column("Count", justify="right")
    table.add_column("Key Patterns")

    if intel.prepaid_patterns:
        patterns = []
        if intel.prepaid_patterns.avg_fulfillment_time_hours:
            patterns.append(f"Avg fulfillment: {intel.prepaid_patterns.avg_fulfillment_time_hours:.1f} hours")
        if intel.prepaid_patterns.common_tags:
            patterns.append(f"Tags: {', '.join(intel.prepaid_patterns.common_tags[:3])}")
        table.add_row(
            "Prepaid",
            str(intel.prepaid_patterns.sample_order_count),
            " | ".join(patterns) if patterns else "No patterns detected",
        )

    if intel.cod_patterns:
        patterns = []
        if intel.cod_patterns.avg_fulfillment_time_hours:
            patterns.append(f"Avg fulfillment: {intel.cod_patterns.avg_fulfillment_time_hours:.1f} hours")
        if intel.cod_patterns.common_tags:
            patterns.append(f"Tags: {', '.join(intel.cod_patterns.common_tags[:3])}")
        table.add_row(
            "COD",
            str(intel.cod_patterns.sample_order_count),
            " | ".join(patterns) if patterns else "No patterns detected",
        )

    if intel.partial_paid_patterns:
        patterns = []
        if intel.partial_paid_patterns.common_tags:
            patterns.append(f"Tags: {', '.join(intel.partial_paid_patterns.common_tags[:3])}")
        table.add_row(
            "Partial Paid",
            str(intel.partial_paid_patterns.sample_order_count),
            " | ".join(patterns) if patterns else "No patterns detected",
        )

    console.print(table)

    # Detected workflows
    if intel.detected_workflows:
        console.print("\n[bold]Detected Workflows:[/bold]")
        for workflow in intel.detected_workflows[:5]:
            console.print(f"  • {workflow}")

    # Installed apps
    if intel.installed_apps:
        console.print("\n[bold]Installed Apps Correlated:[/bold]")
        for app in intel.installed_apps[:5]:
            tags = f" → {', '.join(app.detected_tags[:2])}" if app.detected_tags else ""
            console.print(f"  • {app.name}{tags}")

    # Fulfillment patterns (who fulfilled orders)
    if intel.fulfillment_patterns:
        console.print("\n[bold]Fulfillment Attribution:[/bold]")
        summary = intel.fulfillment_patterns.get("fulfillment_attribution_summary", {})
        if summary.get("staff_members"):
            console.print(f"  • Staff: {', '.join(summary['staff_members'][:5])}")
        if summary.get("apps_used"):
            console.print(f"  • Apps: {', '.join(summary['apps_used'][:5])}")
        if summary.get("carriers"):
            console.print(f"  • Carriers: {', '.join(summary['carriers'][:5])}")
        if summary.get("services"):
            console.print(f"  • Services: {', '.join(summary['services'][:5])}")
        if intel.fulfillment_patterns.get("avg_time_to_fulfillment_hours"):
            console.print(f"  • Avg time to fulfill: {intel.fulfillment_patterns['avg_time_to_fulfillment_hours']:.1f} hours")

    # Key insights
    if intel.llm_insights:
        console.print("\n[bold]Key Insights:[/bold]")
        for insight in intel.llm_insights[:5]:
            console.print(
                f"  • {insight.description} [dim](confidence: {insight.confidence:.0%})[/dim]"
            )

    # End-to-end flows
    if intel.raw_orders_sample:
        flows = extract_end_to_end_flows(intel)
        display_end_to_end_flows(flows)

    console.print()


def present_question_rich(question: IntelligentQuestion) -> List[str]:
    """Present a question using Rich and get merchant's response."""
    console.print(f"\n[dim]{question.context}[/dim]")
    console.print(f"[bold]{question.question}[/bold]\n")

    for i, opt in enumerate(question.options, 1):
        console.print(f"  [{i}] [cyan]{opt.label}[/cyan]")
        console.print(f"      [dim]{opt.description}[/dim]")

    if question.allow_multiple:
        console.print("\n[dim](Select multiple, comma-separated)[/dim]")

    choice = Prompt.ask("\nYour choice", default="1")

    # Parse response
    try:
        if "," in choice:
            indices = [int(c.strip()) - 1 for c in choice.split(",")]
        else:
            indices = [int(choice) - 1]

        selected = [
            question.options[i].id
            for i in indices
            if 0 <= i < len(question.options)
        ]
        return selected if selected else [question.options[0].id]
    except ValueError:
        return [question.options[0].id]


def present_choice_rich(prompt: str, options: List[str]) -> str:
    """Present a choice using Rich."""
    console.print(f"\n{prompt}")
    for i, opt in enumerate(options, 1):
        console.print(f"  [{i}] {opt}")

    choice = Prompt.ask("\nChoose option", choices=[str(i) for i in range(1, len(options) + 1)], default="1")

    try:
        idx = int(choice) - 1
        if 0 <= idx < len(options):
            return options[idx]
    except ValueError:
        pass

    return options[0]


def display_workflows(workflows: dict) -> None:
    """Display generated workflows."""
    console.print("\n")
    console.print("=" * 60)
    console.print("[bold green]YOUR ORDER WORKFLOW[/bold green]")
    console.print("=" * 60)

    for order_type, workflow in workflows.items():
        if isinstance(workflow, dict):
            workflow = MerchantWorkflow(**workflow)

        console.print(f"\n[bold cyan]{order_type.upper()} ORDERS:[/bold cyan]")

        for step in workflow.steps:
            condition = f" [dim](if {step.condition})[/dim]" if step.condition else ""
            duration = f" [dim][{step.duration_hint}][/dim]" if step.duration_hint else ""
            console.print(f"  {step.step_number}. {step.action}{condition}{duration}")
            console.print(f"     [dim]Actor: {step.actor}[/dim]")

        if workflow.apps_involved:
            console.print(f"\n  Apps: {', '.join(workflow.apps_involved)}")
        if workflow.manual_actions:
            console.print(f"  Manual actions: {', '.join(workflow.manual_actions)}")

        console.print(f"  [dim]Confidence: {workflow.confidence:.0%}[/dim]")


@app.command()
def analyze(
    store_url: Optional[str] = typer.Option(None, "--store", "-s", help="Shopify store URL"),
    access_token: Optional[str] = typer.Option(None, "--token", "-t", help="Access token", hide_input=True),
    days: int = typer.Option(7, "--days", "-d", help="Days of order history to analyze"),
    skip_browser: bool = typer.Option(True, "--skip-browser", help="Skip browser inspection"),
    debug: bool = typer.Option(False, "--debug", help="Enable debug logging"),
    output_file: Optional[str] = typer.Option(None, "--output", "-o", help="Save results to file"),
):
    """Analyze merchant's order processing workflow."""

    if debug:
        logging.getLogger().setLevel(logging.DEBUG)

    # Get credentials
    store = store_url or SHOPIFY_STORE_URL
    token = access_token or SHOPIFY_ACCESS_TOKEN

    if not store:
        store = Prompt.ask("Shopify store URL (e.g., mystore.myshopify.com)")
    if not token:
        token = Prompt.ask("Access token", password=True)

    if not store or not token:
        console.print("[red]Store URL and access token are required[/red]")
        raise typer.Exit(1)

    console.print(Panel("🔍 Shopify Order Intelligence Agent", style="bold blue"))

    # Initialize database
    init_db()

    # Import here to avoid circular imports
    from agents.orchestrator import OrchestratorAgent

    # Create orchestrator with Rich presenters
    orchestrator = OrchestratorAgent(
        store_url=store,
        access_token=token,
        question_presenter=present_question_rich,
        choice_presenter=present_choice_rich,
    )

    try:
        # Run analysis
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
        ) as progress:
            task = progress.add_task("Fetching orders via API...", total=None)

            # Phase 1: API Intel
            from agents.api_intel_agent import APIIntelAgent

            api_agent = APIIntelAgent(store_url=store, access_token=token)
            intel = api_agent.run(days=days)

            progress.update(task, description="✓ API analysis complete")

        # Display findings
        display_api_findings(intel)

        # Ask how to proceed
        if not skip_browser:
            choice = present_choice_rich(
                "How would you like to proceed?",
                [
                    "Answer questions based on findings (recommended)",
                    "Browser inspection of Shopify admin",
                    "Both",
                    "Skip (use API data only)",
                ],
            )
        else:
            choice = "Answer questions based on findings (recommended)"

        # Run Q&A
        if "Answer questions" in choice or "Both" in choice:
            console.print("\n" + "=" * 60)
            console.print("[bold blue]QUESTIONS[/bold blue]")
            console.print("=" * 60)

            from agents.merchant_qa_agent import MerchantQAAgent

            qa_agent = MerchantQAAgent(
                findings=intel,
                question_presenter=present_question_rich,
            )
            qa_agent.generate_questions()
            qa_agent.run_qa_session()
            workflows = qa_agent.build_workflows()
        else:
            from tools.analysis_tools import build_workflow_from_selections

            workflows = build_workflow_from_selections(intel, [], None)

        # Display workflows
        display_workflows(workflows)

        # Save results
        if output_file:
            output_path = Path(output_file)
            output_data = {
                "store_url": store,
                "analyzed_at": datetime.now().isoformat(),
                "intel": intel.model_dump(),
                "workflows": {k: v.model_dump() for k, v in workflows.items()},
            }
            output_path.write_text(json.dumps(output_data, indent=2, default=str))
            console.print(f"\n[green]Results saved to: {output_path}[/green]")
        else:
            # Default save location
            reports_dir = Path("intel_reports")
            reports_dir.mkdir(exist_ok=True)
            timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            output_path = reports_dir / f"{store.replace('.', '_')}_{timestamp}.json"
            output_data = {
                "store_url": store,
                "analyzed_at": datetime.now().isoformat(),
                "intel": intel.model_dump(),
                "workflows": {k: v.model_dump() for k, v in workflows.items()},
            }
            output_path.write_text(json.dumps(output_data, indent=2, default=str))
            console.print(f"\n[green]Results saved to: {output_path}[/green]")

    except Exception as e:
        console.print(f"[red]Error: {e}[/red]")
        if debug:
            import traceback

            traceback.print_exc()
        raise typer.Exit(1)


@app.command()
def quick_scan(
    store_url: Optional[str] = typer.Option(None, "--store", "-s", help="Shopify store URL"),
    access_token: Optional[str] = typer.Option(None, "--token", "-t", help="Access token", hide_input=True),
    days: int = typer.Option(7, "--days", "-d", help="Days of order history"),
):
    """Quick scan - API intelligence only, no Q&A."""

    store = store_url or SHOPIFY_STORE_URL
    token = access_token or SHOPIFY_ACCESS_TOKEN

    if not store or not token:
        console.print("[red]Store URL and access token are required[/red]")
        raise typer.Exit(1)

    console.print(Panel("⚡ Quick Scan - API Intelligence Only", style="bold yellow"))

    init_db()

    from agents.api_intel_agent import APIIntelAgent

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        task = progress.add_task("Analyzing orders...", total=None)

        agent = APIIntelAgent(store_url=store, access_token=token)
        intel = agent.run(days=days)

        progress.update(task, description="✓ Analysis complete")

    display_api_findings(intel)


@app.command()
def list_reports(
    store_url: Optional[str] = typer.Option(None, "--store", "-s", help="Filter by store URL"),
):
    """List saved intelligence reports."""
    reports_dir = Path("intel_reports")

    if not reports_dir.exists():
        console.print("[yellow]No reports found[/yellow]")
        return

    files = list(reports_dir.glob("*.json"))
    if store_url:
        files = [f for f in files if store_url.replace(".", "_") in f.name]

    if not files:
        console.print("[yellow]No reports found[/yellow]")
        return

    table = Table(title="Saved Reports")
    table.add_column("File")
    table.add_column("Store")
    table.add_column("Date")

    for f in sorted(files, reverse=True)[:10]:
        try:
            data = json.loads(f.read_text())
            table.add_row(f.name, data.get("store_url", "Unknown"), data.get("analyzed_at", "Unknown"))
        except Exception:
            table.add_row(f.name, "Error reading", "")

    console.print(table)


@app.command()
def show_report(
    report_file: str = typer.Argument(..., help="Report file path"),
):
    """Show a saved intelligence report."""
    path = Path(report_file)

    if not path.exists():
        # Try in intel_reports directory
        path = Path("intel_reports") / report_file

    if not path.exists():
        console.print(f"[red]Report not found: {report_file}[/red]")
        raise typer.Exit(1)

    try:
        data = json.loads(path.read_text())

        console.print(Panel(f"Report: {path.name}", style="bold blue"))
        console.print(f"Store: {data.get('store_url')}")
        console.print(f"Analyzed: {data.get('analyzed_at')}")

        if "intel" in data:
            intel = IntelReport(**data["intel"])
            display_api_findings(intel)

        if "workflows" in data:
            display_workflows(data["workflows"])

    except Exception as e:
        console.print(f"[red]Error reading report: {e}[/red]")
        raise typer.Exit(1)


@app.command()
def browser_observe(
    store_url: Optional[str] = typer.Option(None, "--store", "-s", help="Shopify store URL"),
    email: Optional[str] = typer.Option(None, "--email", "-e", help="Admin email"),
    password: Optional[str] = typer.Option(None, "--password", "-p", help="Admin password", hide_input=True),
    manual_login: bool = typer.Option(False, "--manual-login", "-m", help="Login manually in browser"),
    duration: int = typer.Option(120, "--duration", "-d", help="Observation duration in seconds"),
):
    """
    Stage 2: Browser observation mode.

    Opens a browser and observes as you navigate through your order processing workflow.
    The agent captures network requests, button interactions, and identifies apps being used.

    Usage:
      1. Run this command
      2. Browser opens to Shopify admin
      3. Navigate through your typical order workflow (view orders, fulfill, etc.)
      4. Agent observes and captures what happens
      5. After the duration, agent summarizes findings
    """
    import asyncio

    store = store_url or SHOPIFY_STORE_URL
    admin_email = email or SHOPIFY_ADMIN_EMAIL
    admin_password = password or SHOPIFY_ADMIN_PASSWORD

    if not store:
        store = Prompt.ask("Shopify store URL (e.g., mystore.myshopify.com)")

    if not manual_login:
        if not admin_email:
            admin_email = Prompt.ask("Admin email")
        if not admin_password:
            admin_password = Prompt.ask("Admin password", password=True)

    console.print(Panel("🔍 Browser Observation Mode - Stage 2", style="bold blue"))
    console.print("\n[bold]Instructions:[/bold]")
    console.print("1. Browser will open to Shopify admin")
    console.print("2. Navigate through your typical order processing workflow:")
    console.print("   - View orders list")
    console.print("   - Open an order")
    console.print("   - Process/fulfill an order (or show the buttons you would click)")
    console.print("   - Navigate to any apps you use (Shiprocket, etc.)")
    console.print(f"3. Agent will observe for {duration} seconds")
    console.print("4. Press Ctrl+C when done (or wait for timeout)")
    console.print("\n[yellow]Starting browser...[/yellow]\n")

    async def run_observation():
        try:
            from tools.browser_tools import BrowserIntelligence, PLAYWRIGHT_AVAILABLE

            if not PLAYWRIGHT_AVAILABLE:
                console.print("[red]Playwright not installed. Run: pip install playwright && playwright install[/red]")
                return

            browser = BrowserIntelligence()
            await browser.launch(headless=False)

            # Login
            if manual_login:
                console.print("[yellow]Please login manually in the browser...[/yellow]")
                console.print("[yellow]Navigate to your store admin and orders page[/yellow]")
                admin_url = f"https://{store}/admin/orders"
                await browser.page.goto(admin_url)
                console.print(f"[dim]Target URL: {admin_url}[/dim]")
                console.print("[yellow]Waiting up to 90 seconds for you to login and reach orders...[/yellow]")

                # Wait for login - check for admin dashboard elements
                logged_in = False
                for i in range(90):
                    await asyncio.sleep(1)
                    try:
                        current_url = browser.page.url
                        # Check if we're on the admin orders page
                        if "/admin/orders" in current_url and store in current_url:
                            console.print("[green]✓ Orders page detected![/green]")
                            logged_in = True
                            break
                        # Check if on admin dashboard
                        if "/admin" in current_url and store in current_url:
                            topbar = await browser.page.query_selector("[data-polaris-topbar]")
                            if topbar:
                                console.print("[green]✓ Admin dashboard detected![/green]")
                                logged_in = True
                                break
                    except Exception:
                        pass
                    if i % 15 == 14:
                        console.print(f"[dim]Still waiting... {90-i-1}s remaining. Current: {browser.page.url[:50]}...[/dim]")

                if not logged_in:
                    console.print("[yellow]Timeout waiting for login. Continuing with observation...[/yellow]")
            else:
                console.print("[yellow]Logging in to Shopify admin...[/yellow]")
                success = await browser.login_to_shopify_admin(store, admin_email, admin_password)
                if not success:
                    console.print("[red]Login failed. Try --manual-login flag[/red]")
                    await browser.close()
                    return

            console.print("[green]✓ Logged in successfully[/green]")

            # Start monitoring
            await browser.start_passive_monitoring()
            console.print("[green]✓ Started network monitoring[/green]")

            # Navigate to orders
            await browser.navigate_to_orders()
            console.print("[green]✓ Navigated to orders page[/green]")

            # Initial button scan
            buttons = await browser.scan_action_buttons()
            console.print(f"[green]✓ Detected {len(buttons)} order-related buttons[/green]")

            console.print(f"\n[bold cyan]Now navigate through your workflow. Observing for {duration} seconds...[/bold cyan]")
            console.print("[cyan]Navigate to: Orders → Open an order → Apps (Shiprocket, Unicommerce, etc.)[/cyan]")
            console.print("[dim]Press Ctrl+C when done[/dim]\n")

            # Periodic status updates
            start_time = datetime.now()
            last_request_count = 0
            last_url = ""

            try:
                while (datetime.now() - start_time).seconds < duration:
                    await asyncio.sleep(3)

                    # Track page changes
                    current_url = browser.page.url if browser.page else ""

                    # Skip login pages silently
                    from tools.browser_tools import is_login_page, detect_third_party_app
                    if is_login_page(current_url):
                        continue

                    # Detect page change
                    if current_url != last_url:
                        page_info = await browser.track_current_page()
                        if page_info:
                            if page_info.get("app"):
                                app_name = page_info["app"]["name"]
                                console.print(f"[green]  🔗 Entered app: {app_name} ({page_info['app']['category']})[/green]")
                                # Scan buttons in the app
                                app_buttons = await browser.scan_app_buttons()
                                if app_buttons:
                                    console.print(f"[dim]     Found {len(app_buttons)} buttons in {app_name}[/dim]")
                            elif page_info.get("is_shopify_admin"):
                                console.print(f"[dim]  📄 Shopify Admin page[/dim]")
                        last_url = current_url

                    # Update stats (less frequently)
                    current_requests = len(browser.captured_requests)
                    new_requests = current_requests - last_request_count

                    if new_requests > 10:  # Only show if significant activity
                        console.print(f"[dim]  📡 +{new_requests} requests (total: {current_requests})[/dim]")
                    last_request_count = current_requests

                    # Check current page for buttons
                    from tools.browser_tools import detect_page_type, PageType
                    page_type = await detect_page_type(browser.page)
                    if page_type == PageType.ORDER_CONTENT:
                        new_buttons = await browser.scan_action_buttons()
                        if new_buttons and len(new_buttons) != len(buttons):
                            console.print(f"[dim]  🔘 Found {len(new_buttons)} order buttons[/dim]")
                            buttons = new_buttons

            except KeyboardInterrupt:
                console.print("\n[yellow]Observation stopped by user[/yellow]")

            # Generate summary
            console.print("\n[bold]Generating observation summary...[/bold]\n")

            qa_context = await browser.generate_qa_context()

            # Display results
            console.print("=" * 60)
            console.print("[bold green]BROWSER OBSERVATION FINDINGS[/bold green]")
            console.print("=" * 60)

            # Network summary
            total_requests = len(browser.captured_requests)
            order_related = len([r for r in browser.captured_requests
                               if any(s in r.url.lower() for s in ["order", "fulfillment", "shipment"])])
            console.print(f"\n[bold]Network Activity:[/bold]")
            console.print(f"  • Total requests captured: {total_requests}")
            console.print(f"  • Order-related requests: {order_related}")

            # === THIRD-PARTY APPS VISITED ===
            apps_summary = browser.get_visited_apps_summary()
            if apps_summary:
                console.print(f"\n[bold cyan]━━━ THIRD-PARTY APPS VISITED ━━━[/bold cyan]")
                for app_name, app_data in apps_summary.items():
                    console.print(f"\n[bold yellow]📦 {app_name}[/bold yellow] ({app_data['category']})")
                    console.print(f"   Pages visited: {app_data['pages_visited']}")
                    console.print(f"   API requests: {app_data['total_requests']}")

                    if app_data.get("buttons_found"):
                        console.print(f"   [bold]Actions available:[/bold]")
                        for btn in app_data["buttons_found"][:10]:
                            console.print(f"     • [{btn['purpose']}] {btn['text'][:40]}")
            else:
                console.print(f"\n[yellow]No third-party apps visited during observation[/yellow]")
                console.print("[dim]Try navigating to Shiprocket, Unicommerce, or other apps[/dim]")

            # Third-party API calls detected
            third_party = browser.get_third_party_api_calls()
            if third_party:
                console.print(f"\n[bold]Third-Party API Calls Detected:[/bold]")
                seen_apps = set()
                for call in third_party:
                    if call.app_name not in seen_apps and call.app_name != "Unknown":
                        console.print(f"  • {call.app_name} ({call.purpose})")
                        seen_apps.add(call.app_name)

            # Shopify Admin buttons
            final_buttons = await browser.scan_action_buttons()
            if final_buttons:
                console.print(f"\n[bold]Shopify Admin Buttons Detected:[/bold]")
                by_purpose = browser.categorize_buttons(final_buttons)
                for purpose, btns in by_purpose.items():
                    btn_texts = [b.text[:30] for b in btns[:3]]
                    console.print(f"  • {purpose}: {', '.join(btn_texts)}")

            # Patterns detected
            if qa_context.summary_for_llm and qa_context.summary_for_llm.patterns_detected:
                console.print(f"\n[bold]Workflow Patterns Detected:[/bold]")
                for pattern in qa_context.summary_for_llm.patterns_detected:
                    pattern_display = pattern.replace("_", " ").title()
                    console.print(f"  • {pattern_display}")

            # Suggested questions
            if qa_context.suggested_questions:
                console.print(f"\n[bold]Suggested Follow-up Questions:[/bold]")
                for q in qa_context.suggested_questions:
                    console.print(f"  • {q}")

            # Take screenshot (if browser still open)
            try:
                screenshot_path = f"intel_reports/browser_observation_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
                Path("intel_reports").mkdir(exist_ok=True)
                await browser.screenshot_with_annotations(screenshot_path)
                console.print(f"\n[green]Screenshot saved: {screenshot_path}[/green]")
            except Exception as e:
                console.print(f"\n[yellow]Could not save screenshot (browser may have been closed): {e}[/yellow]")

            try:
                await browser.close()
            except Exception:
                pass
            console.print("\n[green]✓ Browser observation complete[/green]")

        except ImportError as e:
            console.print(f"[red]Import error: {e}[/red]")
            console.print("[yellow]Install playwright: pip install playwright && playwright install[/yellow]")
        except Exception as e:
            console.print(f"[red]Error: {e}[/red]")
            import traceback
            traceback.print_exc()

    asyncio.run(run_observation())


@app.command()
def browser_quick(
    store_url: Optional[str] = typer.Option(None, "--store", "-s", help="Shopify store URL"),
):
    """
    Quick browser inspection - just detect buttons and network on orders page.
    No login required if you're already logged in via browser.
    """
    import asyncio

    store = store_url or SHOPIFY_STORE_URL
    if not store:
        store = Prompt.ask("Shopify store URL")

    console.print(Panel("⚡ Quick Browser Inspection", style="bold yellow"))

    async def run_quick():
        try:
            from tools.browser_tools import BrowserIntelligence, PLAYWRIGHT_AVAILABLE

            if not PLAYWRIGHT_AVAILABLE:
                console.print("[red]Playwright not installed[/red]")
                return

            browser = BrowserIntelligence()
            await browser.launch(headless=False)

            console.print("[yellow]Opening Shopify admin - please login if needed...[/yellow]")
            await browser.page.goto(f"https://{store}/admin/orders")

            console.print("[yellow]Waiting for orders page to load (30s timeout)...[/yellow]")
            # Wait for orders page to load
            for i in range(30):
                await asyncio.sleep(1)
                try:
                    # Check for order-related content
                    page_text = await browser.page.inner_text("body")
                    if "order" in page_text.lower() and ("fulfillment" in page_text.lower() or "#" in page_text):
                        console.print("[green]✓ Orders page loaded![/green]")
                        break
                except Exception:
                    pass

            await browser.start_passive_monitoring()
            await asyncio.sleep(3)  # Brief capture

            buttons = await browser.scan_action_buttons()

            console.print(f"\n[bold]Detected {len(buttons)} order-related buttons:[/bold]")
            for btn in buttons[:15]:
                console.print(f"  • [{btn.likely_purpose}] {btn.text[:50]}")

            third_party = browser.get_third_party_api_calls()
            if third_party:
                console.print(f"\n[bold]Third-party calls:[/bold]")
                for call in third_party[:5]:
                    console.print(f"  • {call.app_name}: {call.endpoint[:60]}")

            await browser.close()

        except Exception as e:
            console.print(f"[red]Error: {e}[/red]")

    asyncio.run(run_quick())


@app.command()
def version():
    """Show version information."""
    console.print("Shopify Order Intelligence Agent v0.1.0")
    console.print("Built with: Strands Agents SDK, Claude API, Playwright")


if __name__ == "__main__":
    app()
