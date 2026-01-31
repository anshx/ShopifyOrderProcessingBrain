"""
Browser Streaming Server with Playwright Observation

This server:
1. Connects to the running Chrome browser via CDP
2. Observes page changes and button/action detection
3. Sends findings to connected WebSocket clients
"""

import asyncio
import json
import logging
from datetime import datetime
from typing import Dict, List, Any, Optional
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
import uvicorn

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Browser Observation Agent")

# CORS for UI access
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# State
class ObservationState:
    def __init__(self):
        self.connected_clients: List[WebSocket] = []
        self.findings: List[Dict] = []
        self.current_url: str = ""
        self.is_observing: bool = False
        self.browser = None
        self.page = None

state = ObservationState()

# Fulfillment app detection
FULFILLMENT_APPS = {
    "shiprocket": {"name": "Shiprocket", "category": "fulfillment"},
    "delhivery": {"name": "Delhivery", "category": "fulfillment"},
    "unicommerce": {"name": "Unicommerce", "category": "fulfillment"},
    "pickrr": {"name": "Pickrr", "category": "fulfillment"},
    "eshipz": {"name": "eShipz", "category": "fulfillment"},
}

async def broadcast(message: Dict):
    """Send message to all connected clients."""
    data = json.dumps(message)
    disconnected = []
    for client in state.connected_clients:
        try:
            await client.send_text(data)
        except:
            disconnected.append(client)
    for client in disconnected:
        state.connected_clients.remove(client)

def detect_app(url: str) -> Optional[Dict]:
    """Detect if URL belongs to a fulfillment app."""
    url_lower = url.lower()
    for keyword, info in FULFILLMENT_APPS.items():
        if keyword in url_lower:
            return info
    return None

def categorize_button(text: str) -> str:
    """Categorize button by its text."""
    t = text.lower().strip()
    if any(w in t for w in ["ship", "create shipment", "generate awb"]):
        return "create_shipment"
    if any(w in t for w in ["label", "manifest", "print"]):
        return "print_label"
    if any(w in t for w in ["track", "tracking"]):
        return "tracking"
    if any(w in t for w in ["cancel", "return", "rto"]):
        return "cancel_return"
    if any(w in t for w in ["add", "create", "new"]):
        return "create"
    return "action"

async def scan_page_buttons(page) -> List[Dict]:
    """Scan all buttons on current page."""
    buttons = []
    try:
        elements = await page.query_selector_all("button, a[role='button'], [onclick], .btn, [class*='button']")
        for el in elements[:30]:  # Limit to 30
            try:
                text = await el.inner_text()
                text = text.strip()[:50]
                if text and len(text) > 1:
                    buttons.append({
                        "text": text,
                        "purpose": categorize_button(text)
                    })
            except:
                pass
    except Exception as e:
        logger.error(f"Error scanning buttons: {e}")
    return buttons

async def observe_browser():
    """Main observation loop - connects to Chrome via CDP."""
    from playwright.async_api import async_playwright

    state.is_observing = True
    logger.info("Starting browser observation...")

    try:
        playwright = await async_playwright().start()

        # Connect to Chrome via CDP (Chrome DevTools Protocol)
        # Chrome is running on display :99, we connect to its debug port
        browser = await playwright.chromium.connect_over_cdp("http://localhost:9222")
        state.browser = browser

        # Get the default context and page
        contexts = browser.contexts
        if contexts:
            pages = contexts[0].pages
            if pages:
                state.page = pages[0]

        if not state.page:
            logger.error("No page found in browser")
            return

        last_url = ""
        tracked_urls = set()

        while state.is_observing:
            await asyncio.sleep(2)

            try:
                current_url = state.page.url
                state.current_url = current_url

                # Check if URL changed
                url_key = current_url.split('?')[0]
                if url_key not in tracked_urls:
                    tracked_urls.add(url_key)

                    # Detect if fulfillment app
                    app_info = detect_app(current_url)

                    if app_info:
                        # Get page title
                        title = await state.page.title()

                        # Scan buttons
                        buttons = await scan_page_buttons(state.page)

                        finding = {
                            "type": "fulfillment_app",
                            "app_name": app_info["name"],
                            "category": app_info["category"],
                            "page_title": title,
                            "url": current_url,
                            "actions_available": buttons,
                            "timestamp": datetime.now().isoformat()
                        }

                        state.findings.append(finding)

                        # Broadcast to UI
                        await broadcast({
                            "type": "finding",
                            "data": finding
                        })

                        logger.info(f"Found: {app_info['name']} - {title}")

                    # Always broadcast current page status
                    await broadcast({
                        "type": "page_change",
                        "data": {
                            "url": current_url,
                            "is_fulfillment_app": app_info is not None
                        }
                    })

            except Exception as e:
                logger.error(f"Observation error: {e}")
                await asyncio.sleep(5)

    except Exception as e:
        logger.error(f"Browser connection error: {e}")
    finally:
        state.is_observing = False

@app.on_event("startup")
async def startup():
    """Start observation on server startup."""
    asyncio.create_task(observe_browser())

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket for real-time updates to UI."""
    await websocket.accept()
    state.connected_clients.append(websocket)
    logger.info(f"Client connected. Total: {len(state.connected_clients)}")

    # Send current state
    await websocket.send_text(json.dumps({
        "type": "init",
        "data": {
            "findings": state.findings,
            "current_url": state.current_url,
            "is_observing": state.is_observing
        }
    }))

    try:
        while True:
            # Keep connection alive, receive any messages
            data = await websocket.receive_text()
            msg = json.loads(data)

            # Handle commands from UI
            if msg.get("type") == "get_findings":
                await websocket.send_text(json.dumps({
                    "type": "findings",
                    "data": state.findings
                }))

    except WebSocketDisconnect:
        state.connected_clients.remove(websocket)
        logger.info(f"Client disconnected. Total: {len(state.connected_clients)}")

@app.get("/api/status")
async def get_status():
    """Get current observation status."""
    return {
        "is_observing": state.is_observing,
        "current_url": state.current_url,
        "findings_count": len(state.findings)
    }

@app.get("/api/findings")
async def get_findings():
    """Get all findings."""
    return {"findings": state.findings}

@app.post("/api/reset")
async def reset():
    """Reset findings."""
    state.findings = []
    return {"status": "reset"}

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
