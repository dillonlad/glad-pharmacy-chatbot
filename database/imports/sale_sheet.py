"""
Apply a supplier promotions spreadsheet (.xlsx) to the shop: reset stock, set prices, and start
one sale per discount level.

    python -m database.imports.sale_sheet <sheet.xlsx>            # dry run: report only, rolls back
    python -m database.imports.sale_sheet <sheet.xlsx> --commit   # write to the database

Needs the usual db_* environment variables (see database/session.py). Everything happens in one
transaction, so a failure part-way changes nothing.

What it does, in order:
1. Ends every ongoing sale (start_date <= now < end_date) by setting its end_date to now.
   Sales that haven't started yet are left alone and listed in the report.
2. Sets every IN_STOCK product to OUT_OF_STOCK. DISCONTINUED products keep that status unless
   they're on the sheet. stock_quantity is never touched.
3. Matches each sheet row to products: by PIP code first (digits only, a 6-digit code is
   zero-padded to 7, as stored), then by barcode/EAN (also tried zero-padded to 13 digits, since
   Excel drops leading zeros). A PIP code can be on more than one product (a repackaged product
   keeps its PIP code), so a row can match several. A row that matches nothing creates a new
   product (hidden, 20% VAT, no categories or images) if it has a name and a price.
4. Sets each matched product's sale_price to the sheet's RSP.
5. Creates one sale per distinct "% off" on the sheet, starting now and ending one calendar month
   later (--months to change).
6. Links each product to the sale for its row's "% off". Rows with no discount get no sale.
7. Sets every product on the sheet to IN_STOCK.

Columns are found by their header text (see COLUMN_HINTS); pass --pip-col etc. with the exact
header if a guess is wrong. The header row is the first of the top 30 rows that names both a PIP
code and a barcode column.
"""
import argparse
import calendar
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import openpyxl
from sqlalchemy import select, update

from database import SessionLocal
from database.models import Products, SaleItems, Sales, StockStatus

COLUMN_HINTS: dict[str, list[str]] = {
    # key: header fragments, most specific first (headers are lower-cased, punctuation squashed)
    'pip': ['pip code', 'pipcode', 'pip'],
    'barcode': ['barcode', 'ean', 'upc', 'gtin'],
    'rsp': ['rsp', 'rrp', 'normal retail', 'retail price', 'retail', 'selling price', 'price'],
    'offer': ['offer retail', 'offer rsp', 'offer rrp', 'offer price', 'promo price', 'promo retail'],
    'discount': ['% off', 'percent off', 'discount', 'saving', 'promo %', 'off', '%'],
    'name': ['description', 'product name', 'product', 'item', 'name', 'title'],
}
OPTIONAL_COLUMNS = {'barcode', 'offer', 'discount', 'name'}  # one of offer/discount is required


def round_discount(pct: Decimal) -> Decimal | None:
    """Nearest 0.5%, keeping thirds as 33.33/66.67, so near-identical offers share one sale."""
    for third in (Decimal('33.33'), Decimal('66.67')):
        if abs(pct - third) < Decimal('0.4'):
            return third
    rounded = (pct * 2).quantize(Decimal('1'), rounding=ROUND_HALF_UP) / 2
    return rounded.quantize(Decimal('0.01')) if 0 < rounded < 100 else None


def load_env_file(path: str) -> None:
    """KEY=VALUE lines (blank lines, # comments and optional quotes allowed) into os.environ."""
    with open(path, encoding='utf-8-sig') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.removeprefix('export ').split('=', 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
                value = value[1:-1]
            os.environ.setdefault(key.strip(), value)


# ---------------------------------------------------------------------------------------------
# Cell clean-up
# ---------------------------------------------------------------------------------------------

def digits(value) -> str | None:
    """Digits of a code cell. Excel gives codes as int, float (5000347033049.0) or text ("012-3456")."""
    if value is None:
        return None
    if isinstance(value, float):
        value = int(value) if value.is_integer() else value
    text = str(value).strip()
    if re.fullmatch(r'\d+\.0+', text):
        text = text.split('.')[0]
    code = re.sub(r'[\s\-]', '', text)
    return code if code.isdigit() and int(code) != 0 else None


def clean_pipcode(value) -> str | None:
    code = digits(value)
    if code is None:
        return None
    if len(code) == 6:
        code = code.zfill(7)
    return code if len(code) == 7 else None


def barcode_candidates(value) -> list[str]:
    code = digits(value)
    if code is None or len(code) < 8:
        return []
    candidates = [code]
    if len(code) < 13:
        candidates.append(code.zfill(13))
    return candidates


def clean_price(value) -> Decimal | None:
    if value is None or str(value).strip() == '':
        return None
    try:
        price = Decimal(str(value).replace('£', '').replace(',', '').strip())
    except InvalidOperation:
        return None
    return price.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) if price > 0 else None


