"""
Web App Server - Split View Browser Observation

Provides:
- FastAPI backend with WebSocket for real-time updates
- Playwright browser that user can interact with
- AI findings streamed to frontend
"""

import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi import Request
from pydantic import BaseModel
import uvicorn

# Add parent directory to path for imports
import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import SHOPIFY_STORE_URL, SHOPIFY_ACCESS_TOKEN, ANTHROPIC_API_KEY

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Shopify Order Intelligence")

# Mount static files and templates
static_path = Path(__file__).parent / "static"
templates_path = Path(__file__).parent / "templates"
app.mount("/static", StaticFiles(directory=static_path), name="static")
templates = Jinja2Templates(directory=templates_path)


# ============== State Management ==============

class ObservationState:
    """Manages the browser observation state."""

    def __init__(self):
        self.browser = None
        self.is_observing = False
        self.findings: List[Dict[str, Any]] = []
        self.visited_apps: Dict[str, Any] = {}
        self.connected_clients: List[WebSocket] = []
        self.current_page: str = ""
        self.start_time: Optional[datetime] = None

        # Stage tracking
        self.stage1_complete = False
        self.stage1_results: Optional[Dict] = None
        self.stage2_active = False
        self.stage3_questions: List[Dict] = []

        # Apps detected from Stage 1 - used for Stage 2 tracking
        self.detected_apps: List[Dict[str, str]] = []  # [{"name": "Shiprocket", "category": "fulfillment"}, ...]

    def get_detected_app_names(self) -> List[str]:
        """Get lowercase app names for URL matching."""
        return [app["name"].lower() for app in self.detected_apps]

state = ObservationState()


# ============== Request Models ==============

class StartObservationRequest(BaseModel):
    store_url: Optional[str] = None
    manual_login: bool = True


class Stage1Request(BaseModel):
    store_url: Optional[str] = None
    access_token: Optional[str] = None
    days: int = 30


# ============== WebSocket Manager ==============

async def broadcast_update(update_type: str, data: Dict[str, Any]):
    """Broadcast update to all connected WebSocket clients."""
    message = json.dumps({
        "type": update_type,
        "data": data,
        "timestamp": datetime.now().isoformat()
    })

    disconnected = []
    for client in state.connected_clients:
        try:
            await client.send_text(message)
        except Exception:
            disconnected.append(client)

    # Remove disconnected clients
    for client in disconnected:
        state.connected_clients.remove(client)


# ============== Helper Functions ==============

async def scan_all_buttons(page) -> List[Dict[str, str]]:
    """Scan ALL buttons on a page, not just order-related ones."""
    buttons = []
    selectors = ["button", "a.btn", "a.button", "[role='button']", "input[type='submit']", ".action-btn"]

    for selector in selectors:
        try:
            elements = await page.query_selector_all(selector)
            for el in elements:
                try:
                    text = (await el.inner_text()).strip()
                    if text and len(text) < 50 and len(text) > 1:
                        # Skip common non-actionable buttons
                        skip = ["close", "×", "x", "menu", "logo", "search"]
                        if text.lower() not in skip:
                            # Infer purpose
                            purpose = infer_button_purpose(text)
                            buttons.append({"text": text, "purpose": purpose})
                except:
                    continue
        except:
            continue

    # Deduplicate
    seen = set()
    unique = []
    for b in buttons:
        if b["text"] not in seen:
            seen.add(b["text"])
            unique.append(b)

    return unique[:20]


async def scan_navigation(page) -> List[Dict[str, str]]:
    """Scan navigation/menu items in an app."""
    nav_items = []
    selectors = ["nav a", ".nav a", ".sidebar a", ".menu a", "[role='navigation'] a", ".nav-item"]

    for selector in selectors:
        try:
            elements = await page.query_selector_all(selector)
            for el in elements:
                try:
                    text = (await el.inner_text()).strip()
                    href = await el.get_attribute("href") or ""
                    if text and len(text) < 40 and len(text) > 1:
                        nav_items.append({"text": text, "href": href[:50] if href else ""})
                except:
                    continue
        except:
            continue

    # Deduplicate
    seen = set()
    unique = []
    for n in nav_items:
        if n["text"] not in seen:
            seen.add(n["text"])
            unique.append(n)

    return unique[:15]


