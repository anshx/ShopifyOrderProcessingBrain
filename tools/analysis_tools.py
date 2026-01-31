"""Analysis tools for order intelligence and Q&A generation."""

import json
import logging
import uuid
from typing import Any, Dict, List, Optional

from anthropic import Anthropic

from config import ANTHROPIC_API_KEY
from models.schemas import (
    BrowserQAContext,
    IntelligentQuestion,
    IntelReport,
    LLMInferredInsight,
    MerchantWorkflow,
    QuestionOption,
    QuestionResponse,
    WorkflowStep,
)

logger = logging.getLogger(__name__)


class AnalysisTools:
    """Tools for analyzing order data and generating insights."""

    def __init__(self, api_key: Optional[str] = None):
        self.client = Anthropic(api_key=api_key or ANTHROPIC_API_KEY)

    def detect_apps_with_llm(
        self,
        app_signals: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        Use LLM to intelligently identify apps from collected signals.

        The LLM analyzes event authors, tags, note attributes, etc. to determine
        which are actual third-party apps vs system entities or staff names.

        Args:
            app_signals: Dictionary from collect_app_signals_from_orders()

        Returns:
            List of detected apps with name, category, and actions
        """
        prompt = f"""You are analyzing Shopify order data signals to identify third-party apps installed on a merchant's store.

## Collected Signals

### Event Authors (entities that performed actions on orders):
{json.dumps(app_signals.get('event_authors', {}), indent=2)}

### Unique Tags Found on Orders:
{json.dumps(app_signals.get('unique_tags', {}), indent=2)}

### Note Attribute Keys:
{json.dumps(app_signals.get('note_attribute_keys', {}), indent=2)}

### Fulfillment Services:
{json.dumps(app_signals.get('fulfillment_services', {}), indent=2)}

### Tracking/Shipping Companies:
{json.dumps(app_signals.get('tracking_companies', {}), indent=2)}

### Payment Gateways:
{json.dumps(app_signals.get('payment_gateways', []), indent=2)}

### Checkout Sources:
{json.dumps(app_signals.get('checkout_sources', []), indent=2)}

### Address-Related Signals (IMPORTANT - indicates address modification workflow):
{json.dumps(app_signals.get('address_signals', [])[:20], indent=2)}

## Your Task

Analyze these signals to identify THIRD-PARTY APPS (not Shopify system, not staff members, not shipping carriers).

For each signal, determine:
1. Is this an APP name or something else (system, staff, carrier, status tag)?
2. If it's an app, what category does it belong to?
3. What actions/functions does it perform?

Categories to use:
- checkout: Handles order placement (e.g., Fastrr, GoKwik)
- fulfillment: Manages order fulfillment (e.g., Shiprocket, Unicommerce)
- shipping: Shipping/logistics integration (e.g., Delhivery app, NimbusPost)
- ivr: Phone/IVR verification (e.g., Exotel, Ozonetel)
- address_verification: Address validation/updates (e.g., Spur)
- communication: WhatsApp/SMS/Email automation (e.g., Interakt, LimeChat)
- payment: Payment processing (e.g., Razorpay, PhonePe)
- analytics: Order analytics/tracking
- risk: RTO/fraud prevention
- other: Other functionality

## Important Rules:
1. "Shopify" and "System" are NOT apps - they are the platform itself
2. Human names (e.g., "John Smith", "Pranav Agarwal") are staff members, NOT apps
3. Shipping carriers (e.g., "Delhivery", "Bluedart", "Ekart") are NOT apps unless they have a Shopify app integration
4. Simple status tags (e.g., "low", "high", "Express", "Standard", "cod", "prepaid") are NOT apps
5. Tags that look like app names (single word, brand-like) might indicate an app added them
6. Event authors that perform automated actions (fulfillment, emails) are likely apps

## Special Attention - Address Modification Apps:
- Apps like Spur, Limechat, etc. allow customers to update their address via WhatsApp/IVR
- Look for note attributes with keys like: edited_address, new_address, updated_address, spur_*, address_*, etc.
- Look for tags like: "address edited", "edit address", "address-updated", "spur", etc.
- If you see address-related signals, identify which app is managing address modifications

## Output Format (JSON):
{{
  "detected_apps": [
    {{
      "name": "App Name",
      "category": "category_from_list_above",
      "actions": ["what the app does based on evidence"],
      "evidence": "why you think this is an app",
      "confidence": 0.0-1.0
    }}
  ],
  "ignored_entities": [
    {{
      "name": "Entity name",
      "reason": "Why this is not an app (e.g., 'shipping carrier', 'staff member', 'system')"
    }}
  ]
}}

Be thorough but accurate. Only include entities you're confident are actual Shopify apps."""

        try:
            response = self.client.messages.create(
                model="claude-sonnet-4-20250514",
                max_tokens=4096,
                messages=[{"role": "user", "content": prompt}],
            )

            response_text = response.content[0].text

            # Extract JSON from response
            json_start = response_text.find("{")
            json_end = response_text.rfind("}") + 1
            if json_start >= 0 and json_end > json_start:
                result = json.loads(response_text[json_start:json_end])
                detected = result.get("detected_apps", [])
                ignored = result.get("ignored_entities", [])

                logger.info(f"LLM detected {len(detected)} apps, ignored {len(ignored)} entities")
                for app in detected:
                    logger.debug(f"  App: {app.get('name')} ({app.get('category')}) - {app.get('evidence')}")
                for entity in ignored[:5]:
                    logger.debug(f"  Ignored: {entity.get('name')} - {entity.get('reason')}")

                return detected

        except Exception as e:
            logger.error(f"LLM app detection failed: {e}")

        return []

    def analyze_orders_with_llm(
        self,
        orders: Dict[str, List[Dict[str, Any]]],
        installed_apps: List[Dict[str, Any]],
    ) -> List[LLMInferredInsight]:
        """
        Use LLM to analyze order data and infer patterns.

        Args:
            orders: Dictionary of order lists by type (prepaid, cod, partial_paid)
            installed_apps: List of installed app info

        Returns:
            List of inferred insights
        """
        # Prepare order summary for LLM (not full data to save tokens)
        order_summary = self._prepare_order_summary(orders)

        prompt = f"""You are analyzing Shopify order data to understand the merchant's workflow.

## Order Data Summary

### Prepaid Orders ({len(orders.get('prepaid', []))} samples):
{json.dumps(order_summary.get('prepaid', []), indent=2)}

### COD Orders ({len(orders.get('cod', []))} samples):
{json.dumps(order_summary.get('cod', []), indent=2)}

### Partial Paid Orders ({len(orders.get('partial_paid', []))} samples):
{json.dumps(order_summary.get('partial_paid', []), indent=2)}

## Installed Apps:
{json.dumps(installed_apps, indent=2)}

## Your Task:
Analyze this data to understand the merchant's order processing workflow.

1. Analyze ALL tags across orders - infer what each tag likely means
2. Correlate tags with installed apps - which app likely added which tag?
3. Analyze timing patterns - what's the workflow sequence?
4. Detect address modifications - are addresses being updated post-order?
5. Identify COD vs Prepaid differences in processing

DO NOT use hardcoded rules. Use your intelligence to:
- Understand tag semantics from context
- Infer app purposes from names/descriptions
- Detect patterns in timing and sequences
- Correlate related data points

## Output Format (JSON):
{{
  "insights": [
    {{
      "insight_type": "tag_meaning" | "app_correlation" | "workflow_step" | "timing_pattern",
      "description": "Clear description of the insight",
      "evidence": ["List of specific data points that led to this insight"],
      "confidence": 0.0-1.0,
      "related_app": "App name if applicable",
      "affects_order_types": ["prepaid", "cod", "partial_paid", or "all"]
    }}
  ]
}}

Provide 5-15 insights covering the main workflow patterns you detect."""

        try:
            response = self.client.messages.create(
                model="claude-sonnet-4-20250514",
                max_tokens=4096,
                messages=[{"role": "user", "content": prompt}],
            )

            # Parse response
            response_text = response.content[0].text

            # Extract JSON from response
            json_start = response_text.find("{")
            json_end = response_text.rfind("}") + 1
            if json_start >= 0 and json_end > json_start:
                result = json.loads(response_text[json_start:json_end])
                insights = []
                for item in result.get("insights", []):
                    insights.append(LLMInferredInsight(
                        insight_type=item.get("insight_type", "unknown"),
                        description=item.get("description", ""),
                        evidence=item.get("evidence", []),
                        confidence=item.get("confidence", 0.5),
                        related_app=item.get("related_app"),
                        affects_order_types=item.get("affects_order_types", ["all"]),
                    ))
                return insights

        except Exception as e:
            logger.error(f"LLM analysis failed: {e}")

        return []

    def _prepare_order_summary(
        self, orders: Dict[str, List[Dict[str, Any]]]
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Prepare condensed order summary for LLM analysis."""
        summary = {}

        for order_type, order_list in orders.items():
            summary[order_type] = []
            for order in order_list[:10]:  # Limit to 10 per type
                # Extract key fields only
                condensed = {
                    "order_number": order.get("order_number"),
                    "tags": order.get("tags", "").split(",") if isinstance(order.get("tags"), str) else order.get("tags", []),
                    "financial_status": order.get("financial_status"),
                    "fulfillment_status": order.get("fulfillment_status"),
                    "note_attributes": [
                        {"name": attr.get("name"), "value": str(attr.get("value", ""))[:50]}
                        for attr in order.get("note_attributes", [])
                    ],
                    "created_at": order.get("created_at"),
                    "fulfillments": [
                        {
                            "status": f.get("status"),
                            "tracking_company": f.get("tracking_company"),
                            "service": f.get("service"),
                            "created_at": f.get("created_at"),
                        }
                        for f in order.get("fulfillments", [])
                    ],
                }

                # Add timeline event summary if available
                if order.get("timeline_events"):
                    condensed["recent_events"] = [
                        {"message": e.get("message", "")[:100], "created_at": e.get("created_at")}
                        for e in order["timeline_events"][:5]
                    ]

                summary[order_type].append(condensed)

        return summary


def generate_questions_from_findings(
    findings: IntelReport,
    browser_context: Optional[BrowserQAContext] = None,
) -> List[IntelligentQuestion]:
    """
    Generate intelligent multiple-choice questions based on findings.

    Args:
        findings: Intel report from API analysis
        browser_context: Optional browser findings

    Returns:
        List of questions for merchant
    """
    questions = []

    # Prepare context for LLM
    context = {
        "insights": [i.model_dump() for i in findings.llm_insights],
        "installed_apps": [a.model_dump() for a in findings.installed_apps],
        "prepaid_patterns": findings.prepaid_patterns.model_dump() if findings.prepaid_patterns else None,
        "cod_patterns": findings.cod_patterns.model_dump() if findings.cod_patterns else None,
        "partial_paid_patterns": findings.partial_paid_patterns.model_dump() if findings.partial_paid_patterns else None,
    }

    if browser_context and browser_context.summary_for_llm:
        context["browser_findings"] = browser_context.summary_for_llm.model_dump()

    prompt = f"""Based on the following order intelligence findings, generate 3-5 multiple-choice questions
to clarify the merchant's order processing workflow.

## Findings:
{json.dumps(context, indent=2)}

## Guidelines:
1. Each question should clarify ONE specific aspect of their workflow
2. Provide 3-4 specific options plus an "Other" option
3. Options should cover likely scenarios based on the data
4. Questions should be conversational and easy to understand
5. Focus on:
   - COD confirmation process
   - Fulfillment timing and triggers
   - Address update handling
   - Risk management
   - Multi-app coordination

## Output Format (JSON):
{{
  "questions": [
    {{
      "id": "q1",
      "context": "What data pattern triggered this question",
      "question": "The question text ending with ?",
      "options": [
        {{
          "id": "q1_opt1",
          "label": "Short label (3-5 words)",
          "description": "Explanation of what this means",
          "implies": ["workflow implications if selected"]
        }}
      ],
      "allow_multiple": false
    }}
  ]
}}"""

    try:
        client = Anthropic(api_key=ANTHROPIC_API_KEY)
        response = client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=4096,
            messages=[{"role": "user", "content": prompt}],
        )

        response_text = response.content[0].text

        # Extract JSON
        json_start = response_text.find("{")
        json_end = response_text.rfind("}") + 1
        if json_start >= 0 and json_end > json_start:
            result = json.loads(response_text[json_start:json_end])

            for q in result.get("questions", []):
                options = [
                    QuestionOption(
                        id=opt.get("id", str(uuid.uuid4())[:8]),
                        label=opt.get("label", ""),
                        description=opt.get("description", ""),
                        implies=opt.get("implies", []),
                    )
                    for opt in q.get("options", [])
                ]

                # Always add "Other" option
                options.append(QuestionOption(
                    id=f"{q.get('id', 'q')}_other",
                    label="Other",
                    description="Something different from the options above",
                    implies=[],
                ))

                questions.append(IntelligentQuestion(
                    id=q.get("id", str(uuid.uuid4())[:8]),
                    context=q.get("context", ""),
                    question=q.get("question", ""),
                    options=options,
                    allow_multiple=q.get("allow_multiple", False),
                    follow_up_logic=q.get("follow_up_logic", {}),
                ))

    except Exception as e:
        logger.error(f"Question generation failed: {e}")
        # Return default questions as fallback
        questions = _get_default_questions(findings)

    return questions


def _get_default_questions(findings: IntelReport) -> List[IntelligentQuestion]:
    """Generate default questions when LLM fails."""
    questions = []

    # COD confirmation question
    if findings.cod_patterns and findings.cod_patterns.sample_order_count > 0:
        questions.append(IntelligentQuestion(
            id="cod_confirm",
            context="You have COD orders in your store",
            question="How do you confirm COD orders before shipping?",
            options=[
                QuestionOption(
                    id="cod_ivr",
                    label="Automated IVR calls",
                    description="System automatically calls customers to confirm",
                    implies=["ivr_integration", "auto_confirmation"],
                ),
                QuestionOption(
                    id="cod_manual",
                    label="Manual team calls",
                    description="Team members manually call to confirm",
                    implies=["manual_confirmation"],
                ),
                QuestionOption(
                    id="cod_whatsapp",
                    label="WhatsApp messages",
                    description="Send WhatsApp for confirmation",
                    implies=["whatsapp_integration"],
                ),
                QuestionOption(
                    id="cod_none",
                    label="No confirmation",
                    description="Ship without confirming",
                    implies=["no_confirmation"],
                ),
                QuestionOption(
                    id="cod_other",
                    label="Other",
                    description="Something different",
                    implies=[],
                ),
            ],
            allow_multiple=False,
        ))

    # Address update question
    questions.append(IntelligentQuestion(
        id="address_update",
        context="Understanding address modification workflow",
        question="How are customer addresses updated after order placement?",
        options=[
            QuestionOption(
                id="addr_manual",
                label="Manual update by team",
                description="Customer contacts team who updates address",
                implies=["manual_address_update"],
            ),
            QuestionOption(
                id="addr_ivr",
                label="Via IVR during confirmation",
                description="Address captured/updated during IVR call",
                implies=["ivr_address_update"],
            ),
            QuestionOption(
                id="addr_link",
                label="Customer self-service link",
                description="Customer updates via a link/app",
                implies=["self_service_address"],
            ),
            QuestionOption(
                id="addr_none",
                label="No changes allowed",
                description="Address cannot be changed after order",
                implies=["no_address_changes"],
            ),
            QuestionOption(
                id="addr_other",
                label="Other",
                description="Something different",
                implies=[],
            ),
        ],
        allow_multiple=False,
    ))

    return questions


def build_workflow_from_selections(
    findings: IntelReport,
    selections: List[QuestionResponse],
    browser_context: Optional[BrowserQAContext] = None,
) -> Dict[str, MerchantWorkflow]:
    """
    Build final workflow model from findings and Q&A selections.

    Args:
        findings: Intel report
        selections: Merchant's Q&A responses
        browser_context: Optional browser findings

    Returns:
        Dictionary of workflows by order type
    """
    context = {
        "insights": [i.model_dump() for i in findings.llm_insights],
        "installed_apps": [a.model_dump() for a in findings.installed_apps],
        "qa_responses": [s.model_dump() for s in selections],
    }

    if findings.prepaid_patterns:
        context["prepaid_patterns"] = findings.prepaid_patterns.model_dump()
    if findings.cod_patterns:
        context["cod_patterns"] = findings.cod_patterns.model_dump()
    if findings.partial_paid_patterns:
        context["partial_paid_patterns"] = findings.partial_paid_patterns.model_dump()

    if browser_context and browser_context.summary_for_llm:
        context["browser_findings"] = browser_context.summary_for_llm.model_dump()

    prompt = f"""Based on the following order intelligence and merchant Q&A responses,
build a complete workflow model for each order type.

## Context:
{json.dumps(context, indent=2)}

## Output Format (JSON):
{{
  "workflows": {{
    "prepaid": {{
      "steps": [
        {{
          "step_number": 1,
          "action": "Order received",
          "actor": "system",
          "condition": null,
          "duration_hint": null
        }}
      ],
      "apps_involved": ["Shiprocket"],
      "manual_actions": ["None"],
      "confidence": 0.85
    }},
    "cod": {{...}},
    "partial_paid": {{...}}
  }}
}}

Generate realistic workflows based on the data. Include timing hints where possible."""

    try:
        client = Anthropic(api_key=ANTHROPIC_API_KEY)
        response = client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=4096,
            messages=[{"role": "user", "content": prompt}],
        )

        response_text = response.content[0].text

        # Extract JSON
        json_start = response_text.find("{")
        json_end = response_text.rfind("}") + 1
        if json_start >= 0 and json_end > json_start:
            result = json.loads(response_text[json_start:json_end])

            workflows = {}
            for order_type, wf_data in result.get("workflows", {}).items():
                steps = [
                    WorkflowStep(
                        step_number=s.get("step_number", i + 1),
                        action=s.get("action", ""),
                        actor=s.get("actor", "system"),
                        condition=s.get("condition"),
                        duration_hint=s.get("duration_hint"),
                    )
                    for i, s in enumerate(wf_data.get("steps", []))
                ]

                workflows[order_type] = MerchantWorkflow(
                    order_type=order_type,
                    steps=steps,
                    apps_involved=wf_data.get("apps_involved", []),
                    manual_actions=wf_data.get("manual_actions", []),
                    confidence=wf_data.get("confidence", 0.5),
                )

            return workflows

    except Exception as e:
        logger.error(f"Workflow building failed: {e}")

    # Return default workflows on failure
    return _get_default_workflows(findings)


def _get_default_workflows(findings: IntelReport) -> Dict[str, MerchantWorkflow]:
    """Generate default workflows when LLM fails."""
    workflows = {}

    # Basic prepaid workflow
    workflows["prepaid"] = MerchantWorkflow(
        order_type="prepaid",
        steps=[
            WorkflowStep(step_number=1, action="Order received", actor="system"),
            WorkflowStep(step_number=2, action="Fulfill and ship", actor="fulfillment_app"),
        ],
        apps_involved=[a.name for a in findings.installed_apps if a.category == "fulfillment"],
        manual_actions=[],
        confidence=0.5,
    )

    # Basic COD workflow
    workflows["cod"] = MerchantWorkflow(
        order_type="cod",
        steps=[
            WorkflowStep(step_number=1, action="Order received", actor="system"),
            WorkflowStep(step_number=2, action="Confirm order", actor="unknown"),
            WorkflowStep(step_number=3, action="Fulfill and ship", actor="fulfillment_app"),
        ],
        apps_involved=[a.name for a in findings.installed_apps],
        manual_actions=["Order confirmation"],
        confidence=0.3,
    )

    # Basic partial paid workflow
    workflows["partial_paid"] = MerchantWorkflow(
        order_type="partial_paid",
        steps=[
            WorkflowStep(step_number=1, action="Order received with deposit", actor="system"),
            WorkflowStep(step_number=2, action="Collect remaining balance", actor="unknown"),
            WorkflowStep(step_number=3, action="Fulfill and ship", actor="fulfillment_app"),
        ],
        apps_involved=[a.name for a in findings.installed_apps],
        manual_actions=["Balance collection"],
        confidence=0.3,
    )

    return workflows


def merge_intel(
    api_intel: IntelReport,
    browser_intel: Optional[BrowserQAContext] = None,
) -> IntelReport:
    """
    Merge API and browser intelligence into a single report.

    Args:
        api_intel: Intel from API analysis
        browser_intel: Optional intel from browser analysis

    Returns:
        Merged IntelReport
    """
    if not browser_intel:
        return api_intel

    # Add browser-detected apps
    detected_services = browser_intel.third_party_services_detected
    existing_app_names = {a.name.lower() for a in api_intel.installed_apps}

    from models.schemas import InstalledApp

    for service in detected_services:
        if service.lower() not in existing_app_names:
            api_intel.installed_apps.append(InstalledApp(
                name=service,
                category="detected_from_browser",
            ))

    # Add browser-detected patterns
    if browser_intel.summary_for_llm:
        for pattern in browser_intel.summary_for_llm.patterns_detected:
            if pattern not in api_intel.detected_workflows:
                api_intel.detected_workflows.append(pattern)

    # Add browser-suggested questions
    for q in browser_intel.suggested_questions:
        if q not in api_intel.questions_for_merchant:
            api_intel.questions_for_merchant.append(q)

    return api_intel
