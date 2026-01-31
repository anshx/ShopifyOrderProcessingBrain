import os
from dotenv import load_dotenv

load_dotenv()

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
SHOPIFY_STORE_URL = os.getenv("SHOPIFY_STORE_URL")  # e.g., "mystore.myshopify.com"
SHOPIFY_ACCESS_TOKEN = os.getenv("SHOPIFY_ACCESS_TOKEN")

# Optional for browser automation
SHOPIFY_ADMIN_EMAIL = os.getenv("SHOPIFY_ADMIN_EMAIL")
SHOPIFY_ADMIN_PASSWORD = os.getenv("SHOPIFY_ADMIN_PASSWORD")

# Database
DATABASE_PATH = os.getenv("DATABASE_PATH", "storage/intel.db")
