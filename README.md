# Shopify Order Intelligence Agent

A multi-agent AI system that understands how a Shopify merchant processes orders (prepaid, COD, confirmations, address updates) so your fulfillment app can co-exist with other apps like Shiprocket, Unicommerce, etc.

## Features

- **API Intelligence**: Analyzes order patterns via Shopify REST API
- **Smart Sampling**: Selects diverse orders to maximize pattern detection
- **LLM-Driven Analysis**: No hardcoded rules - Claude analyzes patterns intelligently
- **Browser Intelligence**: Optional Playwright-based admin inspection
- **Interactive Q&A**: Multiple-choice questions to clarify workflows
- **Workflow Generation**: Builds complete workflow models for each order type

## Quick Start

### 1. Installation

```bash
# Clone the repository
cd shopify-order-intel

# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Install Playwright browsers (optional - for browser automation)
playwright install chromium
```

### 2. Configuration

```bash
# Copy example env file
cp .env.example .env

# Edit with your credentials
nano .env
```

Required environment variables:
- `ANTHROPIC_API_KEY`: Your Anthropic API key
- `SHOPIFY_STORE_URL`: Your store URL (e.g., `mystore.myshopify.com`)
- `SHOPIFY_ACCESS_TOKEN`: Shopify Admin API access token

### 3. Run Analysis

```bash
# Full analysis with Q&A
python main.py analyze

# Quick scan (API only, no Q&A)
python main.py quick-scan

# With custom parameters
python main.py analyze --store mystore.myshopify.com --days 14
```

## Usage

### CLI Commands

```bash
# Analyze merchant workflow (interactive)
python main.py analyze [OPTIONS]
  --store, -s    Shopify store URL
  --token, -t    Access token
  --days, -d     Days of order history (default: 7)
  --skip-browser Skip browser inspection
  --debug        Enable debug logging
  --output, -o   Save results to file

# Quick API-only scan
python main.py quick-scan [OPTIONS]

# List saved reports
python main.py list-reports [--store STORE_URL]

# Show a saved report
python main.py show-report <REPORT_FILE>

# Show version
python main.py version
```

### Example Session

```
$ python main.py analyze

┌─────────────────────────────────────────────────────┐
│  🔍 Shopify Order Intelligence Agent                │
└─────────────────────────────────────────────────────┘

Shopify store URL: mystore.myshopify.com
Access token: ********

⠋ Fetching orders via API...
✓ API analysis complete (analyzed 150 orders)

════════════════════════════════════════════════════════
                    API FINDINGS
════════════════════════════════════════════════════════

Order Buckets Analyzed:
┌──────────────┬───────┬─────────────────────────────────┐
│ Type         │ Count │ Key Patterns                    │
├──────────────┼───────┼─────────────────────────────────┤
│ Prepaid      │ 80    │ Avg fulfillment: 2.5 hours      │
│ COD          │ 55    │ Tags: "confirmed", "ivr-done"   │
│ Partial Paid │ 15    │ Tags: "deposit-received"        │
└──────────────┴───────┴─────────────────────────────────┘

... (questions and workflow generation follow)
```

## Architecture

```
                    ┌─────────────────────────┐
                    │   ORCHESTRATOR AGENT    │
                    │   (Coordinates flow)    │
                    └───────────┬─────────────┘
                                │
            ┌───────────────────┼───────────────────┐
            │                   │                   │
            ▼                   ▼                   ▼
   ┌────────────────┐  ┌────────────────┐  ┌────────────────┐
   │ API INTEL      │  │ BROWSER INTEL  │  │ MERCHANT QA    │
   │ AGENT          │  │ AGENT          │  │ AGENT          │
   │                │  │                │  │                │
   │ - Fetch orders │  │ - Observe UI   │  │ - Ask questions│
   │ - Analyze tags │  │ - Capture      │  │ - Build        │
   │ - Detect apps  │  │   network      │  │   workflows    │
   └────────────────┘  └────────────────┘  └────────────────┘
```

## Testing

```bash
# Test API agent independently
python test_api_agent.py test-connection
python test_api_agent.py test-fetch
python test_api_agent.py test-diversity

# Test browser agent (requires credentials)
python test_browser_agent.py test-browser-launch
python test_browser_agent.py test-button-detection

# Test Q&A agent with mock data
python test_qa_agent.py test-question-generation
python test_qa_agent.py test-interactive-qa

# End-to-end tests
python test_e2e.py test-mock-flow
python test_e2e.py test-real-flow --auto
```

## Project Structure

```
shopify-order-intel/
├── main.py                     # CLI entry point
├── config.py                   # Configuration
├── requirements.txt            # Dependencies
│
├── agents/
│   ├── orchestrator.py         # Coordinates sub-agents
│   ├── api_intel_agent.py      # API-based intelligence
│   ├── browser_intel_agent.py  # Browser automation
│   └── merchant_qa_agent.py    # Q&A with merchant
│
├── tools/
│   ├── shopify_api.py          # Shopify API client
│   ├── browser_tools.py        # Playwright tools
│   └── analysis_tools.py       # Pattern analysis
│
├── models/
│   ├── database.py             # SQLite models
│   └── schemas.py              # Pydantic schemas
│
├── prompts/                    # Agent system prompts
├── storage/                    # SQLite database
└── intel_reports/              # Saved reports
```

## Key Design Decisions

1. **API-First**: Always gather API intelligence first (non-invasive)
2. **Smart Sampling**: Select diverse orders, not random ones
3. **LLM Analysis**: No hardcoded patterns - Claude infers meaning
4. **Multiple Choice Only**: Merchant Q&A uses selectable options
5. **Content-Based Filtering**: Browser tools detect order relevance by content, not hardcoded URLs

## Shopify API Requirements

Your Shopify app needs these scopes:
- `read_orders` - Fetch order data
- `read_products` - Optional, for product context
- `read_fulfillments` - Track fulfillment sources

## License

MIT
