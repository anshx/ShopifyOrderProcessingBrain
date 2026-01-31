#!/usr/bin/env python3
"""
End-to-end test for the complete order intelligence flow.

Run: python test_e2e.py [command]
"""

import json
import sys
from pathlib import Path
from typing import List

import typer
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table

sys.path.insert(0, str(Path(__file__).parent))

from config import SHOPIFY_ACCESS_TOKEN, SHOPIFY_STORE_URL
from models.database import init_db
from models.schemas import (
    IntelligentQuestion,
    IntelReport,
    InstalledApp,
    LLMInferredInsight,
    MerchantWorkflow,
    OrderPattern,
)

app = typer.Typer()
console = Console()


def create_mock_api_intel() -> IntelReport:
    """Create mock API intelligence for testing."""
    return IntelReport(
        store_url="test-store.myshopify.com",
        total_orders_analyzed=150,
        prepaid_patterns=OrderPattern(
            payment_type="prepaid",
            common_tags=["priority", "express"],
            avg_fulfillment_time_hours=2.5,
            sample_order_count=80,
        ),
        cod_patterns=OrderPattern(
            payment_type="cod",
            common_tags=["cod-confirmed", "ivr-done", "callback-required"],
            avg_fulfillment_time_hours=6.0,
            has_address_modifications=True,
            sample_order_count=55,
        ),
        partial_paid_patterns=OrderPattern(
            payment_type="partial_paid",
            common_tags=["deposit-received", "balance-pending"],
            sample_order_count=15,
        ),
        installed_apps=[
            InstalledApp(name="Shiprocket", category="fulfillment"),
            InstalledApp(name="Exotel", category="communication"),
            InstalledApp(name="Delhivery", category="fulfillment"),
        ],
        llm_insights=[
            LLMInferredInsight(
                insight_type="workflow_step",
                description="COD orders go through IVR confirmation before fulfillment",
                confidence=0.85,
                affects_order_types=["cod"],
            ),
            LLMInferredInsight(
                insight_type="app_correlation",
                description="Shiprocket handles 60% of fulfillments, Delhivery 40%",
                confidence=0.80,
                affects_order_types=["all"],
            ),
        ],
        detected_workflows=[
            "IVR confirmation for COD orders",
            "Multiple fulfillment apps in use",
        ],
    )


def create_mock_browser_intel():
    """Create mock browser intelligence for testing."""
    from models.schemas import BrowserQAContext, BrowserSummaryForLLM

    return BrowserQAContext(
        detected_buttons=[],
        passive_network_calls=[],
        third_party_services_detected=["Shiprocket", "Exotel"],
        suggested_questions=["How do you handle failed IVR calls?"],
        summary_for_llm=BrowserSummaryForLLM(
            external_services_detected=[
                {"domain": "shiprocket.com", "purpose": "fulfillment_api"},
                {"domain": "exotel.com", "purpose": "ivr_calls"},
            ],
            action_buttons_found=[
                {"text": "Confirm Order", "purpose": "confirmation"},
                {"text": "Ship with Shiprocket", "purpose": "fulfillment"},
            ],
            patterns_detected=[
                "ivr_confirmation_service_detected",
                "multiple_fulfillment_options_available",
            ],
        ),
    )


def mock_question_presenter(question: IntelligentQuestion) -> List[str]:
    """Present question for testing."""
    console.print(f"\n[dim]{question.context}[/dim]")
    console.print(f"[bold]{question.question}[/bold]\n")

    for i, opt in enumerate(question.options, 1):
        console.print(f"  [{i}] [cyan]{opt.label}[/cyan]")

    choice = Prompt.ask("Your choice", default="1")

    try:
        idx = int(choice) - 1
        return [question.options[idx].id]
    except (ValueError, IndexError):
        return [question.options[0].id]


def auto_select_first(question: IntelligentQuestion) -> List[str]:
    """Auto-select first option for automated testing."""
    console.print(f"[dim]Auto-selecting: {question.options[0].label}[/dim]")
    return [question.options[0].id]


