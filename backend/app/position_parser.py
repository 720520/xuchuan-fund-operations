"""Investor holding statements, including Shenwan's holder workbook."""
import io
import re
import warnings
from datetime import date, datetime
from decimal import Decimal

from openpyxl import load_workbook


POSITION_STATEMENT_TERMS = ("投资人份额", "投资者份额", "持仓份额表", "持有人份额表")
INVESTOR_POSITION_HEADERS = {"产品代码", "产品名称", "投资者名称", "份额日期", "持有份额"}


def _clean_cell(value):
    return re.sub(r"\s+", "", str(value or "").strip())


def _position_date(value):
    if isinstance(value, (date, datetime)):
        return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
    text = str(value or "").strip()
    match = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})", text)
    if not match:
        match = re.fullmatch(r"(20\d{2})(\d{2})(\d{2})", text)
    if not match:
        raise ValueError("份额日期格式无法识别")
    return date(*(int(part) for part in match.groups())).isoformat()


def _position_units(value):
    text = str(value if value is not None else "").replace(",", "").strip()
    amount = Decimal(text)
    if not amount.is_finite() or amount < 0:
        raise ValueError("持有份额必须是非负数字")
    return amount


def _explicit_share_class(value):
    text = _clean_cell(value)
    if not text:
        return None
    if text in {"总", "总份额"}:
        return "总"
    match = re.fullmatch(r"([A-Za-zＡ-Ｚａ-ｚ])(?:类(?:份额)?)?", text)
    if not match:
        raise ValueError("份额类别无法识别")
    letter = match.group(1)
    if "Ａ" <= letter <= "Ｚ" or "ａ" <= letter <= "ｚ":
        letter = chr(ord(letter) - 65248)
    return f"{letter.upper()}类"


def _position_rows(content):
    """Read actual cells; retain malformed business rows for operator review."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    try:
        for sheet in workbook.worksheets:
            # Shenwan reports A1:S10 while product names are in T and the footer
            # extends to row 13. Trust the cells, not the cached dimension.
            sheet.reset_dimensions()
            preview = sheet.iter_rows(min_row=1, max_row=10, values_only=True)
            for offset, values in enumerate(preview, 1):
                headers = [_clean_cell(value) for value in values]
                if not INVESTOR_POSITION_HEADERS.issubset(set(headers)):
                    continue
                indexes = {header: headers.index(header) for header in INVESTOR_POSITION_HEADERS}
                class_index = headers.index("份额类别") if "份额类别" in headers else None
                rows = []
                for row_number, row in enumerate(sheet.iter_rows(min_row=offset + 1, values_only=True), offset + 1):
                    def cell(header):
                        index = indexes[header]
                        return row[index] if index < len(row) else None

                    # Ignore blank rows and the issuer/date footer outside the
                    # business columns; a partially filled investor row is an error.
                    if not any(cell(header) is not None and str(cell(header)).strip()
                               for header in INVESTOR_POSITION_HEADERS):
                        continue
                    record = {
                        "row_number": row_number,
                        "product_code": _clean_cell(cell("产品代码")),
                        "product_name": str(cell("产品名称") or "").strip(),
                        "investor_name": str(cell("投资者名称") or "").strip(),
                    }
                    try:
                        if not record["investor_name"]:
                            raise ValueError("投资者名称缺失")
                        if class_index is not None:
                            record["share_class"] = _explicit_share_class(
                                row[class_index] if class_index < len(row) else None)
                            suffix = re.search(r"([A-Za-zＡ-Ｚａ-ｚ]类)(?:份额)?$", _clean_cell(record["product_name"]))
                            if (suffix and record["share_class"]
                                    and _explicit_share_class(suffix.group(1)) != record["share_class"]):
                                raise ValueError("份额类别与产品名称不一致")
                        record["as_of_date"] = _position_date(cell("份额日期"))
                        record["units"] = _position_units(cell("持有份额"))
                        if record["units"] >= Decimal("1e18") or record["units"] != record["units"].quantize(Decimal("0.000001")):
                            raise ValueError("份额精度或范围超限")
                    except (ValueError, ArithmeticError):
                        record["error_code"] = "invalid_row"
                    rows.append(record)
                return rows
        return None
    finally:
        workbook.close()