def infer_button_purpose(text: str) -> str:
    """Infer the purpose of a button from its text."""
    t = text.lower()

    if any(w in t for w in ["ship", "dispatch", "create shipment", "fulfill"]):
        return "create_shipment"
    if any(w in t for w in ["print", "label", "awb", "manifest"]):
        return "print_label"
    if any(w in t for w in ["track", "tracking"]):
        return "tracking"
    if any(w in t for w in ["sync", "import", "fetch", "refresh"]):
        return "sync"
    if any(w in t for w in ["cancel", "rto", "return", "ndr"]):
        return "cancel_return"
    if any(w in t for w in ["pickup", "schedule"]):
        return "schedule_pickup"
    if any(w in t for w in ["add", "create", "new"]):
        return "create"
    if any(w in t for w in ["edit", "update", "modify"]):
        return "edit"
    if any(w in t for w in ["delete", "remove"]):
        return "delete"
    if any(w in t for w in ["export", "download"]):
        return "export"
    if any(w in t for w in ["filter", "search", "find"]):
        return "filter"
    if any(w in t for w in ["save", "submit", "apply"]):
        return "save"
    if any(w in t for w in ["view", "details", "open"]):
        return "view"

    return "action"


# ============== Browser Observation ==============

async def run_browser_observation(store_url: str, manual_login: bool = True):
    """Run browser observation in background."""
    try:
        from tools.browser_tools import BrowserIntelligence, is_login_page, detect_third_party_app, detect_page_type, PageType

        state.is_observing = True
        state.stage2_active = True
        state.start_time = datetime.now()
        state.findings = []
        state.visited_apps = {}

        await broadcast_update("status", {"message": "Launching browser...", "stage": "starting"})

        browser = BrowserIntelligence()
        await browser.launch(headless=False)
        state.browser = browser

        # Start at Shiprocket directly (skip Shopify login issues)
        await browser.page.goto("https://app.shiprocket.in")

        await broadcast_update("status", {
            "message": "Browser opened at Shiprocket! Login and navigate to show your order workflow.",
            "stage": "ready",
            "instruction": "Login to Shiprocket and navigate through orders to capture actions"
        })

        # Start monitoring
        await browser.start_passive_monitoring()

        last_url = ""
        last_request_count = 0

        # Track all pages/tabs
        tracked_urls = set()

        # Observation loop
        while state.is_observing:
            await asyncio.sleep(2)

            if not browser.context:
                break

            # Get ALL pages/tabs in the browser context
            all_pages = browser.context.pages
            logger.info(f"[OBSERVE] Tracking {len(all_pages)} tabs")

            # Check each page/tab for fulfillment apps
            for page in all_pages:
                try:
                    current_url = page.url
                except:
                    continue

                # Skip if we've already processed this exact URL recently
                url_key = current_url.split('?')[0]  # Ignore query params for dedup
                if url_key in tracked_urls:
                    continue

                logger.info(f"[OBSERVE] Checking tab: {current_url[:80]}")

                # Skip login pages
                if is_login_page(current_url):
                    continue

                # Skip Shopify admin pages (we have Stage 1 data for those)
                if "admin.shopify.com" in current_url or "myshopify.com/admin" in current_url:
                    await broadcast_update("status", {
                        "message": f"On Shopify Admin - navigate to a fulfillment app to capture",
                        "stage": "shopify_admin"
                    })
                    continue

                # Get page title for context
                try:
                    page_title = await page.title()
                except:
                    page_title = ""

                logger.info(f"[OBSERVE] Page title: {page_title}")

                # Check for third-party app using Stage 1 detected apps
                app_info = None
                combined_text = (current_url + " " + page_title).lower()

                # First, check against apps detected in Stage 1
                if state.detected_apps:
                    for app in state.detected_apps:
                        app_name_lower = app["name"].lower()
                        # Check various forms of the app name
                        if app_name_lower in combined_text or app_name_lower.replace(" ", "") in combined_text:
                            app_info = {"name": app["name"], "category": app["category"]}
                            logger.info(f"[OBSERVE] Detected Stage1 app '{app['name']}' in URL/title")
                            break

                # Fallback to general detection if no Stage 1 apps matched
                if not app_info:
                    app_info = detect_third_party_app(current_url)

                # Also try common app patterns as last resort
                if not app_info:
                    fallback_apps = {
                        "shiprocket": {"name": "Shiprocket", "category": "fulfillment"},
                        "unicommerce": {"name": "Unicommerce", "category": "fulfillment"},
                        "delhivery": {"name": "Delhivery", "category": "shipping"},
                        "pickrr": {"name": "Pickrr", "category": "shipping"},
                        "eshipz": {"name": "eShipz", "category": "fulfillment"},
                    }
                    for keyword, info in fallback_apps.items():
                        if keyword in combined_text:
                            app_info = info
                            logger.info(f"[OBSERVE] Detected app from fallback '{keyword}'")
                            break

                # ONLY track fulfillment/3rd-party apps
                if app_info:
                    app_name = app_info["name"]
                    app_category = app_info["category"]
                    logger.info(f"[OBSERVE] ★ ENTERED FULFILLMENT APP: {app_name} ({app_category})")

                    # Mark as tracked
                    tracked_urls.add(url_key)

                    # Scan ALL buttons/actions available in this app (use the current page, not browser.page)
                    all_buttons = await scan_all_buttons(page)

                    # Also try to get navigation/menu items
                    nav_items = await scan_navigation(page)

                    logger.info(f"[OBSERVE] Found {len(all_buttons)} buttons, {len(nav_items)} nav items in {app_name}")

                    finding = {
                        "type": "fulfillment_app",
                        "app_name": app_name,
                        "category": app_category,
                        "page_title": page_title,
                        "actions_available": all_buttons[:20],
                        "navigation": nav_items[:10],
                        "url": current_url
                    }
                    state.findings.append(finding)

                    # Store detailed app info
                    if app_name not in state.visited_apps:
                        state.visited_apps[app_name] = {
                            "category": app_category,
                            "pages": [],
                            "all_actions": [],
                            "navigation": []
                        }
                    state.visited_apps[app_name]["pages"].append({"url": current_url, "title": page_title})
                    state.visited_apps[app_name]["all_actions"].extend(all_buttons)
                    state.visited_apps[app_name]["navigation"].extend(nav_items)

                    await broadcast_update("finding", finding)
                    await broadcast_update("app_entered", {
                        "app_name": app_name,
                        "category": app_category,
                        "page_title": page_title,
                        "buttons_count": len(all_buttons),
                        "actions": all_buttons[:10],
                        "navigation": nav_items[:5]
                    })

                elif "admin.shopify.com" in current_url or "myshopify.com/admin" in current_url:
                    # Shopify admin - just show status, don't capture details (we have Stage 1 data)
                    page_context = "Shopify Admin"
                    if "/orders/" in current_url:
                        page_context = "Order Details"
                    elif "/orders" in current_url:
                        page_context = "Orders List"
                    elif "/apps" in current_url:
                        page_context = "Apps"

                    logger.info(f"[OBSERVE] Shopify Admin: {page_context} (skipping - covered by Stage 1)")
                    await broadcast_update("status", {
                        "message": f"On {page_context} - navigate to a fulfillment app to capture",
                        "stage": "observing"
                    })
                else:
                    # Other page - just log
                    logger.info(f"[OBSERVE] Other page: {current_url[:60]} (skipping)")
                    await broadcast_update("status", {
                        "message": f"External page - navigate to a fulfillment app",
                        "stage": "observing"
                    })

            # Report network activity
            current_requests = len(browser.captured_requests)
            if current_requests - last_request_count > 5:
                await broadcast_update("network", {
                    "new_requests": current_requests - last_request_count,
                    "total_requests": current_requests
                })
                last_request_count = current_requests

            # Update elapsed time
            elapsed = (datetime.now() - state.start_time).seconds
            await broadcast_update("timer", {"elapsed_seconds": elapsed})

        # Generate final summary
        apps_summary = browser.get_visited_apps_summary()
        qa_context = await browser.generate_qa_context()

        summary = {
            "total_requests": len(browser.captured_requests),
            "apps_visited": apps_summary,
            "patterns_detected": qa_context.summary_for_llm.patterns_detected if qa_context.summary_for_llm else [],
            "suggested_questions": qa_context.suggested_questions
        }

        await broadcast_update("observation_complete", summary)

        # Cleanup
        await browser.close()
        state.browser = None
        state.stage2_active = False

    except Exception as e:
        logger.error(f"Browser observation error: {e}")
        await broadcast_update("error", {"message": str(e)})
        state.is_observing = False
        state.stage2_active = False


