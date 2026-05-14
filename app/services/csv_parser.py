"""Enterprise-grade CSV/XLSX ingestion with smart column mapping, financial fields,
date parsing, semantic normalization, and graceful edge-case handling.
"""

import csv
import io
import logging
import re
from datetime import datetime, timezone, timedelta
from difflib import SequenceMatcher

import openpyxl

from app.schemas.schemas import DataAvailability, ReviewInput

logger = logging.getLogger(__name__)

# ── Column alias registry ────────────────────────────────────────────────────

COLUMN_ALIASES: dict[str, list[str]] = {
    "product": [
        "product", "sku", "item", "product_name", "item_name",
        "product_title", "asin", "product_id", "prod_name", "prod",
        "sku_name", "sku_id", "item_title", "merchandise",
    ],
    "review": [
        "review", "comment", "feedback", "review_text", "review_body",
        "text", "body", "description", "customer_review", "review_txt",
        "customer_feedback", "buyer_review", "user_review", "opinion",
    ],
    "rating": [
        "rating", "stars", "score", "star_rating", "review_rating",
        "overall", "stars_given", "review_score", "star_score",
    ],
    "return_reason": [
        "return_reason", "refund_reason", "reason", "return_type",
        "refund_type", "issue", "return_cause",
    ],
    "refund_amount": [
        "refund_amount", "refund", "refund_value", "refund_total",
        "refunded_amount", "refund_amt", "amount_refunded",
    ],
    "order_value": [
        "order_value", "order_total", "total", "purchase_amount",
        "cart_value", "order_amount", "price", "unit_price", "sale_price",
        "purchase_price", "item_price", "order_price",
    ],
    "currency": [
        "currency", "currency_code", "curr", "money_currency",
    ],
    "review_date": [
        "date", "review_date", "order_date", "created_at", "timestamp",
        "purchase_date", "submitted_at", "created_date", "submission_date",
    ],
    "review_id": [
        "review_id", "id", "order_id", "transaction_id", "record_id",
    ],
    "supplier": [
        "supplier", "vendor", "seller", "manufacturer", "brand",
    ],
    "warehouse": [
        "warehouse", "fulfillment_center", "warehouse_id", "fc",
    ],
}

REQUIRED_COLUMNS = {"product", "review", "rating"}

# ── Semantic normalization seeds for return reasons ──────────────────────────

RETURN_REASON_GROUPS: dict[str, list[str]] = {
    "too small": ["too small", "runs small", "tight fit", "too tight", "small fit", "sizing small"],
    "too large": ["too large", "runs large", "too big", "loose fit", "oversized", "sizing large"],
    "wrong size": ["wrong size", "size mismatch", "incorrect size", "size issue"],
    "defective": ["defective", "broken", "doesn't work", "not working", "malfunction", "faulty"],
    "damaged": ["damaged", "arrived damaged", "broken on arrival", "cracked", "dented", "scratched"],
    "not as described": ["not as described", "misleading", "false advertising", "different from picture", "not as pictured"],
    "wrong color": ["wrong color", "color mismatch", "color different", "color off"],
    "poor quality": ["poor quality", "low quality", "cheap material", "thin material", "cheaply made", "flimsy"],
    "late delivery": ["late delivery", "delayed", "slow delivery", "never arrived", "took too long"],
    "wrong item": ["wrong item", "wrong product", "incorrect item"],
    "changed mind": ["changed mind", "no longer needed", "don't want", "impulse buy"],
}

# ── Date formats to try ──────────────────────────────────────────────────────

DATE_FORMATS = [
    "%Y-%m-%d",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%SZ",
    "%Y-%m-%dT%H:%M:%S%z",
    "%m/%d/%Y",
    "%d/%m/%Y",
    "%m-%d-%Y",
    "%d-%m-%Y",
    "%Y/%m/%d",
    "%b %d, %Y",
    "%B %d, %Y",
    "%d %b %Y",
    "%d %B %Y",
    "%m/%d/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
]

VALID_CURRENCIES = {
    "USD", "EUR", "GBP", "CAD", "AUD", "JPY", "CNY", "INR", "BRL",
    "MXN", "KRW", "CHF", "SEK", "NOK", "DKK", "NZD", "SGD", "HKD",
    "TWD", "ZAR", "AED", "SAR", "TRY", "PLN", "THB", "MYR", "PHP",
    "IDR", "VND", "CZK", "ILS", "CLP", "ARS", "COP", "PEN", "EGP",
    "NGN", "KES", "PKR", "BDT", "LKR",
}

