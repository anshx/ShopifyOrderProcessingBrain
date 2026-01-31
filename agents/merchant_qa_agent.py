"""Merchant Q&A Agent - Interactive Q&A to clarify workflow."""

import logging
from typing import Any, Callable, Dict, List, Optional

# Strands SDK is optional - graceful fallback if not installed
try:
    from strands import Agent, tool
    STRANDS_AVAILABLE = True
except ImportError:
    STRANDS_AVAILABLE = False
    def tool(func):
        return func
    Agent = None

from config import ANTHROPIC_API_KEY
from models.schemas import (
    BrowserQAContext,
    IntelligentQuestion,
    IntelReport,
    MerchantWorkflow,
    QuestionResponse,
)
from tools.analysis_tools import (
    build_workflow_from_selections,
    generate_questions_from_findings,
)

logger = logging.getLogger(__name__)


class MerchantQAAgent:
    """Agent for interactive Q&A with merchant to clarify workflow."""

    def __init__(
        self,
        findings: IntelReport,
        browser_context: Optional[BrowserQAContext] = None,
        question_presenter: Optional[Callable[[IntelligentQuestion], List[str]]] = None,
    ):
        """
        Initialize the Q&A agent.

        Args:
            findings: Intelligence report from API analysis
            browser_context: Optional browser intelligence
            question_presenter: Function to present questions and get responses
        """
        self.findings = findings
        self.browser_context = browser_context
        self.question_presenter = question_presenter or self._default_presenter

        self.questions: List[IntelligentQuestion] = []
        self.responses: List[QuestionResponse] = []
        self.workflows: Dict[str, MerchantWorkflow] = {}

    def _default_presenter(self, question: IntelligentQuestion) -> List[str]:
        """Default question presenter (for testing)."""
        print(f"\nContext: {question.context}")
        print(f"Question: {question.question}")
        for i, opt in enumerate(question.options, 1):
            print(f"  [{i}] {opt.label}")
            print(f"      {opt.description}")

        if question.allow_multiple:
            print("(Select multiple, comma-separated)")

        choice = input("Your choice: ").strip()

        # Parse response
        if "," in choice:
            indices = [int(c.strip()) - 1 for c in choice.split(",")]
        else:
            indices = [int(choice) - 1]

        return [question.options[i].id for i in indices if 0 <= i < len(question.options)]

    def generate_questions(self) -> List[IntelligentQuestion]:
        """Generate questions based on findings."""
        logger.info("Generating questions from findings...")
        self.questions = generate_questions_from_findings(
            self.findings, self.browser_context
        )
        logger.info(f"Generated {len(self.questions)} questions")
        return self.questions

    def run_qa_session(self) -> List[QuestionResponse]:
        """
        Run the interactive Q&A session.

        Returns:
            List of merchant responses
        """
        if not self.questions:
            self.generate_questions()

        logger.info("Starting Q&A session...")
        self.responses = []

        for question in self.questions:
            try:
                selected_ids = self.question_presenter(question)

                response = QuestionResponse(
                    question_id=question.id,
                    selected_option_ids=selected_ids,
                )

                # Check if "Other" was selected
                other_id = f"{question.id}_other"
                if other_id in selected_ids:
                    custom = input("Please specify: ").strip()
                    response.custom_text = custom

                self.responses.append(response)

                # Check for follow-up
                for selected_id in selected_ids:
                    if selected_id in question.follow_up_logic:
                        follow_up_id = question.follow_up_logic[selected_id]
                        follow_up = next(
                            (q for q in self.questions if q.id == follow_up_id),
                            None
                        )
                        if follow_up:
                            selected = self.question_presenter(follow_up)
                            self.responses.append(QuestionResponse(
                                question_id=follow_up.id,
                                selected_option_ids=selected,
                            ))

            except Exception as e:
                logger.error(f"Error processing question {question.id}: {e}")
                continue

        logger.info(f"Collected {len(self.responses)} responses")
        return self.responses

    def build_workflows(self) -> Dict[str, MerchantWorkflow]:
        """
        Build workflow models from findings and responses.

        Returns:
            Dictionary of workflows by order type
        """
        if not self.responses:
            logger.warning("No responses collected, running Q&A session first")
            self.run_qa_session()

        logger.info("Building workflow models...")
        self.workflows = build_workflow_from_selections(
            self.findings,
            self.responses,
            self.browser_context,
        )

        logger.info(f"Built workflows for: {list(self.workflows.keys())}")
        return self.workflows

    def get_workflow_summary(self) -> str:
        """Get a markdown summary of all workflows."""
        if not self.workflows:
            self.build_workflows()

        lines = ["# Merchant Order Processing Workflow\n"]

        for order_type, workflow in self.workflows.items():
            lines.append(workflow.to_markdown())
            lines.append("\n---\n")

        return "\n".join(lines)


