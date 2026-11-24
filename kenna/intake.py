"""Convert research spreadsheets to canonical CSV without modifying the original."""

from __future__ import annotations

import csv
import io
import posixpath
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from .plan import COLUMNS, _headers


MAX_INPUT = 10 * 1024 * 1024
MAX_ARCHIVE = 32 * 1024 * 1024
MAX_XML = 10 * 1024 * 1024
MAX_ROWS = 20_000
MAX_COLS = 1024
TEXT_IDS = {"account_id", "page_id", "image_hash", "start_time", "end_time"}


def _config(mapping: dict | None) -> tuple[dict[str, str], dict[str, str]]:
    if mapping is None:
        return {}, {}
    if not isinstance(mapping, dict) or set(mapping).difference(("columns", "defaults")):
        raise ValueError("Field map must be an object with optional columns and defaults objects")
    columns = mapping.get("columns", {})
    defaults = mapping.get("defaults", {})
    for name, entries in [("columns", columns), ("defaults", defaults)]:
        if not isinstance(entries, dict):
            raise ValueError(f"Field map {name} must be an object")
        for key, value in entries.items():
            if key not in COLUMNS or not isinstance(value, str) or not value.strip():
                raise ValueError(f"Invalid field map {name} entry for {key!r}; use canonical keys and nonempty text values")
    return ({key: value.strip() for key, value in columns.items()}, defaults)


def _canonical_csv(records, mapping: dict | None) -> str:
    columns, defaults = _config(mapping)
    header = next(records, [])
    if not header or len(header) > MAX_COLS:
        raise ValueError(f"Row 1 must contain a header of 1 to {MAX_COLS} columns")
    names = [value.strip() for kind, value in header]
    if any(kind != "text" for kind, _ in header):
        raise ValueError("Row 1 headers must be text")
    if len(names) != len(set(names)) or "" in names:
        raise ValueError("Row 1 contains duplicate or blank column names")
    if mapping is None:
        _headers(names)
    by_name = {name: index for index, name in enumerate(names)}
    sources = {}
    for key in COLUMNS:
        heading = columns.get(key, key)
        if heading in by_name:
            sources[key] = by_name[heading]
        elif key in columns or key not in defaults:
            raise ValueError(f"Row 1: missing source column {heading!r} for {key}")
    if not sources:
        raise ValueError("The field map must use at least one source column")
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    blank_count = 0
    expanded_bytes = 0
    for row_no, record in enumerate(records, 2):
        if row_no > MAX_ROWS:
            raise ValueError(f"Spreadsheet exceeds {MAX_ROWS} rows")
        if not any(kind == "formula" or value.strip() for kind, value in record):
            blank_count += 1
            continue
        if len(record) != len(header):
            raise ValueError(f"Row {row_no}: expected {len(header)} fields, found {len(record)}")
        for _ in range(blank_count):
            writer.writerow([])
        blank_count = 0
        result = []
        for key in COLUMNS:
            kind, value = record[sources[key]] if key in sources else ("text", "")
            if kind == "formula":
                raise ValueError(f"Row {row_no}, {key}: export the formula result as a fixed value")
            if kind == "other":
                raise ValueError(f"Row {row_no}, {key}: expected text or a decimal amount")
            if key in TEXT_IDS and kind == "number":
                raise ValueError(f"Row {row_no}, {key}: store IDs and ISO timestamps as text to preserve them exactly")
            value = value if value.strip() else defaults.get(key, "")
            # Shared strings can repeat a large value many thousands of times.
            expanded_bytes += len(value.encode("utf-8")) + 1
            if expanded_bytes > MAX_INPUT:
                raise ValueError("Expanded worksheet values exceed 10 MiB")
            result.append(value)
        writer.writerow(result)
    return out.getvalue()


def map_csv(csv_text: str, mapping: dict | None = None) -> str:
    """Use an explicit map to select source headings and fill missing values."""
    if not isinstance(csv_text, str) or len(csv_text.encode("utf-8")) > MAX_INPUT or "\0" in csv_text:
        raise ValueError("Expected UTF-8 CSV text under 10 MiB, without NUL characters")
    reader = csv.reader(io.StringIO(csv_text.removeprefix("\ufeff"), newline=""), strict=True)
    records = ([("text", value) for value in row] for row in reader)
    try:
        return _canonical_csv(records, mapping)
    except csv.Error as exc:
        raise ValueError(f"CSV at line {reader.line_num}: {exc}") from exc


def _xml(archive: zipfile.ZipFile, path: str):
    try:
        info = archive.getinfo(path)
    except KeyError as exc:
        raise ValueError(f"XLSX is missing {path}") from exc
    if info.file_size > MAX_XML:
        raise ValueError(f"XLSX part exceeds the 10 MiB limit: {path}")
    with archive.open(info) as part:
        content = part.read(MAX_XML + 1)
    if len(content) > MAX_XML:
        raise ValueError("XLSX XML exceeds the size limit")
    xml = content.decode("utf-8-sig")
    if "\0" in xml or re.search(r"<!\s*(DOCTYPE|ENTITY)\b", xml, re.I):
        raise ValueError("XLSX XML contains an unsupported declaration or encoding")
    return ET.fromstring(xml)