# ============== API Routes ==============

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    """Serve the main UI."""
    return templates.TemplateResponse("index.html", {
        "request": request,
        "store_url": SHOPIFY_STORE_URL or ""
    })


@app.get("/api/status")
async def get_status():
    """Get current observation status."""
    current_urls = []
    if state.browser and state.browser.context:
        try:
            for page in state.browser.context.pages:
                current_urls.append(page.url)
        except:
            current_urls = ["browser disconnected"]
    return {
        "is_observing": state.is_observing,
        "stage1_complete": state.stage1_complete,
        "stage2_active": state.stage2_active,
        "findings_count": len(state.findings),
        "apps_visited": list(state.visited_apps.keys()),
        "elapsed_seconds": (datetime.now() - state.start_time).seconds if state.start_time else 0,
        "open_tabs": current_urls
    }


@app.post("/api/stage1/run")
async def run_stage1(request: Stage1Request):
    """Run Stage 1: API Intelligence."""
    try:
        from agents.api_intel_agent import APIIntelAgent

        store = request.store_url or SHOPIFY_STORE_URL
        token = request.access_token or SHOPIFY_ACCESS_TOKEN

        if not store or not token:
            raise HTTPException(status_code=400, detail="Store URL and access token required")

        await broadcast_update("status", {"message": "Running API analysis...", "stage": "stage1"})

        # Run in background to not block
        agent = APIIntelAgent(store_url=store, access_token=token)
        intel = agent.run(days=request.days)

        # Store results
        state.stage1_complete = True
        state.stage1_results = intel.model_dump()

        # Store ONLY FULFILLMENT apps for Stage 2 tracking (not checkout/verification apps)
        FULFILLMENT_CATEGORIES = ["fulfillment", "shipping", "logistics"]
        FULFILLMENT_KEYWORDS = ["shiprocket", "delhivery", "eshipz", "pickrr", "unicommerce", "clickpost", "shipway"]

        state.detected_apps = []
        for app in intel.installed_apps:
            category = (app.category or "").lower()
            name_lower = app.name.lower()

            # Include if category is fulfillment-related OR name matches known fulfillment apps
            if category in FULFILLMENT_CATEGORIES or any(kw in name_lower for kw in FULFILLMENT_KEYWORDS):
                state.detected_apps.append({"name": app.name, "category": category or "fulfillment"})

        # Always include Shiprocket as fallback if no fulfillment apps detected
        if not state.detected_apps:
            state.detected_apps.append({"name": "Shiprocket", "category": "fulfillment"})

        logger.info(f"[STAGE1] Fulfillment apps for tracking: {[a['name'] for a in state.detected_apps]}")

        # Send summary to clients
        summary = {
            "total_orders": intel.total_orders_analyzed,
            "apps_detected": [{"name": app.name, "category": app.category} for app in intel.installed_apps],
            "insights_count": len(intel.llm_insights),
            "workflows": intel.detected_workflows[:5],
            "key_insights": [
                {"description": i.description, "confidence": i.confidence}
                for i in intel.llm_insights[:5]
            ]
        }

        await broadcast_update("stage1_complete", summary)

        return {"status": "success", "summary": summary}

    except Exception as e:
        logger.error(f"Stage 1 error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/stage2/start")