# Tool functions for Strands Agent integration
@tool
def generate_qa_questions(
    findings_json: str,
    browser_context_json: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Generate Q&A questions from findings.

    Args:
        findings_json: Intel report as JSON string
        browser_context_json: Optional browser context as JSON

    Returns:
        List of questions
    """
    import json
    findings = IntelReport(**json.loads(findings_json))

    browser_context = None
    if browser_context_json:
        browser_context = BrowserQAContext(**json.loads(browser_context_json))

    questions = generate_questions_from_findings(findings, browser_context)
    return [q.model_dump() for q in questions]


@tool
def build_merchant_workflow(
    findings_json: str,
    responses_json: str,
    browser_context_json: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Build workflow models from findings and responses.

    Args:
        findings_json: Intel report as JSON string
        responses_json: Q&A responses as JSON string
        browser_context_json: Optional browser context

    Returns:
        Workflows by order type
    """
    import json

    findings = IntelReport(**json.loads(findings_json))
    responses = [QuestionResponse(**r) for r in json.loads(responses_json)]

    browser_context = None
    if browser_context_json:
        browser_context = BrowserQAContext(**json.loads(browser_context_json))

    workflows = build_workflow_from_selections(findings, responses, browser_context)
    return {k: v.model_dump() for k, v in workflows.items()}


@tool
def record_merchant_response(
    question_id: str,
    selected_option_ids: List[str],
    custom_text: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Record a merchant's response to a question.

    Args:
        question_id: ID of the question
        selected_option_ids: List of selected option IDs
        custom_text: Optional custom text if "Other" selected

    Returns:
        Recorded response
    """
    response = QuestionResponse(
        question_id=question_id,
        selected_option_ids=selected_option_ids,
        custom_text=custom_text,
    )
    return response.model_dump()


def create_merchant_qa_agent() -> Agent:
    """Create a Strands Agent for merchant Q&A."""
    system_prompt = """You are a Merchant Q&A Agent for clarifying order processing workflows.

Your role is to:
1. Generate intelligent multiple-choice questions based on order data findings
2. Present questions to merchants in a clear, conversational way
3. Record merchant responses
4. Build workflow models from the responses

Use your tools to:
- generate_qa_questions: Generate questions from findings
- record_merchant_response: Record each answer
- build_merchant_workflow: Build the final workflow model

Important:
- All questions should be multiple-choice with clear options
- Always include an "Other" option for custom responses
- Questions should be specific and actionable
- Focus on clarifying:
  - COD order confirmation process
  - Fulfillment triggers and timing
  - Address update handling
  - Risk management workflow
  - Multi-app coordination

Be conversational but efficient. Get the information needed to understand
the merchant's workflow without asking too many questions."""

    return Agent(
        name="merchant_qa_agent",
        system_prompt=system_prompt,
        tools=[
            generate_qa_questions,
            build_merchant_workflow,
            record_merchant_response,
        ],
    )