@app.command()
def test_mock_flow():
    """Test complete flow with MOCK data."""
    console.print(Panel("🧪 E2E Test - MOCK Data", style="bold yellow"))

    init_db()

    # Load mock intel
    api_intel = create_mock_api_intel()
    browser_intel = create_mock_browser_intel()

    console.print(f"✓ Loaded mock API intel: {api_intel.total_orders_analyzed} orders")
    console.print(f"✓ Loaded mock browser intel: {len(browser_intel.third_party_services_detected)} services")

    # Merge intel
    from tools.analysis_tools import merge_intel

    combined = merge_intel(api_intel, browser_intel)
    console.print(f"✓ Combined intel: {len(combined.llm_insights)} insights")

    # Generate questions
    from tools.analysis_tools import generate_questions_from_findings

    questions = generate_questions_from_findings(combined, browser_intel)
    console.print(f"✓ Generated {len(questions)} questions")

    # Auto-select first option for each question
    from models.schemas import QuestionResponse

    responses = [
        QuestionResponse(question_id=q.id, selected_option_ids=[q.options[0].id])
        for q in questions
    ]
    console.print(f"✓ Auto-selected responses for testing")

    # Build workflow
    from tools.analysis_tools import build_workflow_from_selections

    workflows = build_workflow_from_selections(combined, responses, browser_intel)
    console.print(f"✓ Built {len(workflows)} workflows")

    # Display results
    console.print("\n" + "=" * 60)
    console.print("[bold green]GENERATED WORKFLOWS[/bold green]")
    console.print("=" * 60)

    for order_type, workflow in workflows.items():
        console.print(f"\n[bold cyan]{order_type.upper()}:[/bold cyan]")
        console.print(workflow.to_markdown())


@app.command()
def test_real_flow(
    store_url: str = typer.Option(SHOPIFY_STORE_URL, "--store", "-s"),
    access_token: str = typer.Option(SHOPIFY_ACCESS_TOKEN, "--token", "-t"),
    days: int = typer.Option(7, "--days", "-d"),
    auto: bool = typer.Option(False, "--auto", help="Auto-select first option"),
):
    """Test complete flow with REAL Shopify data."""
    console.print(Panel("🔍 E2E Test - REAL Data", style="bold green"))

    if not store_url or not access_token:
        console.print("[red]Store URL and access token required for real test[/red]")
        raise typer.Exit(1)

    init_db()

    # Run API intel
    console.print("\n[bold]Phase 1: API Intelligence[/bold]")
    from agents.api_intel_agent import APIIntelAgent

    api_agent = APIIntelAgent(store_url=store_url, access_token=access_token)
    api_intel = api_agent.run(days=days)

    console.print(f"✓ Analyzed {api_intel.total_orders_analyzed} orders")
    console.print(f"✓ Found {len(api_intel.installed_apps)} apps")
    console.print(f"✓ Generated {len(api_intel.llm_insights)} insights")

    # Generate and run Q&A
    console.print("\n[bold]Phase 2: Merchant Q&A[/bold]")
    from agents.merchant_qa_agent import MerchantQAAgent

    presenter = auto_select_first if auto else mock_question_presenter
    qa_agent = MerchantQAAgent(
        findings=api_intel,
        question_presenter=presenter,
    )

    qa_agent.generate_questions()
    console.print(f"✓ Generated {len(qa_agent.questions)} questions")

    qa_agent.run_qa_session()
    console.print(f"✓ Collected {len(qa_agent.responses)} responses")

    # Build workflows
    console.print("\n[bold]Phase 3: Build Workflows[/bold]")
    workflows = qa_agent.build_workflows()
    console.print(f"✓ Built {len(workflows)} workflows")

    # Display results
    console.print("\n" + "=" * 60)
    console.print("[bold green]YOUR ORDER WORKFLOW[/bold green]")
    console.print("=" * 60)

    for order_type, workflow in workflows.items():
        console.print(f"\n[bold cyan]{order_type.upper()}:[/bold cyan]")
        for step in workflow.steps:
            console.print(f"  {step.step_number}. {step.action}")
            console.print(f"     [dim]Actor: {step.actor}[/dim]")

        if workflow.apps_involved:
            console.print(f"\n  Apps: {', '.join(workflow.apps_involved)}")
        console.print(f"  [dim]Confidence: {workflow.confidence:.0%}[/dim]")

    # Save results
    reports_dir = Path("intel_reports")
    reports_dir.mkdir(exist_ok=True)
    output_file = reports_dir / f"e2e_test_{store_url.replace('.', '_')}.json"

    output_data = {
        "store_url": store_url,
        "intel": api_intel.model_dump(),
        "workflows": {k: v.model_dump() for k, v in workflows.items()},
    }
    output_file.write_text(json.dumps(output_data, indent=2, default=str))
    console.print(f"\n[green]Results saved to: {output_file}[/green]")