def clean_discount(cell) -> Decimal | None:
    """Percent off as 0-100. Accepts 20, "20%", "20% off", and Excel percentages (0.2 shown as 20%)."""
    value = cell.value
    if value is None or str(value).strip() == '':
        return None
    is_percent_format = '%' in (cell.number_format or '')
    if isinstance(value, (int, float)):
        pct = Decimal(str(value))
        if is_percent_format or pct < 1:
            pct *= 100
    else:
        match = re.search(r'\d+(?:\.\d+)?', str(value))
        if not match:
            return None
        pct = Decimal(match.group())
    return round_discount(pct)


def offer_discount(rsp: Decimal | None, offer_value) -> Decimal | None:
    """Percent off implied by an offer price: 1 - offer / RSP. None when there's no offer, or it isn't lower."""
    offer = clean_price(offer_value)
    if rsp is None or offer is None or offer >= rsp:
        return None
    return round_discount((1 - Decimal(str(offer_value)) / rsp) * 100)


def normalise_header(value) -> str:
    return ' '.join(re.sub(r'[^a-z0-9%]+', ' ', str(value or '').lower()).split())


def slugify(value: str) -> str:
    value = value.lower().replace('&', ' and ').replace("'", '')
    return re.sub(r'[^a-z0-9]+', '-', value).strip('-')


def add_months(value: datetime, months: int) -> datetime:
    month_index = value.month - 1 + months
    year, month = value.year + month_index // 12, month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def format_pct(pct: Decimal) -> str:
    return f'{pct.normalize():f}'


# ---------------------------------------------------------------------------------------------
# Reading the sheet
# ---------------------------------------------------------------------------------------------

@dataclass
class SheetRow:
    row_number: int
    pipcode: str | None
    barcodes: list[str]
    rsp: Decimal | None
    discount: Decimal | None
    name: str | None
    raw_pip: object
    raw_barcode: object


def find_columns(headers: list[str], overrides: dict[str, str | None]) -> dict[str, int]:
    columns: dict[str, int] = {}
    for key, hints in COLUMN_HINTS.items():
        override = overrides.get(key)
        if override:
            wanted = normalise_header(override)
            if wanted not in headers:
                raise SystemExit(f'No column headed {override!r}. Headers: {headers}')
            columns[key] = headers.index(wanted)
            continue
        taken = set(columns.values())
        for hint in hints:
            # exact header first, then a header that contains the hint as a word
            matches = [i for i, h in enumerate(headers) if h == hint and i not in taken]
            matches = matches or [
                i for i, h in enumerate(headers)
                if i not in taken and h and re.search(rf'(?<![a-z0-9]){re.escape(hint)}(?![a-z0-9])', h)
            ]
            if matches:
                columns[key] = matches[0]
                break
    for key in COLUMN_HINTS.keys() - OPTIONAL_COLUMNS:
        if key not in columns:
            raise SystemExit(f'Could not find the {key} column. Headers: {headers}. Pass --{key}-col "<header>".')
    if 'offer' not in columns and 'discount' not in columns:
        raise SystemExit(f'Found neither an offer price nor a % off column. Headers: {headers}. Pass --offer-col or --discount-col.')
    if 'offer' in columns and not overrides.get('discount'):
        columns.pop('discount', None)  # an offer price is what the customer pays: it wins over a % column
    return columns


