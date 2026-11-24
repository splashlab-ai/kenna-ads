import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from xml.etree import ElementTree as ET

from kenna.intake import map_csv, to_csv
from functools import partial
from kenna.plan import COLUMNS, prepare as prepare_selected

# These fixtures represent explicitly selected creatives, not a user input file workflow.
prepare = partial(prepare_selected, materials_confirmed=True)


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = (ROOT / "examples" / "research.csv").read_text()
DEMO_MAP = json.loads((ROOT / "examples" / "field-map.json").read_text())
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def csv_text(rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerows(rows)
    return output.getvalue()


def example_rows():
    return list(csv.reader(io.StringIO(EXAMPLE)))


def workbook(path, rows, *, sheet_count=1, numeric=None, formula=None, shared=False, dangerous=False):
    numeric = numeric or set()
    formula = formula or set()
    wb = ET.Element("workbook", xmlns=NS)
    sheets = ET.SubElement(wb, "sheets")
    relationships = ET.Element("Relationships", xmlns="http://schemas.openxmlformats.org/package/2006/relationships")
    strings = ET.Element("sst", xmlns=NS)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for i in range(1, sheet_count + 1):
            ET.SubElement(sheets, "sheet", {"name": f"Research {i}", f"{{{RELS}}}id": f"rId{i}"})
            ET.SubElement(relationships, "Relationship", Id=f"rId{i}", Type=RELS+"/worksheet",
                          Target=f"/xl/worksheets/sheet{i}.xml")
            worksheet = ET.Element("worksheet", xmlns=NS)
            grid = ET.SubElement(worksheet, "sheetData")
            for row_no, values in enumerate(rows, 1):
                if not values:
                    continue
                row = ET.SubElement(grid, "row", r=str(row_no))
                for column, value in enumerate(values):
                    if value == "":
                        continue
                    ref = chr(ord("A") + column) + str(row_no)
                    if ref in formula:
                        cell = ET.SubElement(row, "c", r=ref)
                        ET.SubElement(cell, "f").text = 'SUM(1,1)'
                        ET.SubElement(cell, "v").text = value
                    elif ref in numeric:
                        cell = ET.SubElement(row, "c", r=ref, t="n")
                        ET.SubElement(cell, "v").text = value
                    elif shared:
                        cell = ET.SubElement(row, "c", r=ref, t="s")
                        ET.SubElement(cell, "v").text = str(len(strings))
                        item = ET.SubElement(strings, "si")
                        ET.SubElement(ET.SubElement(item, "r"), "t").text = value
                    else:
                        cell = ET.SubElement(row, "c", r=ref, t="inlineStr")
                        ET.SubElement(ET.SubElement(cell, "is"), "t").text = value
            xml = ET.tostring(worksheet, encoding="utf-8")
            if dangerous:
                xml = b'<!DOCTYPE worksheet [<!ENTITY boom "abc">]>\n' + xml
            archive.writestr(f"xl/worksheets/sheet{i}.xml", xml)
        archive.writestr("xl/workbook.xml", ET.tostring(wb, encoding="utf-8"))
        archive.writestr("xl/_rels/workbook.xml.rels", ET.tostring(relationships, encoding="utf-8"))
        if shared:
            archive.writestr("xl/sharedStrings.xml", ET.tostring(strings, encoding="utf-8"))


class IntakeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_csv_mapping_identity_explicit_defaults_and_unrelated_fields(self):
        data = example_rows()
        keys = [key for key in COLUMNS if key not in DEMO_MAP["defaults"]]
        rows = [[DEMO_MAP["columns"][key] for key in keys] + ["Research notes"]]
        rows.extend([[values[COLUMNS.index(key)] for key in keys] + ["Market research findings"] for values in data[1:]])
        csv_input = csv_text(rows)
        with self.assertRaisesRegex(ValueError, "missing columns"):
            map_csv(csv_input)
        self.assertEqual(prepare(map_csv(csv_input, DEMO_MAP)), prepare(EXAMPLE))
        # Current nonempty cell wins over a fallback selected by the user.
        self.assertEqual(prepare(map_csv(EXAMPLE, {"defaults": {"currency": "EUR"}})), prepare(EXAMPLE))
        with self.assertRaisesRegex(ValueError, "missing source column"):
            map_csv(csv_input, {"columns": {"campaign_name": "missing"}})

    def test_selective_mapping_does_not_touch_source_and_handles_csv_bom(self):
        sheet = example_rows()
        sheet[0][COLUMNS.index("headline")] = "My headline"
        sheet[0].append("notes")
        for row in sheet[1:]:
            row.append("an unrelated note")
        path = self.folder / "research.csv"
        raw = ("\ufeff" + csv_text(sheet)).encode()
        path.write_bytes(raw)
        self.assertEqual(prepare(to_csv(path, mapping={"columns": {"headline": "My headline"}})), prepare(EXAMPLE))
        self.assertEqual(path.read_bytes(), raw)
        with self.assertRaisesRegex(ValueError, "only to XLSX"):
            to_csv(path, sheet="Research 1")

    def test_literal_carriage_return_in_quoted_copy_survives_conversion(self):
        data = example_rows()
        data[1][COLUMNS.index("primary_text")] = "First sentence.\rSecond sentence."
        converted = prepare(map_csv(csv_text(data)))
        self.assertEqual(converted["ads"][0]["primary_text"], "First sentence.\rSecond sentence.")

    def test_shared_and_inline_strings_and_numeric_budget(self):
        for shared in [True, False]:
            with self.subTest(shared=shared):
                path = self.folder / "budget.xlsx"
                workbook(path, example_rows(), shared=shared, numeric={"J2", "J3"})
                self.assertEqual(prepare(to_csv(path)), prepare(EXAMPLE))

    def test_flags_numeric_ids_and_formulas(self):
        path = self.folder / "unsafe.xlsx"
        workbook(path, example_rows(), numeric={"D2"})
        with self.assertRaisesRegex(ValueError, "Row 2, page_id: store IDs"):
            to_csv(path)
        workbook(path, example_rows(), formula={"J3"})
        with self.assertRaisesRegex(ValueError, "Row 3, budget_amount: export the formula"):
            to_csv(path)
        rows = example_rows()
        rows[0].append("research_formula")
        for row in rows[1:]:
            row.append("20")
        workbook(path, rows, formula={"R2"})
        self.assertEqual(prepare(to_csv(path, mapping={})), prepare(EXAMPLE))

    def test_sheet_selection_xml_refusal_and_no_surprising_format(self):
        path = self.folder / "multiple.xlsx"
        workbook(path, example_rows(), sheet_count=2)
        with self.assertRaisesRegex(ValueError, "Research 1, Research 2"):
            to_csv(path)
        with self.assertRaisesRegex(ValueError, "Unknown worksheet"):
            to_csv(path, sheet="Other")
        self.assertEqual(prepare(to_csv(path, sheet="Research 2")), prepare(EXAMPLE))
        workbook(path, example_rows(), dangerous=True)
        with self.assertRaisesRegex(ValueError, "unsupported declaration"):
            to_csv(path)

    def test_preserve_interior_blank_rows_drop_trailing_rows(self):
        rows = example_rows()
        rows.insert(2, [])
        rows.extend([[], [""] * len(COLUMNS)])
        path = self.folder / "blanks.xlsx"
        workbook(path, rows)
        for result in [map_csv(csv_text(rows)), to_csv(path)]:
            plan = prepare(result)
            self.assertEqual([ad["source_row"] for ad in plan["ads"]], [2, 4])
            self.assertFalse(result.endswith("\n\n"))

    def test_reject_invalid_mapping(self):
        for mapping in [[], {"guess": {}}, {"columns": {"extra": "unknown"}}, {"defaults": {"currency": 123}}]:
            with self.subTest(mapping=mapping):
                with self.assertRaisesRegex(ValueError, "[Ff]ield map"):
                    map_csv(EXAMPLE, mapping)


if __name__ == "__main__":
    unittest.main()
