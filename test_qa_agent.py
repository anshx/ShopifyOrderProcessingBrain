#!/usr/bin/env python3
"""
Test Merchant Q&A Agent independently.

Run: python test_qa_agent.py [command]
"""

import json
import sys
from pathlib import Path
from typing import List

import typer
from rich.console import Console
from rich.prompt import Prompt
from rich.table import Table

sys.path.insert(0, str(Path(__file__).parent))

from models.schemas import (
    IntelligentQuestion,
    IntelReport,
    InstalledApp,
    LLMInferredInsight,
    OrderPattern,
    QuestionResponse,
)

app = typer.Typer()
console = Console()


def create_mock_findings() -> IntelReport:
    """Create mock findings for testing."""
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
            InstalledApp(name="AddressValidator Pro", category="verification"),
        ],
        llm_insights=[
            LLMInferredInsight(
                insight_type="tag_meaning",
                description="'ivr-done' tag indicates IVR confirmation call was completed",
                evidence=["Tag appears on 78% of COD orders", "Exotel app is installed"],
                confidence=0.87,
                related_app="Exotel",
                affects_order_types=["cod"],
            ),
            LLMInferredInsight(
                insight_type="workflow_step",
                description="COD orders go through IVR confirmation before fulfillment",
                evidence=["ivr-done tag precedes fulfillment", "4-6 hour delay on COD"],
                confidence=0.82,
                affects_order_types=["cod"],
            ),
            LLMInferredInsight(
                insight_type="app_correlation",
                description="Shiprocket handles fulfillment for both COD and prepaid",
                evidence=["Shiprocket tags on fulfilled orders", "Single fulfillment app"],
                confidence=0.90,
                related_app="Shiprocket",
                affects_order_types=["all"],
            ),
        ],
        detected_workflows=[
            "IVR confirmation for COD orders",
            "Address verification flow exists",
            "Single fulfillment app (Shiprocket)",
        ],
    )


def mock_question_presenter(question: IntelligentQuestion) -> List[str]:
    """Present question and get response for testing."""
    console.print(f"\n[dim]{question.context}[/dim]")
    console.print(f"[bold]{question.question}[/bold]\n")

    for i, opt in enumerate(question.options, 1):
        console.print(f"  [{i}] [cyan]{opt.label}[/cyan]")
        console.print(f"      [dim]{opt.description}[/dim]")

    if question.allow_multiple:
        console.print("\n[dim](Select multiple, comma-separated)[/dim]")

    choice = Prompt.ask("Your choice", default="1")

    try:
        if "," in choice:
            indices = [int(c.strip()) - 1 for c in choice.split(",")]
        else:
            indices = [int(choice) - 1]

        return [
            question.options[i].id
            for i in indices
            if 0 <= i < len(question.options)
        ]
    except (ValueError, IndexError):
        return [question.options[0].id]


@app.command()
def test_question_generation():
    """Test question generation from mock findings."""
    console.print("[bold]Testing: Question Generation[/bold]")

    from tools.analysis_tools import generate_questions_from_findings

    mock_findings = create_mock_findings()
    questions = generate_questions_from_findings(mock_findings)

    console.print(f"\n✓ Generated {len(questions)} questions")

    for i, q in enumerate(questions, 1):
        console.print(f"\n[bold cyan]Question {i}:[/bold cyan] {q.question}")
        console.print(f"[dim]Context: {q.context}[/dim]")
        for j, opt in enumerate(q.options, 1):
            console.print(f"  [{j}] {opt.label}")
            console.print(f"      [dim]{opt.description}[/dim]")


@app.command()
def test_interactive_qa():
    """Test interactive Q&A flow."""
    console.print("[bold]Testing: Interactive Q&A[/bold]")

    from agents.merchant_qa_agent import MerchantQAAgent

    mock_findings = create_mock_findings()
    qa_agent = MerchantQAAgent(
        findings=mock_findings,
        question_presenter=mock_question_presenter,
    )

    qa_agent.generate_questions()
    console.print(f"\nGenerated {len(qa_agent.questions)} questions")

    responses = qa_agent.run_qa_session()
    console.print(f"\n✓ Collected {len(responses)} responses")

    table = Table(title="Responses")
    table.add_column("Question ID")
    table.add_column("Selected Options")

    for r in responses:
        table.add_row(r.question_id, ", ".join(r.selected_option_ids))

    console.print(table)