def read_sheet(path: str, sheet_name: str | None, overrides: dict[str, str | None]) -> tuple[list[SheetRow], dict[str, str]]:
    workbook = openpyxl.load_workbook(path, data_only=True, read_only=False)
    sheet = workbook[sheet_name] if sheet_name else workbook.worksheets[0]
    rows = list(sheet.iter_rows())

    header_index = None
    for i, row in enumerate(rows[:30]):
        headers = [normalise_header(c.value) for c in row]
        if any(re.search(r'\bpip', h) for h in headers):
            header_index = i
            break
    if header_index is None:
        raise SystemExit(f'No header row naming a PIP code column in the first 30 rows of {sheet.title!r}.')

    headers = [normalise_header(c.value) for c in rows[header_index]]
    columns = find_columns(headers, overrides)
    raw_headers = {key: str(rows[header_index][i].value) for key, i in columns.items()}

    result: list[SheetRow] = []
    for offset, row in enumerate(rows[header_index + 1:], start=header_index + 2):
        def cell(key):
            i = columns.get(key)
            return row[i] if i is not None and i < len(row) else None

        pip_cell, barcode_cell, rsp_cell, offer_cell, discount_cell, name_cell = (
            cell(k) for k in ('pip', 'barcode', 'rsp', 'offer', 'discount', 'name')
        )
        if all(c is None or c.value in (None, '') for c in (pip_cell, barcode_cell, rsp_cell)):
            continue  # blank or section-heading row
        name = str(name_cell.value).strip() if name_cell is not None and name_cell.value not in (None, '') else None
        rsp = clean_price(rsp_cell.value if rsp_cell else None)
        if 'offer' in columns:
            discount = offer_discount(rsp, offer_cell.value if offer_cell else None)
        else:
            discount = clean_discount(discount_cell) if discount_cell is not None else None
        result.append(SheetRow(
            row_number=offset,
            pipcode=clean_pipcode(pip_cell.value if pip_cell else None),
            barcodes=barcode_candidates(barcode_cell.value if barcode_cell else None),
            rsp=rsp,
            discount=discount,
            name=' '.join(name.split()) if name else None,
            raw_pip=pip_cell.value if pip_cell else None,
            raw_barcode=barcode_cell.value if barcode_cell else None,
        ))
    return result, raw_headers


# ---------------------------------------------------------------------------------------------
# Applying it
# ---------------------------------------------------------------------------------------------

@dataclass
class Report:
    columns: dict[str, str] = field(default_factory=dict)
    counts: Counter = field(default_factory=Counter)
    ended_sales: list[str] = field(default_factory=list)
    future_sales: list[str] = field(default_factory=list)
    new_sales: list[str] = field(default_factory=list)
    price_changes: list[str] = field(default_factory=list)
    created: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def run(path: str, commit: bool, months: int, sheet_name: str | None, overrides: dict[str, str | None]) -> Report:
    report = Report()
    sheet_rows, report.columns = read_sheet(path, sheet_name, overrides)
    report.counts['sheet rows'] = len(sheet_rows)
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    end = add_months(now, months)

    session = SessionLocal()
    try:
        # 1. End ongoing sales
        for sale in session.scalars(select(Sales).where(Sales.start_date <= now, Sales.end_date > now)):
            report.ended_sales.append(f'#{sale.id} {sale.name} ({format_pct(sale.discount)}%, was due to end {sale.end_date:%Y-%m-%d %H:%M})')
            sale.end_date = max(now, sale.start_date + timedelta(seconds=1))  # end_date must be after start_date
        for sale in session.scalars(select(Sales).where(Sales.start_date > now)):
            report.future_sales.append(f'#{sale.id} {sale.name} ({format_pct(sale.discount)}%, starts {sale.start_date:%Y-%m-%d %H:%M})')
        session.flush()

        # 2. Everything in stock goes out of stock
        result = session.execute(
            update(Products).where(Products.stock == StockStatus.IN_STOCK).values(stock=StockStatus.OUT_OF_STOCK)
        )
        report.counts['set out of stock'] = result.rowcount

        # 3. Match sheet rows to products
        products = session.scalars(select(Products)).all()
        by_pip: dict[str, list[Products]] = defaultdict(list)
        by_barcode: dict[str, Products] = {}
        for p in products:
            if p.pipcode:
                by_pip[p.pipcode].append(p)
            if p.barcode:
                by_barcode[p.barcode] = p
        slugs = {p.slug for p in products}

        discount_for: dict[int, Decimal | None] = {}   # product id -> discount from the first row that matched it
        matched: dict[int, Products] = {}
        new_products: list[tuple[Products, Decimal | None]] = []
        created_barcodes: set[str] = set()

        for row in sheet_rows:
            label = f'row {row.row_number} ({row.name or "no name"}, PIP {row.raw_pip}, EAN {row.raw_barcode})'
            if row.raw_pip not in (None, '') and row.pipcode is None:
                report.warnings.append(f'{label}: PIP code is not 6 or 7 digits, matched by barcode instead')

            hits = by_pip.get(row.pipcode, []) if row.pipcode else []
            how = 'pip'
            if not hits:
                how = 'barcode'
                hits = [by_barcode[c] for c in row.barcodes if c in by_barcode][:1]

            if not hits:
                if not row.name or row.rsp is None:
                    report.warnings.append(f'{label}: no product matches, and it has no {"name" if not row.name else "RSP"} to create one: skipped')
                    report.counts['skipped'] += 1
                    continue
                barcode = row.barcodes[-1] if row.barcodes else None  # the 13-digit form when padded
                if barcode and barcode in created_barcodes:
                    report.warnings.append(f'{label}: barcode {barcode} already created from an earlier row: skipped')
                    continue
                slug = slugify(row.name) or f'product-{barcode or row.pipcode}'
                if slug in slugs:
                    slug = f'{slug}-{barcode or row.pipcode or row.row_number}'
                slugs.add(slug)
                product = Products(
                    name=row.name[:255], slug=slug, sale_price=row.rsp, stock=StockStatus.IN_STOCK,
                    visible=False, barcode=barcode, pipcode=row.pipcode,
                )
                session.add(product)
                if barcode:
                    created_barcodes.add(barcode)
                new_products.append((product, row.discount))
                report.created.append(f'{row.name}  PIP {row.pipcode or "-"}  EAN {barcode or "-"}  £{row.rsp}')
                continue

            report.counts[f'rows matched by {how}'] += 1
            if row.rsp is None:
                report.warnings.append(f'{label}: no usable RSP, price left unchanged')
            for product in hits:
                if product.id in matched:
                    if discount_for[product.id] != row.discount:
                        report.warnings.append(
                            f'{label}: {product.name} is already on the sheet with '
                            f'{format_pct(discount_for[product.id]) if discount_for[product.id] else "no"}% off; kept that'
                        )
                    continue
                matched[product.id] = product
                discount_for[product.id] = row.discount
                # 4. Price
                if row.rsp is not None and product.sale_price != row.rsp:
                    report.price_changes.append(f'{product.name}: £{product.sale_price} -> £{row.rsp}')
                    product.sale_price = row.rsp
                # 7. Back in stock
                if product.stock == StockStatus.DISCONTINUED:
                    report.warnings.append(f'{product.name} was DISCONTINUED and is on the sheet: set IN_STOCK')
                product.stock = StockStatus.IN_STOCK

        session.flush()  # gives new products their ids
        for product, discount in new_products:
            matched[product.id] = product
            discount_for[product.id] = discount

        # 5 + 6. One sale per discount, with its products
        by_discount: dict[Decimal, list[int]] = defaultdict(list)
        for product_id, discount in discount_for.items():
            if discount is not None:
                by_discount[discount].append(product_id)
        for discount in sorted(by_discount):
            sale = Sales(
                name=f'{format_pct(discount)}% off'[:100],
                description=f'Promotion from {path.replace(chr(92), "/").rsplit("/", 1)[-1]}',
                discount=discount, start_date=now, end_date=end,
            )
            session.add(sale)
            session.flush()
            session.add_all(SaleItems(sale_id=sale.id, product_id=pid) for pid in by_discount[discount])
            report.new_sales.append(f'{format_pct(discount)}% off: {len(by_discount[discount])} products')

        session.flush()
        report.counts['products on the sheet (now IN_STOCK)'] = len(matched)
        report.counts['products with no discount (no sale)'] = sum(1 for d in discount_for.values() if d is None)
        report.counts['sales runs from (UTC)'] = f'{now:%Y-%m-%d %H:%M}'
        report.counts['sales runs to (UTC)'] = f'{end:%Y-%m-%d %H:%M}'
        if commit:
            session.commit()
        else:
            session.rollback()
    finally:
        session.close()
    return report


