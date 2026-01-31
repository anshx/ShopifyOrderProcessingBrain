"""Orchestrator Agent - Coordinates all sub-agents for order intelligence."""

import json
import logging
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

# Strands SDK is optional - graceful fallback if not installed
try:
    from strands import Agent, tool
    STRANDS_AVAILABLE = True
except ImportError:
    STRANDS_AVAILABLE = False
    # Define dummy decorators
    def tool(func):
        return func
    Agent = None

from config import (
    ANTHROPIC_API_KEY,
    SHOPIFY_ACCESS_TOKEN,
    SHOPIFY_ADMIN_EMAIL,
    SHOPIFY_ADMIN_PASSWORD,
    SHOPIFY_STORE_URL,
)
from models.database import save_intel_report, save_workflow
from models.schemas import (
    BrowserQAContext,
    IntelligentQuestion,
    IntelReport,
    MerchantWorkflow,
    QuestionResponse,
)
from tools.analysis_tools import merge_intel

from .api_intel_agent import APIIntelAgent
from .browser_intel_agent import BrowserIntelAgent
from .merchant_qa_agent import MerchantQAAgent

logger = logging.getLogger(__name__)


class OrchestratorAgent:
    """
    Orchestrator agent that coordinates the intelligence gathering workflow.

    Flow:
    1. Always run API Intelligence first
    2. Ask merchant how to proceed (Q&A only, Browser + Q&A, or skip)
    3. Run selected sub-agents
    4. Build and save final workflow
    """

    def __init__(
        self,
        store_url: Optional[str] = None,
        access_token: Optional[str] = None,
        admin_email: Optional[str] = None,
        admin_password: Optional[str] = None,
        question_presenter: Optional[Callable[[IntelligentQuestion], List[str]]] = None,
        choice_presenter: Optional[Callable[[str, List[str]], str]] = None,
    ):
        """
        Initialize the orchestrator.

        Args:
            store_url: Shopify store URL
            access_token: API access token
            admin_email: Admin email for browser automation
            admin_password: Admin password for browser automation
            question_presenter: Function to present Q&A questions
            choice_presenter: Function to present workflow choices
        """
        self.store_url = store_url or SHOPIFY_STORE_URL
        self.access_token = access_token or SHOPIFY_ACCESS_TOKEN
        self.admin_email = admin_email or SHOPIFY_ADMIN_EMAIL
        self.admin_password = admin_password or SHOPIFY_ADMIN_PASSWORD

        self.question_presenter = question_presenter
        self.choice_presenter = choice_presenter or self._default_choice_presenter

        # State
        self.api_intel: Optional[IntelReport] = None
        self.browser_intel: Optional[BrowserQAContext] = None
        self.merged_intel: Optional[IntelReport] = None
        self.workflows: Dict[str, MerchantWorkflow] = {}

    def _default_choice_presenter(self, prompt: str, options: List[str]) -> str:
        """Default choice presenter."""
        print(f"\n{prompt}")
        for i, opt in enumerate(options, 1):
            print(f"  [{i}] {opt}")

        choice = input("Your choice: ").strip()
        try:
            idx = int(choice) - 1
            if 0 <= idx < len(options):
                return options[idx]
        except ValueError:
            pass

        return options[0]  # Default to first option

    def run(self, days: int = 7, skip_browser: bool = False) -> Dict[str, MerchantWorkflow]:
        """
        Run the full orchestrated workflow.

        Args:
            days: Days of order history to analyze
            skip_browser: Skip browser intelligence (faster)

        Returns:
            Dictionary of workflows by order type
        """
        logger.info("Starting orchestrated order intelligence gathering")

        # Phase 1: Always run API Intelligence
        logger.info("=" * 50)
        logger.info("PHASE 1: API Intelligence")
        logger.info("=" * 50)
        self._run_api_intel(days=days)

        # Phase 2: Ask merchant how to proceed
        logger.info("\n" + "=" * 50)
        logger.info("PHASE 2: Choose Next Steps")
        logger.info("=" * 50)

        if skip_browser:
            choice = "Q&A only"
        else:
            choice = self._ask_merchant_choice()

        # Phase 3: Run selected flow
        logger.info("\n" + "=" * 50)
        logger.info(f"PHASE 3: {choice}")
        logger.info("=" * 50)

        if choice == "Q&A only":
            self._run_qa_only()
        elif choice == "Browser inspection + Q&A":
            self._run_browser_then_qa()
        elif choice == "Both in parallel":
            self._run_both_parallel()
        else:
            logger.info("Skipping additional intelligence gathering")
            self._build_workflows_from_api_only()

        # Phase 4: Save results
        logger.info("\n" + "=" * 50)
        logger.info("PHASE 4: Saving Results")
        logger.info("=" * 50)
        self._save_results()

        return self.workflows

    def _run_api_intel(self, days: int = 7) -> None:
        """Run API intelligence gathering."""
        api_agent = APIIntelAgent(
            store_url=self.store_url,
            access_token=self.access_token,
        )
        self.api_intel = api_agent.run(days=days)

        # Log summary
        logger.info(f"Analyzed {self.api_intel.total_orders_analyzed} orders")
        logger.info(f"Found {len(self.api_intel.installed_apps)} apps")
        logger.info(f"Generated {len(self.api_intel.llm_insights)} insights")

        if self.api_intel.prepaid_patterns:
            logger.info(f"Prepaid orders: {self.api_intel.prepaid_patterns.sample_order_count}")
        if self.api_intel.cod_patterns:
            logger.info(f"COD orders: {self.api_intel.cod_patterns.sample_order_count}")
        if self.api_intel.partial_paid_patterns:
            logger.info(f"Partial paid orders: {self.api_intel.partial_paid_patterns.sample_order_count}")

    def _ask_merchant_choice(self) -> str:
        """Ask merchant how to proceed."""
        options = [
            "Q&A only",
            "Browser inspection + Q&A",
            "Both in parallel",
            "Skip (use API data only)",
        ]

        prompt = """
Based on the API findings, how would you like to proceed?

- Q&A only: Answer a few questions to clarify your workflow (fastest)
- Browser inspection + Q&A: Inspect Shopify admin + answer questions (more detailed)
- Both in parallel: Run browser inspection while answering questions
- Skip: Generate workflow from API data only (may be less accurate)

Choose an option:"""

        return self.choice_presenter(prompt, options)

    def _run_qa_only(self) -> None:
        """Run Q&A session only."""
        if not self.api_intel:
            raise ValueError("API intel not available")

        qa_agent = MerchantQAAgent(
            findings=self.api_intel,
            question_presenter=self.question_presenter,
        )

        qa_agent.generate_questions()
        qa_agent.run_qa_session()
        self.workflows = qa_agent.build_workflows()

    def _run_browser_then_qa(self) -> None:
        """Run browser inspection, then Q&A."""
        if not self.api_intel:
            raise ValueError("API intel not available")

        # Run browser intel
        browser_agent = BrowserIntelAgent(
            store_url=self.store_url,
            email=self.admin_email,
            password=self.admin_password,
        )

        try:
            self.browser_intel = browser_agent.run_sync(headless=False)
            logger.info(f"Detected {len(self.browser_intel.detected_buttons)} buttons")
            logger.info(f"Found {len(self.browser_intel.third_party_services_detected)} services")
        except Exception as e:
            logger.error(f"Browser intel failed: {e}")
            logger.info("Continuing with Q&A only")
            self.browser_intel = None

        # Merge intel
        self.merged_intel = merge_intel(self.api_intel, self.browser_intel)

        # Run Q&A with merged context
        qa_agent = MerchantQAAgent(
            findings=self.merged_intel,
            browser_context=self.browser_intel,
            question_presenter=self.question_presenter,
        )

        qa_agent.generate_questions()
        qa_agent.run_qa_session()
        self.workflows = qa_agent.build_workflows()

    def _run_both_parallel(self) -> None:
        """Run browser inspection and Q&A in parallel (simplified: sequential for now)."""
        # For simplicity, run sequentially
        # True parallel would require async/threading
        self._run_browser_then_qa()

    def _build_workflows_from_api_only(self) -> None:
        """Build workflows from API data only."""
        if not self.api_intel:
            raise ValueError("API intel not available")

        from tools.analysis_tools import build_workflow_from_selections

        # Build with empty responses
        self.workflows = build_workflow_from_selections(
            self.api_intel,
            [],  # No Q&A responses
            None,
        )

    def _save_results(self) -> None:
        """Save results to database."""
        # Save intel report
        if self.merged_intel:
            intel_json = self.merged_intel.model_dump_json()
        elif self.api_intel:
            intel_json = self.api_intel.model_dump_json()
        else:
            logger.warning("No intel to save")
            return

        try:
            report_id = save_intel_report(self.store_url, intel_json)
            logger.info(f"Saved intel report with ID: {report_id}")
        except Exception as e:
            logger.error(f"Failed to save intel report: {e}")

        # Save workflows
        for order_type, workflow in self.workflows.items():
            try:
                workflow_id = save_workflow(
                    self.store_url,
                    order_type,
                    workflow.model_dump_json(),
                )
                logger.info(f"Saved {order_type} workflow with ID: {workflow_id}")
            except Exception as e:
                logger.error(f"Failed to save {order_type} workflow: {e}")

    def get_summary(self) -> str:
        """Get a summary of all gathered intelligence and workflows."""
        lines = [
            "=" * 60,
            "ORDER INTELLIGENCE SUMMARY",
            "=" * 60,
            "",
        ]

        if self.api_intel:
            lines.extend([
                f"Store: {self.api_intel.store_url}",
                f"Collected: {self.api_intel.collected_at.strftime('%Y-%m-%d %H:%M')}",
                f"Total Orders Analyzed: {self.api_intel.total_orders_analyzed}",
                "",
                "INSTALLED APPS:",
            ])
            for app in self.api_intel.installed_apps:
                lines.append(f"  - {app.name}")

            lines.extend(["", "KEY INSIGHTS:"])
            for insight in self.api_intel.llm_insights[:5]:
                lines.append(f"  • {insight.description} (confidence: {insight.confidence:.0%})")

        lines.extend(["", "=" * 60, "WORKFLOWS", "=" * 60, ""])

        for order_type, workflow in self.workflows.items():
            lines.append(workflow.to_markdown())
            lines.append("")

        return "\n".join(lines)


