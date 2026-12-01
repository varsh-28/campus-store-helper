#!/usr/bin/env python3
"""Campus Store MCP Server — read-only inventory tools."""

import json
import sys
from pathlib import Path

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

# ---------------------------------------------------------------------------
# Load inventory
# ---------------------------------------------------------------------------

INVENTORY_PATH = Path(__file__).parent / "inventory.json"


def load_inventory() -> list[dict]:
    """Load and return the products list from inventory.json."""
    with INVENTORY_PATH.open(encoding="utf-8") as f:
        data = json.load(f)
    return data["products"]


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def search_products(query: str) -> list[dict]:
    """Return products whose name, category, or description match the query."""
    q = query.lower().strip()
    results = []
    for product in load_inventory():
        searchable = " ".join([
            product["name"],
            product["category"],
            product.get("description", ""),
        ]).lower()
        if q in searchable:
            results.append({
                "id": product["id"],
                "name": product["name"],
                "category": product["category"],
                "variants": [v["name"] for v in product.get("variants", [])],
            })
    return results


def get_product_stock(product_id: str, variant: str | None = None) -> dict:
    """Return the stock level for a product, optionally filtered by variant."""
    product_id = product_id.strip().lower()
    for product in load_inventory():
        if product["id"].lower() == product_id:
            stock: dict[str, int] = product.get("stock", {})
            if variant:
                v = variant.strip()
                if v in stock:
                    return {
                        "product_id": product["id"],
                        "product_name": product["name"],
                        "variant": v,
                        "stock_level": stock[v],
                        "in_stock": stock[v] > 0,
                    }
                # Case-insensitive fallback
                for key, qty in stock.items():
                    if key.lower() == v.lower():
                        return {
                            "product_id": product["id"],
                            "product_name": product["name"],
                            "variant": key,
                            "stock_level": qty,
                            "in_stock": qty > 0,
                        }
                return {"error": f"Variant '{variant}' not found for product '{product_id}'."}
            # Return all variants
            return {
                "product_id": product["id"],
                "product_name": product["name"],
                "stock": stock,
                "in_stock": any(qty > 0 for qty in stock.values()),
            }
    return {"error": f"Product '{product_id}' not found."}


def get_product_info(product_id: str) -> dict:
    """Return full details for a product."""
    product_id = product_id.strip().lower()
    for product in load_inventory():
        if product["id"].lower() == product_id:
            return {
                "id": product["id"],
                "name": product["name"],
                "category": product["category"],
                "description": product.get("description", ""),
                "price": product.get("price"),
                "variants": product.get("variants", []),
            }
    return {"error": f"Product '{product_id}' not found."}


# ---------------------------------------------------------------------------
# MCP server wiring
# ---------------------------------------------------------------------------

server = Server("campus-store")


@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="search_products",
            description=(
                "Search the campus store inventory by keyword. "
                "Returns matching products with their ID, name, category, and available variants. "
                "Use this first to resolve an ambiguous product reference before checking stock."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search term, e.g. 'hoodie', 'blue cap', 'notebook'.",
                    }
                },
                "required": ["query"],
            },
        ),
        Tool(
            name="get_product_stock",
            description=(
                "Return the current stock level for a specific product. "
                "Supply the product ID from search_products. "
                "Optionally supply a variant (e.g. 'L', 'ruled') to check a single size or style."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "product_id": {
                        "type": "string",
                        "description": "Product ID as returned by search_products.",
                    },
                    "variant": {
                        "type": "string",
                        "description": "Optional variant name (size, colour, style).",
                    },
                },
                "required": ["product_id"],
            },
        ),
        Tool(
            name="get_product_info",
            description=(
                "Return full details for a product: name, category, description, price, and variants. "
                "Use when a customer asks about sizing options, price, or product description."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "product_id": {
                        "type": "string",
                        "description": "Product ID as returned by search_products.",
                    }
                },
                "required": ["product_id"],
            },
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    if name == "search_products":
        query = arguments.get("query", "")
        if not query:
            result = {"error": "query is required."}
        else:
            result = search_products(query)

    elif name == "get_product_stock":
        product_id = arguments.get("product_id", "")
        if not product_id:
            result = {"error": "product_id is required."}
        else:
            variant = arguments.get("variant")
            result = get_product_stock(product_id, variant)

    elif name == "get_product_info":
        product_id = arguments.get("product_id", "")
        if not product_id:
            result = {"error": "product_id is required."}
        else:
            result = get_product_info(product_id)

    else:
        result = {"error": f"Unknown tool: {name}"}

    return [TextContent(type="text", text=json.dumps(result, indent=2))]


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def main() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