async def start_stage2(request: StartObservationRequest):
    """Start Stage 2: Browser Observation."""
    if state.is_observing:
        raise HTTPException(status_code=400, detail="Observation already in progress")

    store_url = request.store_url or SHOPIFY_STORE_URL
    if not store_url:
        raise HTTPException(status_code=400, detail="Store URL required")

    # Start observation in background
    asyncio.create_task(run_browser_observation(store_url, request.manual_login))

    return {"status": "started", "store_url": store_url}


@app.post("/api/stage2/stop")
async def stop_stage2():
    """Stop Stage 2: Browser Observation."""
    state.is_observing = False

    if state.browser:
        try:
            await state.browser.close()
        except Exception:
            pass
        state.browser = None

    return {"status": "stopped", "findings_count": len(state.findings)}


@app.get("/api/stage1/results")
async def get_stage1_results():
    """Get Stage 1 results."""
    if not state.stage1_complete:
        raise HTTPException(status_code=404, detail="Stage 1 not completed yet")
    return state.stage1_results


@app.get("/api/findings")
async def get_findings():
    """Get all findings from Stage 2."""
    return {
        "findings": state.findings,
        "apps_visited": state.visited_apps
    }


@app.get("/api/complete-workflow")
async def get_complete_workflow():
    """
    Stitch Stage 1 (API) + Stage 2 (Browser) findings into complete workflow picture.
    """
    if not state.stage1_complete:
        raise HTTPException(status_code=400, detail="Stage 1 not completed. Run API analysis first.")

    # Get Stage 1 data
    stage1 = state.stage1_results or {}

    # Build complete workflow
    workflow = {
        "store_overview": {
            "total_orders_analyzed": stage1.get("total_orders_analyzed", 0),
            "order_types": {
                "prepaid": stage1.get("prepaid_patterns", {}),
                "cod": stage1.get("cod_patterns", {}),
            }
        },
        "detected_apps": {
            "from_api": [app.get("name") for app in stage1.get("installed_apps", [])],
            "visited_in_browser": list(state.visited_apps.keys())
        },
        "order_processing_flow": {
            "insights": [
                {"description": i.get("description"), "confidence": i.get("confidence")}
                for i in stage1.get("llm_insights", [])[:10]
            ],
            "detected_workflows": stage1.get("detected_workflows", []),
        },
        "fulfillment_details": {
            "attribution": stage1.get("fulfillment_patterns", {}).get("fulfillment_attribution_summary", {}),
            "avg_time_hours": stage1.get("fulfillment_patterns", {}).get("avg_time_to_fulfillment_hours"),
        },
        "fulfillment_app_capabilities": {}
    }

    # Add Stage 2 browser findings for each fulfillment app
    for app_name, app_data in state.visited_apps.items():
        # Deduplicate actions
        unique_actions = {}
        for action in app_data.get("all_actions", []):
            if action["text"] not in unique_actions:
                unique_actions[action["text"]] = action

        workflow["fulfillment_app_capabilities"][app_name] = {
            "category": app_data.get("category", "unknown"),
            "pages_explored": len(app_data.get("pages", [])),
            "available_actions": list(unique_actions.values())[:15],  # Display limit
            "all_actions_for_analysis": list(unique_actions.values()),  # Full list for stitching
            "navigation_sections": app_data.get("navigation", [])[:10]
        }

    # Generate combined summary with full action list
    workflow["summary"] = generate_workflow_summary(workflow)

    return workflow