def print_report(report: Report, commit: bool) -> None:
    print('COMMITTED' if commit else 'DRY RUN (rolled back, nothing changed)')
    print('\nColumns used:')
    for key, header in report.columns.items():
        print(f'  {key}: {header!r}')
    print()
    for key, value in report.counts.items():
        print(f'  {key}: {value}')
    for title, lines in (
        ('Ongoing sales ended', report.ended_sales),
        ('Future sales left alone', report.future_sales),
        ('New sales', report.new_sales),
        ('Price changes', report.price_changes),
        ('New products created (hidden until published)', report.created),
        ('Warnings', report.warnings),
    ):
        print(f'\n{title}: {len(lines)}')
        for line in lines:
            print(f'  {line}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('xlsx_path')
    parser.add_argument('--commit', action='store_true', help='write to the database (default: dry run)')
    parser.add_argument('--months', type=int, default=1, help='how long the new sales run (default: 1 month)')
    parser.add_argument('--sheet', help='worksheet name (default: the first)')
    parser.add_argument('--env-file', help='file of db_*=... lines to load (variables already set win)')
    for key in COLUMN_HINTS:
        parser.add_argument(f'--{key}-col', help=f'exact header of the {key} column, if the guess is wrong')
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')  # the report prints £ signs; Windows consoles default to cp1252
    if args.env_file:
        load_env_file(args.env_file)
    overrides = {key: getattr(args, f'{key}_col') for key in COLUMN_HINTS}
    print_report(run(args.xlsx_path, args.commit, args.months, args.sheet, overrides), args.commit)