def _worksheet_path(archive: zipfile.ZipFile, selected: str | None) -> str:
    workbook = _xml(archive, "xl/workbook.xml")
    sheets = workbook.findall("{*}sheets/{*}sheet")
    names = [sheet.get("name") for sheet in sheets]
    if not names or None in names or len(set(names)) != len(names):
        raise ValueError("XLSX has no valid uniquely named sheets")
    if selected is None and len(names) > 1:
        raise ValueError("Select one sheet with --sheet; available: " + ", ".join(names))
    name = names[0] if selected is None else selected
    if name not in names:
        raise ValueError(f"Unknown worksheet {name!r}; available: {', '.join(names)}")
    matching_sheet = sheets[names.index(name)]
    rid = next((v for k, v in matching_sheet.attrib.items() if k.endswith("}id")), None)
    relationships = _xml(archive, "xl/_rels/workbook.xml.rels")
    for rel in relationships:
        if (rid and rel.get("Id") == rid and rel.get("Type", "").endswith("/worksheet")
                and rel.get("TargetMode", "Internal") == "Internal"):
            target = rel.get("Target", "")
            path = posixpath.normpath(posixpath.join("xl", target)).lstrip("/")
            if path.startswith("xl/") and "\\" not in path:
                return path
    raise ValueError(f"Missing internal worksheet relationship for {name!r}")


def _excel_string(element) -> str:
    if element is None:
        return ""
    return "".join(t.text or "" for t in [*element.findall("{*}t"), *element.findall("{*}r/{*}t")])


def _cell(cell, shared: list[str]):
    if cell.find("{*}f") is not None:
        return "formula", ""
    kind = cell.get("t", "n")
    if kind == "inlineStr":
        return "text", _excel_string(cell.find("{*}is"))
    raw = cell.findtext("{*}v", "")
    if not raw:
        return "text", ""
    if kind == "s":
        if not re.fullmatch(r"[0-9]{1,8}", raw) or int(raw) >= len(shared):
            raise ValueError("Invalid XLSX shared string index")
        return "text", shared[int(raw)]
    if kind in ("str", "d"):
        return "text", raw
    return ("number" if kind == "n" else "other"), raw


def _records(worksheet, shared):
    expected_row = 1
    width = 0
    for row in worksheet.iterfind("{*}sheetData/{*}row"):
        row_no = int(row.get("r", expected_row))
        if not expected_row <= row_no <= MAX_ROWS:
            raise ValueError("Worksheet rows must be ordered and within the 20,000-row limit")
        while expected_row < row_no:
            yield []
            expected_row += 1
        values = {}
        col = 0
        for cell in row.findall("{*}c"):
            ref = cell.get("r")
            if ref:
                match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", ref)
                if not match or int(match.group(2)) != row_no:
                    raise ValueError(f"Invalid XLSX cell reference {ref!r} at row {row_no}")
                index = 0
                for ch in match.group(1):
                    index = index * 26 + ord(ch) - ord("A") + 1
                if index <= col:
                    raise ValueError(f"Unordered or duplicate XLSX cell {ref}")
                col = index
            else:
                col += 1
            kind, value = _cell(cell, shared)
            if kind == "formula" or value:
                if col > MAX_COLS or (row_no > 1 and col > width):
                    raise ValueError(f"Row {row_no}, column {col}: value outside the header columns")
                values[col] = kind, value
        if row_no == 1:
            width = max(values, default=0)
        yield [values.get(i, ("text", "")) for i in range(1, width + 1)] if values else []
        expected_row = row_no + 1


def to_csv(path: Path, sheet: str | None = None, mapping: dict | None = None) -> str:
    """Read UTF-8 CSV or an XLSX worksheet with a header at row 1."""
    path = Path(path)
    if path.stat().st_size > MAX_INPUT:
        raise ValueError("Input file exceeds 10 MiB")
    suffix = path.suffix.lower()
    if suffix == ".csv":
        if sheet is not None:
            raise ValueError("--sheet applies only to XLSX files")
        return map_csv(path.read_bytes().decode("utf-8-sig"), mapping)
    if suffix != ".xlsx":
        raise ValueError("Supported input file types are .csv and .xlsx")
    try:
        with zipfile.ZipFile(path) as archive:
            parts = archive.infolist()
            if (len(parts) > 2048 or len(set(archive.namelist())) != len(parts)
                    or sum(part.file_size for part in parts) > MAX_ARCHIVE
                    or any(part.file_size > 1024 * max(1, part.compress_size) or part.flag_bits & 1
                           for part in parts)):
                raise ValueError("XLSX archive exceeds limits or has encrypted/duplicate entries")
            selected = _worksheet_path(archive, sheet)
            shared = []
            if "xl/sharedStrings.xml" in archive.namelist():
                table = _xml(archive, "xl/sharedStrings.xml")
                shared = [_excel_string(item) for item in table.findall("{*}si")]
            return _canonical_csv(_records(_xml(archive, selected), shared), mapping)
    except (zipfile.BadZipFile, ET.ParseError, UnicodeError, NotImplementedError) as exc:
        raise ValueError("Invalid or unsupported XLSX archive or UTF-8 XML") from exc