@app.command()
def test_workflow_building():
    """Test workflow building from responses."""
    console.print("[bold]Testing: Workflow Building[/bold]")

    from tools.analysis_tools import build_workflow_from_selections

    mock_findings = create_mock_findings()

    # Mock responses
    mock_responses = [
        QuestionResponse(
            question_id="cod_confirm",
            selected_option_ids=["cod_ivr"],
        ),
        QuestionResponse(
            question_id="address_update",
            selected_option_ids=["addr_ivr"],
        ),
    ]

    workflows = build_workflow_from_selections(mock_findings, mock_responses)

    console.print(f"\n✓ Built {len(workflows)} workflows")

    for order_type, workflow in workflows.items():
        console.print(f"\n[bold cyan]{order_type.upper()} WORKFLOW:[/bold cyan]")
        console.print(workflow.to_markdown())


@app.command()
def test_full_qa_flow():
    """Test complete Q&A flow with workflow building."""
    console.print("[bold]Testing: Full Q&A Flow[/bold]")

    from agents.merchant_qa_agent import MerchantQAAgent

    mock_findings = create_mock_findings()
    qa_agent = MerchantQAAgent(
        findings=mock_findings,
        question_presenter=mock_question_presenter,
    )

    # Generate and run Q&A
    qa_agent.generate_questions()
    qa_agent.run_qa_session()

    # Build workflows
    workflows = qa_agent.build_workflows()

    console.print("\n" + "=" * 60)
    console.print("[bold green]GENERATED WORKFLOWS[/bold green]")
    console.print("=" * 60)

    for order_type, workflow in workflows.items():
        console.print(f"\n[bold cyan]{order_type.upper()} ORDERS:[/bold cyan]")
        for step in workflow.steps:
            console.print(f"  {step.step_number}. {step.action}")
            console.print(f"     [dim]Actor: {step.actor}[/dim]")

        if workflow.apps_involved:
            console.print(f"\n  Apps: {', '.join(workflow.apps_involved)}")
        console.print(f"  [dim]Confidence: {workflow.confidence:.0%}[/dim]")


@app.command()
def test_from_file(
    findings_file: str = typer.Argument(..., help="Path to findings JSON file"),
):
    """Test Q&A with findings from file."""
    console.print(f"[bold]Testing: Q&A from file ({findings_file})[/bold]")

    path = Path(findings_file)
    if not path.exists():
        console.print(f"[red]File not found: {findings_file}[/red]")
        raise typer.Exit(1)

    data = json.loads(path.read_text())

    # Handle both raw intel and wrapped report formats
    if "intel" in data:
        findings = IntelReport(**data["intel"])
    else:
        findings = IntelReport(**data)

    from agents.merchant_qa_agent import MerchantQAAgent

    qa_agent = MerchantQAAgent(
        findings=findings,
        question_presenter=mock_question_presenter,
    )

    qa_agent.generate_questions()
    console.print(f"\nGenerated {len(qa_agent.questions)} questions based on real findings")

    qa_agent.run_qa_session()
    workflows = qa_agent.build_workflows()

    console.print("\n" + "=" * 60)
    for order_type, workflow in workflows.items():
        console.print(f"\n[bold]{order_type.upper()}:[/bold]")
        console.print(workflow.to_markdown())


@app.command()
def test_default_questions():
    """Test default question generation (fallback)."""
    console.print("[bold]Testing: Default Questions[/bold]")

    from tools.analysis_tools import _get_default_questions

    mock_findings = create_mock_findings()
    questions = _get_default_questions(mock_findings)

    console.print(f"\n✓ Generated {len(questions)} default questions")

    for q in questions:
        console.print(f"\n[bold]{q.question}[/bold]")
        for i, opt in enumerate(q.options, 1):
            console.print(f"  [{i}] {opt.label}: {opt.description}")


@app.command()
def test_option_implies():
    """Test that option implications are captured."""
    console.print("[bold]Testing: Option Implications[/bold]")

    from tools.analysis_tools import generate_questions_from_findings

    mock_findings = create_mock_findings()
    questions = generate_questions_from_findings(mock_findings)

    for q in questions:
        console.print(f"\n[bold]{q.question}[/bold]")
        for opt in q.options:
            if opt.implies:
                console.print(f"  [{opt.label}] implies: {', '.join(opt.implies)}")


if __name__ == "__main__":
    app()
