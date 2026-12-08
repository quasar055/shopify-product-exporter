import csv, io, json, logging, os, re, time, requests
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

logging.basicConfig(level=logging.INFO)
TOKEN = os.environ["BOT_TOKEN"]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}

CSV_FIELDS = [
    "Type", "SKU", "Name", "Published", "Is featured?",
    "Visibility in catalog", "Short description", "Description",
    "Tax status", "In stock?", "Stock",
    "Backorders allowed?", "Sold individually?",
    "Weight (kg)", "Allow customer reviews?",
    "Sale price", "Regular price",
    "Categories", "Tags", "Images",
    "Attribute 1 name", "Attribute 1 value(s)", "Attribute 1 visible", "Attribute 1 global",
    "Attribute 2 name", "Attribute 2 value(s)", "Attribute 2 visible", "Attribute 2 global",
    "Attribute 3 name", "Attribute 3 value(s)", "Attribute 3 visible", "Attribute 3 global",
    "Parent", "Position",
]

def blank():
    return {k: "" for k in CSV_FIELDS}

def fetch_all(domain):
    base, page, products, seen = f"https://{domain}", 1, [], set()
    session = requests.Session()
    session.headers.update(HEADERS)
    session.get(f"https://{domain}", timeout=15)  # warm up

    while True:
        url = f"{base}/products.json?limit=250&page={page}"
        try:
            r = session.get(url, timeout=15)
            if r.status_code == 429:
                time.sleep(10)
                continue
            if r.status_code != 200:
                break
            data = r.json()
        except Exception:
            break

        batch = data.get("products", [])
        new = [p for p in batch if p["handle"] not in seen]
        for p in new:
            seen.add(p["handle"])
        products.extend(new)

        if len(batch) < 250:
            break
        page += 1
        time.sleep(2)

    return products

def to_rows(product, pos):
    rows = []
    handle  = product.get("handle", "")
    title   = product.get("title", "")
    body    = product.get("body_html", "") or ""
    vendor  = product.get("vendor", "")
    ptype   = product.get("product_type", "")
    tags    = ", ".join(product.get("tags", []))
    options = [o for o in product.get("options", []) if o.get("name", "").lower() != "title"]
    variants= product.get("variants", [])
    images  = product.get("images", [])
    img_str = "|".join(i["src"] for i in sorted(images, key=lambda x: x.get("position", 0)) if i.get("src"))
    short   = re.sub(r'<[^>]+>', '', body).strip()[:300]

    def prices(v):
        cp = v.get("compare_at_price") or ""
        sp = v.get("price", "")
        return (cp, sp) if cp else (sp, "")

    if len(variants) <= 1 or not options:
        v = variants[0] if variants else {}
        reg, sale = prices(v)
        r = blank()
        r.update({
            "Type": "simple", "SKU": v.get("sku", "") or handle,
            "Name": title, "Published": "1",
            "Visibility in catalog": "visible",
            "Short description": short, "Description": body,
            "Tax status": "taxable",
            "In stock?": "1" if v.get("available") else "0",
            "Stock": "100", "Backorders allowed?": "0",
            "Sold individually?": "0", "Allow customer reviews?": "1",
            "Regular price": reg, "Sale price": sale,
            "Categories": ptype or vendor, "Tags": tags,
            "Images": img_str, "Position": pos,
        })
        rows.append(r)
    else:
        all_p = [float(v.get("price", 0) or 0) for v in variants]
        all_c = [float(v.get("compare_at_price", 0) or 0) for v in variants if v.get("compare_at_price")]
        reg = str(min(all_c)) if all_c else (str(min(all_p)) if all_p else "")
        sale = str(min(all_p)) if all_c else ""
        r = blank()
        r.update({
            "Type": "variable", "SKU": handle,
            "Name": title, "Published": "1",
            "Visibility in catalog": "visible",
            "Short description": short, "Description": body,
            "Tax status": "taxable", "In stock?": "1",
            "Backorders allowed?": "0", "Sold individually?": "0",
            "Allow customer reviews?": "1",
            "Regular price": reg, "Sale price": sale,
            "Categories": ptype or vendor, "Tags": tags,
            "Images": img_str, "Position": pos,
        })
        for i, opt in enumerate(options[:3], 1):
            r[f"Attribute {i} name"]     = opt.get("name", "")
            r[f"Attribute {i} value(s)"] = "|".join(opt.get("values", []))
            r[f"Attribute {i} visible"]  = "1"
            r[f"Attribute {i} global"]   = "0"
        rows.append(r)

        for v in variants:
            reg_v, sale_v = prices(v)
            vr = blank()
            vr.update({
                "Type": "variation",
                "SKU": v.get("sku", "") or f"{handle}-{v.get('id', '')}",
                "Name": title, "Published": "1",
                "In stock?": "1" if v.get("available") else "0",
                "Stock": "100", "Regular price": reg_v, "Sale price": sale_v,
                "Parent": handle,
            })
            for i, opt in enumerate(options[:3], 1):
                vr[f"Attribute {i} name"]     = opt.get("name", "")
                vr[f"Attribute {i} value(s)"] = v.get(f"option{i}", "") or ""
            rows.append(vr)

    return rows

async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 Send me a Shopify store domain and I'll export all products as a WooCommerce CSV.\n\n"
        "Example:\n`sendaeol.com`",
        parse_mode="Markdown"
    )

async def handle_domain(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    raw    = update.message.text.strip()
    domain = re.sub(r'^https?://', '', raw).strip().strip('/')

    if '.' not in domain:
        await update.message.reply_text("That doesn't look like a domain. Send something like: `sendaeol.com`", parse_mode="Markdown")
        return

    msg = await update.message.reply_text(f"⏳ Fetching products from *{domain}* …", parse_mode="Markdown")

    products = fetch_all(domain)

    if not products:
        await msg.edit_text(
            f"❌ Could not get products from *{domain}*.\n\n"
            "The store may be protected by Cloudflare. Try a different store.",
            parse_mode="Markdown"
        )
        return

    await msg.edit_text(f"✅ Got {len(products)} products. Building CSV …", parse_mode="Markdown")

    rows = []
    for i, p in enumerate(products, 1):
        rows.extend(to_rows(p, i))

    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=CSV_FIELDS)
    writer.writeheader()
    writer.writerows(rows)
    output.seek(0)

    filename = f"{domain}.csv"
    await update.message.reply_document(
        document=output.read().encode("utf-8"),
        filename=filename,
        caption=f"✅ *{domain}* — {len(products)} products exported.\nImport: WooCommerce → Products → Import",
        parse_mode="Markdown"
    )
    await msg.delete()

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_domain))
    app.run_polling()

if __name__ == "__main__":
    main()