# Tool functions for Strands Agent integration
@tool
def run_full_intelligence_workflow(
    store_url: str,
    access_token: str,
    days: int = 7,
    skip_browser: bool = True,
) -> Dict[str, Any]:
    """
    Run the complete order intelligence workflow.

    Args:
        store_url: Shopify store URL
        access_token: API access token
        days: Days of history to analyze
        skip_browser: Skip browser automation

    Returns:
        Complete workflow results
    """
    orchestrator = OrchestratorAgent(
        store_url=store_url,
        access_token=access_token,
    )

    workflows = orchestrator.run(days=days, skip_browser=skip_browser)

    return {
        "workflows": {k: v.model_dump() for k, v in workflows.items()},
        "summary": orchestrator.get_summary(),
    }


@tool
def get_api_intelligence_only(
    store_url: str,
    access_token: str,
    days: int = 7,
) -> Dict[str, Any]:
    """
    Get API intelligence without Q&A or browser.

    Args:
        store_url: Shopify store URL
        access_token: API access token
        days: Days of history

    Returns:
        Intel report
    """
    agent = APIIntelAgent(store_url=store_url, access_token=access_token)
    report = agent.run(days=days)
    return report.model_dump()


def create_orchestrator_agent() -> Agent:
    """Create a Strands Agent for orchestration."""
    system_prompt = """You are the Orchestrator Agent for Shopify Order Intelligence.

Your role is to coordinate the intelligence gathering workflow:

1. ALWAYS start with API Intelligence
   - Fetch orders from the last 7 days
   - Analyze patterns in prepaid, COD, and partial paid orders
   - Identify installed apps

2. THEN ask the merchant how to proceed:
   - Q&A only (fastest, recommended)
   - Browser inspection + Q&A (more detailed)
   - Skip additional steps

3. Run the selected workflow:
   - Generate intelligent questions from findings
   - Collect merchant responses
   - Build workflow models

4. Save and report results

Use your tools to:
- run_full_intelligence_workflow: Complete workflow with all steps
- get_api_intelligence_only: Quick API-only analysis

Be efficient and minimize token usage. Focus on gathering the information
needed to understand how the merchant processes different order types."""

    return Agent(
        name="orchestrator_agent",
        system_prompt=system_prompt,
        tools=[
            run_full_intelligence_workflow,
            get_api_intelligence_only,
        ],
    )
