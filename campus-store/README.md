# Campus Store MCP Server

A read-only [Model Context Protocol (MCP)](https://modelcontextprotocol.io) server that lets AI assistants like **IBM Bob** answer questions about a campus store's inventory in real time.

---

## What is this?

This project exposes a campus store's product catalogue as a set of AI-callable tools. Once registered, an AI assistant can answer questions like:

- *"Is the large Campus Classic Hoodie in stock?"*
- *"What's on sale right now?"*
- *"Which items are running low on stock?"*
- *"Show me everything in the drinkware category."*

---

## Project Structure

```
campus-store/
├── server.py          # MCP server — defines all tools
├── inventory.json     # Product catalogue (23 products, 7 categories)
├── requirements.txt   # Python dependencies
└── README.md          # This file
```

---

## Prerequisites

- **Python 3.11+** — [Download here](https://www.python.org/downloads/)
  - During installation on Windows, check **"Add Python to PATH"**
- **mcp** Python package (installed in Step 2 below)

---

## Setup

### Step 1 — Clone the repository

```bash
git clone https://github.com/varsh-28/campus-store-helper.git
cd campus-store-helper
```

### Step 2 — Install dependencies

```bash
pip install -r requirements.txt
```

> On Windows, if `pip` is not found, use:
> ```bash
> python -m pip install -r requirements.txt
> ```

### Step 3 — Verify the server works

Run the smoke test to confirm everything loads correctly:

```bash
python -c "
import json
from server import load_inventory, search_products, get_product_stock

products = load_inventory()
print('Products loaded:', len(products))

result = json.loads(search_products('hoodie'))
print('Hoodie search results:', len(result))

result = json.loads(get_product_stock('hoodie-classic', 'L-Black'))
print('L-Black stock:', result['stock_level'])
"
```

Expected output:
```
Products loaded: 23
Hoodie search results: 2
L-Black stock: 25
```

---

## Registering with IBM Bob

To use this server as a live MCP tool inside IBM Bob:

### Step 1 — Create the Bob workspace config

Create a file at `.bob/mcp.json` inside the project folder:

```json
{
  "mcpServers": {
    "campus-store": {
      "command": "C:\\Users\\<YourName>\\AppData\\Local\\Programs\\Python\\Python313\\python.exe",
      "args": ["C:\\full\\path\\to\\campus-store\\server.py"]
    }
  }
}
```

> Replace `<YourName>` and the path to `server.py` with your actual values.
>
> **Tip:** Use the full absolute path for both `command` and `args` to ensure Bob can find them regardless of its working directory.

### Step 2 — Reload Bob

1. Open **Bob Settings** (gear icon in the Bob panel)
2. Navigate to **MCP**
3. Click the **🔄 refresh** button

You should see **campus-store** listed with status 🟢 **Connected** and all 14 tools visible.

### Step 3 — Test it

Ask Bob directly in chat:

> *"Search the campus store for notebooks"*
> *"What categories does the campus store have?"*
> *"Show me products with low stock"*

---

## Available Tools

### Read tools

| Tool | Description |
|------|-------------|
| `search_products(query)` | Free-text search across name, category, description, and tags |
| `get_product_stock(product_id, variant?)` | Stock level for a product, optionally filtered by variant |
| `get_product_info(product_id)` | Full details: price, variants, rating, discounts, related products |
| `list_categories()` | All available categories with product counts |
| `get_products_by_category(category)` | All products in a given category |
| `get_low_stock(threshold?)` | Variants at or below a stock threshold (default: 5) |
| `get_all_products()` | Full catalogue summary |
| `get_sale_items()` | All products currently on sale, sorted by saving % |
| `get_price_range(min_price?, max_price?)` | Products whose effective price falls within a range |
| `get_recommended(product_id)` | Related products for a given item |
| `get_new_arrivals()` | All products tagged as new arrivals |
| `get_bestsellers()` | All products tagged as bestsellers, sorted by rating |

### Write tools (require API key)

> Set the `CAMPUS_STORE_API_KEY` environment variable before starting the server, then pass the same value as the `api_key` argument.

| Tool | Description |
|------|-------------|
| `update_stock(product_id, variant, quantity, api_key)` | Set the stock level for a specific variant |
| `add_product(product_id, name, category, …, api_key)` | Add a new product to the inventory |

---

## Inventory Overview

| Category | Products |
|----------|---------|
| `hoodies` | Campus Classic Hoodie, Campus Zip-Up Hoodie |
| `apparel` | Campus Logo T-Shirt, Campus Sweatpants, Campus Varsity Jacket |
| `caps` | Campus Snapback Cap, Campus Dad Cap |
| `stationery` | Campus Notebook A5, Campus Notebook A4, Campus Pen Set, Campus Highlighter Set |
| `drinkware` | Campus Water Bottle 500ml, Campus Water Bottle 1L, Campus Ceramic Mug |
| `accessories` | Campus Tote Bag, Campus Lanyard, Campus Keychain, Campus Sticker Pack, Campus Backpack 25L, Campus Art Poster |
| `tech` | Campus USB Drive 32GB, Campus Mousepad, Campus Phone Stand |

Each product includes:
- Colour and size **variants**
- Regular, **member**, **bulk**, and **sale** pricing
- **Rating**, **tags**, **SKU**, **image URL**, and **related products**

---

## Adding New Products

Edit [`inventory.json`](inventory.json) and add an entry to the `"products"` array:

```json
{
  "id": "your-product-id",
  "name": "Product Name",
  "category": "category-name",
  "description": "Short description.",
  "price": 19.99,
  "member_price": 16.99,
  "bulk_price": { "quantity": 10, "price": 15.99 },
  "sale_price": null,
  "sale_ends": null,
  "sku": "SKU-001",
  "image_url": "https://example.com/image.jpg",
  "rating": 4.5,
  "tags": ["tag1", "tag2"],
  "related_products": ["other-product-id"],
  "variants": [
    { "name": "S", "attribute": "size" }
  ],
  "stock": {
    "S": 10
  }
}
```

No server restart is needed — `inventory.json` is read fresh on every tool call.

---

## License

MIT