# Excel epoch (1899-12-30) for serial date conversion
EXCEL_EPOCH = datetime(1899, 12, 30, tzinfo=timezone.utc)


# ── Encoding / delimiter detection ───────────────────────────────────────────

def _detect_encoding(raw_bytes: bytes) -> str:
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if raw_bytes.startswith(b"\xff\xfe"):
        return "utf-16-le"
    if raw_bytes.startswith(b"\xfe\xff"):
        return "utf-16-be"
    for enc in ["utf-8", "latin-1", "cp1252", "iso-8859-1"]:
        try:
            raw_bytes.decode(enc)
            return enc
        except (UnicodeDecodeError, LookupError):
            continue
    return "utf-8"


def _detect_delimiter(content: str) -> str:
    first_lines = content.split("\n", 5)[:5]
    sample = "\n".join(first_lines)
    delimiters = [",", ";", "\t", "|"]
    counts = {d: sample.count(d) for d in delimiters}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ","


# ── Smart column mapping with fuzzy matching ─────────────────────────────────

def _normalize_header(name: str) -> str:
    """Normalize a header for comparison: lowercase, strip, underscores."""
    return name.strip().lower().replace(" ", "_").replace("-", "_")


def _fuzzy_score(a: str, b: str) -> float:
    """Compute similarity between two column names."""
    return SequenceMatcher(None, a, b).ratio()


def _map_columns(fieldnames: list[str]) -> tuple[dict[str, str], list[str]]:
    """Map actual CSV column names to expected field names using aliases + fuzzy matching.

    Returns (mapping, warnings) where mapping is {target: actual_column_name}.
    """
    mapping: dict[str, str] = {}
    warnings: list[str] = []
    normalized_fields = {_normalize_header(f): f for f in fieldnames}

    # Track which actual columns have been claimed
    claimed: set[str] = set()

    # Pass 1: exact alias match
    for target, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in normalized_fields and normalized_fields[alias] not in claimed:
                mapping[target] = normalized_fields[alias]
                claimed.add(normalized_fields[alias])
                break

    # Pass 2: fuzzy match for unmapped targets
    FUZZY_THRESHOLD = 0.75
    for target, aliases in COLUMN_ALIASES.items():
        if target in mapping:
            continue
        best_score = 0.0
        best_field = None
        best_alias = None
        for norm_name, actual_name in normalized_fields.items():
            if actual_name in claimed:
                continue
            for alias in aliases:
                score = _fuzzy_score(norm_name, alias)
                if score > best_score:
                    best_score = score
                    best_field = actual_name
                    best_alias = alias
        if best_score >= FUZZY_THRESHOLD and best_field:
            mapping[target] = best_field
            claimed.add(best_field)
            warnings.append(
                f"Column '{best_field}' fuzzy-matched to '{target}' "
                f"(similarity: {best_score:.0%} with alias '{best_alias}')"
            )

    # Detect duplicate headers
    seen_headers: dict[str, int] = {}
    for f in fieldnames:
        norm = _normalize_header(f)
        seen_headers[norm] = seen_headers.get(norm, 0) + 1
    for header, count in seen_headers.items():
        if count > 1:
            warnings.append(
                f"Duplicate column detected: '{header}' appears {count} times — using first occurrence."
            )

    return mapping, warnings


# ── Value parsers ─────────────────────────────────────────────────────────────

def _parse_float(raw: str) -> float | None:
    """Parse a numeric string, stripping currency symbols and commas."""
    if not raw:
        return None
    cleaned = re.sub(r"[^\d.\-]", "", raw.replace(",", ""))
    try:
        val = float(cleaned)
        return val if val >= 0 else None  # reject negative refunds/values
    except (ValueError, TypeError):
        return None


