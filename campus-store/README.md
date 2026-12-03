# Campus Store MCP Server

An AI-powered inventory backend for a campus merchandise store, built as a [Model Context Protocol (MCP)](https://modelcontextprotocol.io) server in Python. It connects IBM Bob to a live product catalogue so students and staff can query and manage inventory through natural language.

---

## Features

- **16 MCP tools** — 12 read (open) + 4 write (API key protected)
- **23 products** across 7 categories: hoodies, apparel, caps, stationery, drinkware, accessories, tech
- **Security hardening** — constant-time auth, lockout, rate limiting, input sanitization, audit logging
- **Two Bob personas** — Campus Store Assistant (students) and Store Admin (staff)
- **Atomic writes** — inventory persisted safely via `.tmp`-swap pattern

---

## Quick start

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Set the API key (protects write tools)

Generate a secure key:
```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Then set it in `C:\Users\<you>\.bob\mcp.json` under `env`:
```json
"env": {
  "CAMPUS_STORE_API_KEY": "your-generated-key-here"
}
```

> Without a key the server runs in **open mode** — write tools are unprotected. Never deploy open mode on a shared machine.

### 3. Run the server manually (optional — Bob starts it automatically)

```bash
python server.py
```

### 4. Register with Bob

Ensure `~/.bob/mcp.json` has the `campus-store` entry (already done if you followed setup):
```json
{
  "mcpServers": {
    "campus-store": {
      "command": "py",
      "args": ["C:\\path\\to\\campus-store\\server.py"],
      "env": { "CAMPUS_STORE_API_KEY": "your-key" }
    }
  }
}
```

Reload Bob (`Ctrl+Shift+P` → **Developer: Reload Window**) and confirm the plug icon shows `campus-store` with a green dot.

---

## Tool reference

### Read tools (no auth required)

| Tool | Description |
|---|---|
| `search_products` | Keyword search across name, category, description, tags |
| `get_product_info` | Full product details including all pricing tiers |
| `get_product_stock` | Stock levels by product and optional variant |
| `list_categories` | All categories with product counts |
| `get_products_by_category` | All products in a category (partial match supported) |
| `get_all_products` | Full catalogue summary |
| `get_sale_items` | Products currently on sale, sorted by saving % |
| `get_price_range` | Products within a budget (uses sale price when lower) |
| `get_recommended` | Related products for a given item |
| `get_new_arrivals` | Products tagged `new` |
| `get_bestsellers` | Products tagged `bestseller`, sorted by rating |
| `get_low_stock` | Variants at or below a stock threshold |

### Write tools (API key required)

| Tool | Description |
|---|---|
| `update_stock` | Set stock quantity for a specific product variant |
| `add_product` | Add a brand-new product to the catalogue |
| `update_product_info` | Update price, description, sale, tags, etc. for existing product |
| `delete_product` | Permanently remove a product from the catalogue |

---

## Bob modes

| Mode | Purpose | Slug |
|---|---|---|
| **Campus Store Assistant** | Student-facing — browse, search, check stock, find deals | `campus-store-assistant` |
| **Store Admin** | Staff-facing — update stock, add/edit/delete products | `store-admin` |

---

## Configuration via environment variables

| Variable | Default | Description |
|---|---|---|
| `CAMPUS_STORE_API_KEY` | *(empty — open mode)* | Secret key for write tool auth |
| `CAMPUS_STORE_RATE_READ` | `60` | Max read tool calls per 60s |
| `CAMPUS_STORE_RATE_WRITE` | `20` | Max write tool calls per 60s |
| `CAMPUS_STORE_RATE_ADD` | `10` | Max `add_product` calls per 60s |

---

## Security

- **Constant-time key comparison** via `hmac.compare_digest` — prevents timing attacks
- **Lockout** after 10 failed auth attempts (5-minute cooldown, auto-resets)
- **Rate limiting** — sliding-window per tool, thread-safe
- **Input sanitization** — control characters stripped, 500-char field length cap
- **Inventory schema validation** on every load — catches corrupt JSON before it reaches tools
- **Audit logging** to `audit.log` — every tool call logged with outcome; `api_key` always redacted
- **Rotating log** — capped at 5 MB × 5 backups (~25 MB max)

---

## Project structure

```
campus-store/
├── server.py          # MCP server — all 16 tools
├── inventory.json     # Product catalogue (source of truth)
├── requirements.txt   # Python dependencies
├── audit.log          # Runtime audit log (git-ignored)
├── .bob/
│   └── custom_modes.yaml   # Bob persona definitions
└── README.md
```

---

## Example interactions

### As a student (Campus Store Assistant mode)

> *"Do you have hoodies in size L?"* → `get_product_stock`  
> *"What's on sale right now?"* → `get_sale_items`  
> *"What can I buy for under $15?"* → `get_price_range`  
> *"What goes with this backpack?"* → `get_recommended`  

### As staff (Store Admin mode)

> *"Update hoodie-classic L-Black stock to 50"* → `update_stock`  
> *"Put the zip hoodie on sale at $39.99 until 2026-12-31"* → `update_product_info`  
> *"Add a new Campus Polo shirt"* → `add_product`  
> *"Delete the sticker-pack product"* → `delete_product`  