@app.command()
def test_orchestrator_mock():
    """Test orchestrator with mock data."""
    console.print(Panel("🎭 Orchestrator Test - MOCK", style="bold blue"))

    init_db()

    # Create mock intel
    api_intel = create_mock_api_intel()

    # Test merging
    browser_intel = create_mock_browser_intel()

    from tools.analysis_tools import merge_intel

    merged = merge_intel(api_intel, browser_intel)

    console.print(f"✓ Merged intel:")
    console.print(f"  - Apps: {len(merged.installed_apps)}")
    console.print(f"  - Insights: {len(merged.llm_insights)}")
    console.print(f"  - Detected workflows: {len(merged.detected_workflows)}")

    # Build workflows
    from tools.analysis_tools import build_workflow_from_selections

    workflows = build_workflow_from_selections(merged, [], browser_intel)

    for order_type, workflow in workflows.items():
        console.print(f"\n[bold]{order_type}:[/bold]")
        console.print(f"  Steps: {len(workflow.steps)}")
        console.print(f"  Confidence: {workflow.confidence:.0%}")


@app.command()
def test_database():
    """Test database operations."""
    console.print("[bold]Testing: Database Operations[/bold]")

    init_db()

    from models.database import save_intel_report, get_latest_intel_report, save_workflow

    # Test saving intel report
    mock_intel = create_mock_api_intel()
    report_id = save_intel_report("test-store.myshopify.com", mock_intel.model_dump_json())
    console.print(f"✓ Saved intel report with ID: {report_id}")

    # Test retrieving
    latest = get_latest_intel_report("test-store.myshopify.com")
    if latest:
        console.print(f"✓ Retrieved latest report: {latest.id}")

    # Test saving workflow
    from models.schemas import WorkflowStep

    test_workflow = MerchantWorkflow(
        order_type="test",
        steps=[WorkflowStep(step_number=1, action="Test", actor="system")],
        confidence=0.5,
    )
    workflow_id = save_workflow(
        "test-store.myshopify.com", "test", test_workflow.model_dump_json()
    )
    console.print(f"✓ Saved workflow with ID: {workflow_id}")


@app.command()
def benchmark(
    iterations: int = typer.Option(3, "--iterations", "-n"),
):
    """Benchmark question generation and workflow building."""
    import time

    console.print(f"[bold]Benchmarking: {iterations} iterations[/bold]")

    from tools.analysis_tools import (
        generate_questions_from_findings,
        build_workflow_from_selections,
    )

    mock_intel = create_mock_api_intel()

    # Benchmark question generation
    start = time.time()
    for _ in range(iterations):
        questions = generate_questions_from_findings(mock_intel)
    q_time = (time.time() - start) / iterations
    console.print(f"Question generation: {q_time:.2f}s avg")

    # Benchmark workflow building
    from models.schemas import QuestionResponse

    responses = [
        QuestionResponse(question_id=q.id, selected_option_ids=[q.options[0].id])
        for q in questions
    ]

    start = time.time()
    for _ in range(iterations):
        workflows = build_workflow_from_selections(mock_intel, responses)
    w_time = (time.time() - start) / iterations
    console.print(f"Workflow building: {w_time:.2f}s avg")

    console.print(f"\nTotal per run: {q_time + w_time:.2f}s")


if __name__ == "__main__":
    app()