def generate_workflow_summary(workflow: Dict) -> Dict:
    """Generate end-to-end order journey by stitching Stage 1 + Stage 2."""

    # Extract key data
    prepaid = workflow.get("store_overview", {}).get("order_types", {}).get("prepaid", {})
    cod = workflow.get("store_overview", {}).get("order_types", {}).get("cod", {})
    attribution = workflow.get("fulfillment_details", {}).get("attribution", {})
    fulfillment_apps = workflow.get("fulfillment_app_capabilities", {})
    insights = workflow.get("order_processing_flow", {}).get("insights", [])

    # Build end-to-end order journey
    order_journey = {
        "prepaid_flow": [],
        "cod_flow": [],
        "fulfillment_app_workflow": {}
    }

    # === PREPAID ORDER JOURNEY ===
    prepaid_tags = prepaid.get("common_tags", [])
    order_journey["prepaid_flow"] = [
        {
            "step": 1,
            "stage": "shopify",
            "action": "Order Created",
            "details": f"Prepaid order received, tags applied: {', '.join(prepaid_tags[:5]) if prepaid_tags else 'none'}"
        },
        {
            "step": 2,
            "stage": "shopify",
            "action": "Risk Assessment",
            "details": "RTO risk evaluated (low/medium/high), shipping method assigned (Express/Standard)"
        },
        {
            "step": 3,
            "stage": "sync",
            "action": "Order Synced to Fulfillment App",
            "details": f"Order pushed to {', '.join(fulfillment_apps.keys()) if fulfillment_apps else 'fulfillment system'}"
        }
    ]

    # === COD ORDER JOURNEY ===
    cod_tags = cod.get("common_tags", [])
    order_journey["cod_flow"] = [
        {
            "step": 1,
            "stage": "shopify",
            "action": "Order Created",
            "details": f"COD order received, tags applied: {', '.join(cod_tags[:5]) if cod_tags else 'pending verification'}"
        },
        {
            "step": 2,
            "stage": "shopify",
            "action": "RTO Risk Assessment",
            "details": "Higher scrutiny for COD - RTO prediction tags applied, may require verification"
        },
        {
            "step": 3,
            "stage": "sync",
            "action": "Order Synced to Fulfillment App",
            "details": f"Order pushed to {', '.join(fulfillment_apps.keys()) if fulfillment_apps else 'fulfillment system'}"
        }
    ]

    # === ADD FULFILLMENT APP WORKFLOW STEPS (from Stage 2 browser observation) ===
    for app_name, app_data in fulfillment_apps.items():
        nav_sections = app_data.get("navigation_sections", [])
        # Use full action list for analysis
        actions = app_data.get("all_actions_for_analysis", app_data.get("available_actions", []))

        # Map navigation to order lifecycle stages
        app_workflow = []
        step_num = 4  # Continue from step 3

        # Extract meaningful navigation flow
        nav_texts = [n.get("text", "") for n in nav_sections]
        if nav_texts:
            app_workflow.append({
                "step": step_num,
                "stage": app_name.lower(),
                "action": "Order Appears in Queue",
                "details": f"Order lands in '{nav_texts[0] if nav_texts else 'New'}' section"
            })
            step_num += 1

        # Find key actions by purpose
        action_by_purpose = {}
        for action in actions:
            purpose = action.get("purpose", "action")
            if purpose not in action_by_purpose:
                action_by_purpose[purpose] = action.get("text", "")

        # Add shipment creation step
        if "create_shipment" in action_by_purpose or any("ship" in a.get("text", "").lower() for a in actions):
            ship_action = action_by_purpose.get("create_shipment", "Ship Now")
            app_workflow.append({
                "step": step_num,
                "stage": app_name.lower(),
                "action": "Create Shipment",
                "details": f"Merchant clicks '{ship_action}' to generate AWB and assign carrier"
            })
            step_num += 1

        # Add label/manifest step
        if "print_label" in action_by_purpose:
            app_workflow.append({
                "step": step_num,
                "stage": app_name.lower(),
                "action": "Print Labels & Manifest",
                "details": "Generate shipping labels and pickup manifest"
            })
            step_num += 1

        # Add tracking step
        if "tracking" in action_by_purpose:
            app_workflow.append({
                "step": step_num,
                "stage": app_name.lower(),
                "action": "Track Shipment",
                "details": "Monitor delivery status through carrier integration"
            })
            step_num += 1

        # Map navigation sections to order states
        order_states = []
        state_mapping = {
            "new": "Pending Processing",
            "ready to ship": "Awaiting Pickup",
            "pickups": "Pickup Scheduled",
            "in transit": "Out for Delivery",
            "delivered": "Delivered",
            "rto": "Return to Origin"
        }
        for nav in nav_sections:
            nav_text = nav.get("text", "").lower()
            for key, state in state_mapping.items():
                if key in nav_text:
                    order_states.append(state)
                    break

        if order_states:
            app_workflow.append({
                "step": step_num,
                "stage": app_name.lower(),
                "action": "Order Lifecycle",
                "details": f"Order moves through: {' → '.join(order_states)}"
            })

        order_journey["fulfillment_app_workflow"][app_name] = app_workflow

    # Combine into final prepaid/COD flows
    for app_name, app_steps in order_journey["fulfillment_app_workflow"].items():
        order_journey["prepaid_flow"].extend(app_steps)
        order_journey["cod_flow"].extend(app_steps)

    # Add carrier info
    carriers = attribution.get("carriers", [])
    avg_time = workflow.get("fulfillment_details", {}).get("avg_time_hours")

    return {
        "end_to_end_order_journey": order_journey,
        "carriers_used": carriers,
        "avg_fulfillment_time_hours": avg_time,
        "key_insights": [i.get("description") for i in insights if i.get("confidence", 0) > 0.8][:5]
    }


# ============== WebSocket ==============

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket endpoint for real-time updates."""
    await websocket.accept()
    state.connected_clients.append(websocket)

    logger.info(f"WebSocket client connected. Total clients: {len(state.connected_clients)}")

    # Send current state
    await websocket.send_text(json.dumps({
        "type": "init",
        "data": {
            "is_observing": state.is_observing,
            "stage1_complete": state.stage1_complete,
            "stage2_active": state.stage2_active,
            "findings": state.findings[-10:],  # Last 10 findings
            "apps_visited": list(state.visited_apps.keys())
        }
    }))

    try:
        while True:
            # Keep connection alive, receive any client messages
            data = await websocket.receive_text()
            message = json.loads(data)

            # Handle client commands
            if message.get("command") == "ping":
                await websocket.send_text(json.dumps({"type": "pong"}))

    except WebSocketDisconnect:
        state.connected_clients.remove(websocket)
        logger.info(f"WebSocket client disconnected. Total clients: {len(state.connected_clients)}")


# ============== Main ==============

if __name__ == "__main__":
    uvicorn.run(
        "server:app",
        host="0.0.0.0",
        port=8000,
        reload=True
    )