def _parse_date(raw) -> datetime | None:
    """Parse a date from string or Excel serial number."""
    if raw is None:
        return None

    # Excel serial date number
    if isinstance(raw, (int, float)):
        try:
            if 1 < raw < 200000:  # reasonable Excel serial range
                return EXCEL_EPOCH + timedelta(days=raw)
        except (ValueError, OverflowError):
            return None

    # Already a datetime
    if isinstance(raw, datetime):
        if raw.tzinfo is None:
            return raw.replace(tzinfo=timezone.utc)
        return raw

    raw_str = str(raw).strip()
    if not raw_str:
        return None

    for fmt in DATE_FORMATS:
        try:
            dt = datetime.strptime(raw_str, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue

    return None


def _normalize_currency(raw: str) -> str | None:
    """Normalize and validate a currency code."""
    if not raw:
        return None
    code = raw.strip().upper()[:3]
    return code if code in VALID_CURRENCIES else None


def _normalize_product(name: str) -> str:
    """Normalize a product name for consistent grouping."""
    return re.sub(r"\s+", " ", name.strip()).title()


def _normalize_return_reason(reason: str) -> str:
    """Normalize a return reason — casing cleanup + semantic grouping."""
    cleaned = reason.strip().lower()
    if not cleaned:
        return ""
    # Try semantic grouping
    for canonical, variants in RETURN_REASON_GROUPS.items():
        for variant in variants:
            if variant in cleaned or cleaned in variant:
                return canonical.title()
    # No semantic match — just title-case the original
    return reason.strip().title()


# ── Sheet validation for Excel ────────────────────────────────────────────────

def _find_best_sheet(wb: openpyxl.Workbook) -> tuple[str, list[str]]:
    """Find the best sheet to parse from a multi-sheet workbook.

    Returns (selected_sheet_title, all_sheet_names).
    Strategy: pick the first sheet whose header row contains at least 2 of
    the 3 required columns (product, review, rating).
    """
    sheet_names = wb.sheetnames

    for sheet_name in sheet_names:
        ws = wb[sheet_name]
        first_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
        if not first_row:
            continue
        headers = [str(c).strip().lower().replace(" ", "_") if c else "" for c in first_row]
        matches = 0
        for target in REQUIRED_COLUMNS:
            for alias in COLUMN_ALIASES[target]:
                if alias in headers:
                    matches += 1
                    break
        if matches >= 2:
            return sheet_name, sheet_names

    # Fallback to active sheet
    active = wb.active
    return (active.title if active else sheet_names[0]), sheet_names


# ── Core parsers ──────────────────────────────────────────────────────────────

def parse_csv_bytes(raw_bytes: bytes) -> tuple[list[ReviewInput], dict, DataAvailability]:
    """Parse CSV from raw bytes. Returns (reviews, ingestion_stats, data_availability)."""
    encoding = _detect_encoding(raw_bytes)
    content = raw_bytes.decode(encoding)
    return parse_csv(content)


def parse_csv(content: str) -> tuple[list[ReviewInput], dict, DataAvailability]:
    """Parse CSV content into ReviewInput list with full enterprise handling."""
    content = content.lstrip("\ufeff")
    delimiter = _detect_delimiter(content)
    reader = csv.DictReader(io.StringIO(content), delimiter=delimiter)

    fieldnames = list(reader.fieldnames or [])
    if not fieldnames:
        raise ValueError(
            "No valid review rows detected. The file appears to be empty or has no header row. "
            "Please upload a CSV with columns: product, review, rating."
        )

    total_raw_rows = sum(1 for _ in csv.reader(io.StringIO(content), delimiter=delimiter)) - 1
    reader = csv.DictReader(io.StringIO(content), delimiter=delimiter)

    mapping, map_warnings = _map_columns(fieldnames)

    # Check required columns
    missing = REQUIRED_COLUMNS - set(mapping.keys())
    if missing:
        alias_hints = []
        for t in sorted(missing):
            aliases = ", ".join(COLUMN_ALIASES[t][:5])
            alias_hints.append(f"{t} (accepted: {aliases})")
        raise ValueError(
            f"Missing required column{'s' if len(missing) > 1 else ''}: "
            # f"{", ".join(sorted(missing))}. "
            f'{", ".join(sorted(missing))}. '
            f"Your file has columns: {', '.join(fieldnames)}. "
            f"Accepted aliases: {'; '.join(alias_hints)}. "
            f"Download the sample template for the correct format."
        )

    # Track data availability
    avail = DataAvailability(
        has_refund_amount="refund_amount" in mapping,
        has_order_value="order_value" in mapping,
        has_currency="currency" in mapping,
        has_date="review_date" in mapping,
        has_return_reason="return_reason" in mapping,
        warnings=map_warnings,
    )

    # Identify unmapped columns
    mapped_actuals = set(mapping.values())
    unmapped = [f for f in fieldnames if f not in mapped_actuals]
    if unmapped:
        avail.warnings.append(
            f"{len(unmapped)} additional column{'s' if len(unmapped) != 1 else ''} detected and safely ignored: {', '.join(unmapped)}"
        )

    reviews: list[ReviewInput] = []
    skipped = 0
    skip_reasons: list[str] = []
    currencies_seen: set[str] = set()

    for i, row in enumerate(reader):
        try:
            product_val = row.get(mapping["product"], "").strip()
            review_val = row.get(mapping["review"], "").strip()
            rating_raw = row.get(mapping["rating"], "").strip()

            if not product_val or not review_val or not rating_raw:
                skipped += 1
                skip_reasons.append(f"Row {i + 2}: empty required field")
                continue

            try:
                rating = int(float(rating_raw))
            except (ValueError, TypeError):
                skipped += 1
                skip_reasons.append(f"Row {i + 2}: invalid rating '{rating_raw}'")
                continue
            rating = max(1, min(5, rating))

            product_val = _normalize_product(product_val)

            return_reason = None
            if "return_reason" in mapping:
                rr = row.get(mapping["return_reason"], "").strip()
                return_reason = _normalize_return_reason(rr) if rr else None

            refund_amount = None
            if "refund_amount" in mapping:
                refund_amount = _parse_float(row.get(mapping["refund_amount"], ""))

            order_value = None
            if "order_value" in mapping:
                order_value = _parse_float(row.get(mapping["order_value"], ""))

            currency = None
            if "currency" in mapping:
                currency = _normalize_currency(row.get(mapping["currency"], ""))
                if currency:
                    currencies_seen.add(currency)

            review_date = None
            if "review_date" in mapping:
                review_date = _parse_date(row.get(mapping["review_date"], ""))

            reviews.append(ReviewInput(
                product=product_val,
                review=review_val,
                rating=rating,
                return_reason=return_reason,
                refund_amount=refund_amount,
                order_value=order_value,
                currency=currency,
                review_date=review_date,
            ))
        except (ValueError, KeyError) as e:
            logger.warning(f"Row {i + 2}: Skipping invalid row - {e}")
            skipped += 1
            skip_reasons.append(f"Row {i + 2}: {e}")
            continue

    if not reviews:
        raise ValueError(
            "No valid review rows detected. All rows were skipped due to missing or invalid data. "
            "Required columns: product, review, rating. Please check your data format."
        )

    if currencies_seen:
        avail.detected_currency = next(iter(currencies_seen)) if len(currencies_seen) == 1 else "MIXED"

    # Count unmapped (extra) columns
    extra_columns_count = len(unmapped) if unmapped else 0

    ingestion_stats = {
        "rows_uploaded": total_raw_rows,
        "rows_valid": len(reviews),
        "rows_skipped": skipped,
        "rows_analyzed": len(reviews),
        "extra_columns_count": extra_columns_count,
        "extra_columns": unmapped if unmapped else [],
        "skip_reasons": skip_reasons[:20],
        "column_mapping": {k: v for k, v in mapping.items()},
    }

    logger.info(
        f"INGESTION REPORT — CSV: "
        f"uploaded={total_raw_rows}, valid={len(reviews)}, "
        f"skipped={skipped}, "
        f"financial={avail.has_refund_amount}, dates={avail.has_date}"
    )

    return reviews, ingestion_stats, avail


def parse_excel_bytes(raw_bytes: bytes, filename: str) -> tuple[list[ReviewInput], dict, DataAvailability]:
    """Parse Excel file into ReviewInput list with multi-sheet detection."""
    wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)

    sheet_names = wb.sheetnames
    logger.info(f"Excel sheets found: {sheet_names}")

    selected_sheet, all_sheets = _find_best_sheet(wb)
    ws = wb[selected_sheet]
    logger.info(f"Using sheet: '{selected_sheet}' (of {len(all_sheets)}: {all_sheets})")

    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    total_raw_rows = len(rows) - 1 if len(rows) > 1 else 0

    if len(rows) < 2:
        raise ValueError(
            "No valid review rows detected. The Excel file appears to be empty. "
            "Please upload a file with columns: product, review, rating."
        )

    header = [str(cell).strip() if cell is not None else "" for cell in rows[0]]
    mapping, map_warnings = _map_columns(header)

    missing = REQUIRED_COLUMNS - set(mapping.keys())
    if missing:
        alias_hints = []
        for t in sorted(missing):
            aliases = ", ".join(COLUMN_ALIASES[t][:5])
            alias_hints.append(f"{t} (accepted: {aliases})")
        raise ValueError(
            f"Missing required column{'s' if len(missing) > 1 else ''}: "
            # f"{", ".join(sorted(missing))}. "
            f'{", ".join(sorted(missing))}. '
            f"Your file has columns: {', '.join(header)}. "
            f"Accepted aliases: {'; '.join(alias_hints)}. "
            f"Download the sample template for the correct format."
        )

    avail = DataAvailability(
        has_refund_amount="refund_amount" in mapping,
        has_order_value="order_value" in mapping,
        has_currency="currency" in mapping,
        has_date="review_date" in mapping,
        has_return_reason="return_reason" in mapping,
        warnings=map_warnings,
    )

    if len(all_sheets) > 1:
        avail.warnings.append(
            f"Detected {len(all_sheets)} sheets ({', '.join(all_sheets)}) — using '{selected_sheet}'"
        )

    mapped_actuals = set(mapping.values())
    unmapped = [h for h in header if h and h not in mapped_actuals]
    if unmapped:
        avail.warnings.append(
            f"{len(unmapped)} additional column{'s' if len(unmapped) != 1 else ''} detected and safely ignored: {', '.join(unmapped)}"
        )

    reviews: list[ReviewInput] = []
    skipped = 0
    skip_reasons: list[str] = []
    header_index = {name: i for i, name in enumerate(header)}
    currencies_seen: set[str] = set()

    for row_num, row in enumerate(rows[1:], start=2):
        try:
            product_col = mapping["product"]
            review_col = mapping["review"]
            rating_col = mapping["rating"]

            product_val = str(row[header_index[product_col]] or "").strip()
            review_val = str(row[header_index[review_col]] or "").strip()
            rating_raw = str(row[header_index[rating_col]] or "").strip()

            if not product_val or not review_val or not rating_raw:
                skipped += 1
                skip_reasons.append(f"Row {row_num}: empty required field")
                continue

            try:
                rating = int(float(rating_raw))
            except (ValueError, TypeError):
                skipped += 1
                skip_reasons.append(f"Row {row_num}: invalid rating '{rating_raw}'")
                continue
            rating = max(1, min(5, rating))

            product_val = _normalize_product(product_val)

            return_reason = None
            if "return_reason" in mapping and mapping["return_reason"] in header_index:
                rr = str(row[header_index[mapping["return_reason"]]] or "").strip()
                return_reason = _normalize_return_reason(rr) if rr else None

            refund_amount = None
            if "refund_amount" in mapping and mapping["refund_amount"] in header_index:
                raw_val = str(row[header_index[mapping["refund_amount"]]] or "").strip()
                refund_amount = _parse_float(raw_val)

            order_value = None
            if "order_value" in mapping and mapping["order_value"] in header_index:
                raw_val = str(row[header_index[mapping["order_value"]]] or "").strip()
                order_value = _parse_float(raw_val)

            currency = None
            if "currency" in mapping and mapping["currency"] in header_index:
                raw_val = str(row[header_index[mapping["currency"]]] or "").strip()
                currency = _normalize_currency(raw_val)
                if currency:
                    currencies_seen.add(currency)

            review_date = None
            if "review_date" in mapping and mapping["review_date"] in header_index:
                raw_val = row[header_index[mapping["review_date"]]]
                review_date = _parse_date(raw_val)

            reviews.append(ReviewInput(
                product=product_val,
                review=review_val,
                rating=rating,
                return_reason=return_reason,
                refund_amount=refund_amount,
                order_value=order_value,
                currency=currency,
                review_date=review_date,
            ))
        except (ValueError, IndexError, TypeError) as e:
            logger.warning(f"Excel row {row_num}: Skipping invalid row - {e}")
            skipped += 1
            skip_reasons.append(f"Row {row_num}: {e}")
            continue

    if not reviews:
        raise ValueError(
            "No valid review rows detected in the Excel file. All rows were skipped due to "
            "missing or invalid data. Required columns: product, review, rating."
        )

    if currencies_seen:
        avail.detected_currency = next(iter(currencies_seen)) if len(currencies_seen) == 1 else "MIXED"

    extra_columns_count = len(unmapped) if unmapped else 0

    ingestion_stats = {
        "rows_uploaded": total_raw_rows,
        "rows_valid": len(reviews),
        "rows_skipped": skipped,
        "rows_analyzed": len(reviews),
        "extra_columns_count": extra_columns_count,
        "extra_columns": unmapped if unmapped else [],
        "skip_reasons": skip_reasons[:20],
        "column_mapping": {k: v for k, v in mapping.items()},
        "selected_sheet": selected_sheet,
        "all_sheets": all_sheets,
    }

    logger.info(
        f"INGESTION REPORT — Excel '{filename}': "
        f"uploaded={total_raw_rows}, valid={len(reviews)}, "
        f"skipped={skipped}, "
        f"sheet='{selected_sheet}', financial={avail.has_refund_amount}, dates={avail.has_date}"
    )

    return reviews, ingestion_stats, avail
