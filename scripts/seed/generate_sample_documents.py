"""Generate the sample RAG documents in seed-data/documents/ from the catalogue JSON.

The repo ships the project catalogue (seed-data/*.json -> MySQL) but no documents for
the RAG side, so a fresh clone has an empty Qdrant and no answer can cite a source.
This script renders the same catalogue facts as Word files shaped like the documents an
Admin really uploads, so they go through the normal upload pipeline (parse ->
classify -> chunk -> embed -> conflict scan) instead of bypassing it:

* public/   — "Giới thiệu dự án": overview, location, towers, unit types, amenities.
              No prices: this is the tier customer chat may retrieve.
* internal/ — "Bảng giá & chính sách bán hàng": price table, sales policies and payment
              schedule. Sale/Admin only.
* conflict-demo/ — a deliberately contradicting revision of one internal document, to
              demo conflict detection. Only ingested on request.

Every document says it is a demo compilation of the catalogue, not a developer release.
The output is deterministic (fixed zip timestamps and core properties), so re-running
without changing seed-data/ leaves git clean.

Usage:
    python scripts/seed/generate_sample_documents.py
"""

from __future__ import annotations

import copy
import json
import unicodedata
import zipfile
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any

from docx import Document
from docx.document import Document as DocxDocument
from docx.shared import Pt

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED_DIR = REPO_ROOT / "seed-data"
OUTPUT_DIR = SEED_DIR / "documents"
MANIFEST_PATH = OUTPUT_DIR / "manifest.json"

_FIXED_TIMESTAMP = datetime(2026, 1, 1)
_FIXED_ZIP_DATE = (2026, 1, 1, 0, 0, 0)

DEMO_NOTICE = (
    "Tài liệu mẫu phục vụ demo hệ thống Auremont, tổng hợp từ dữ liệu catalog trong thư mục "
    "seed-data của repo. Đây không phải tài liệu phát hành chính thức của chủ đầu tư; số liệu "
    "chỉ mang tính tham khảo."
)

OVERVIEW_LABELS = {
    "product_types": "Loại hình sản phẩm",
    "product_type": "Loại hình sản phẩm",
    "scale": "Quy mô",
    "towers": "Các tòa",
    "towers_on_sale": "Tòa đang mở bán",
    "total_units": "Tổng số căn",
    "unit_types": "Loại căn",
    "area_range": "Diện tích",
    "land_area_range": "Diện tích đất",
    "construction_area_range": "Diện tích xây dựng",
    "total_floor_area_range": "Tổng diện tích sàn",
    "total_floor_area_sqm": "Tổng diện tích sàn (m²)",
    "floors": "Số tầng",
    "storeys": "Số tầng",
    "amenity_floors": "Tầng tiện ích",
    "handover": "Thời gian bàn giao",
    "ownership": "Hình thức sở hữu",
}
# Prices belong to the internal document only; the public tier must not carry them.
PRICE_OVERVIEW_KEYS = {"starting_price_per_sqm": "Giá khởi điểm (/m²)"}

TOWER_LABELS = {
    "subdivision": "Phân khu",
    "parent_sub_zone": "Thuộc khu",
    "scale": "Quy mô",
    "floor_use": "Công năng các tầng",
    "road_adjacency": "Tiếp giáp đường",
    "boundaries": "Ranh giới",
}


# --------------------------------------------------------------------------- formatting


def _number(value: float | int) -> str:
    """Vietnamese decimal comma, no trailing zeros: 43.2 -> '43,2', 36.0 -> '36'."""
    text = f"{value:,.2f}".rstrip("0").rstrip(".")
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def _price(value: int | float | None) -> str | None:
    if value is None:
        return None
    if value >= 1_000_000_000:
        return f"{_number(value / 1_000_000_000)} tỷ"
    if value >= 1_000_000:
        return f"{_number(value / 1_000_000)} triệu"
    return f"{_number(value)} đồng"


def _range(low: Any, high: Any, fmt) -> str:
    lo, hi = fmt(low) if low is not None else None, fmt(high) if high is not None else None
    if lo and hi:
        return lo if lo == hi else f"{lo} – {hi}"
    return lo or hi or ""


def _value(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(_value(item) for item in value)
    if isinstance(value, bool):
        return "Có" if value else "Không"
    if isinstance(value, (int, float)):
        return _number(value)
    return str(value)


def _ascii_name(text: str) -> str:
    folded = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    folded = "".join(ch for ch in folded if unicodedata.category(ch) != "Mn")
    words = "".join(ch if ch.isalnum() else " " for ch in folded).split()
    return "_".join(words)


# --------------------------------------------------------------------------- docx helpers


def _new_document(title: str, subtitle: str) -> DocxDocument:
    doc = Document()
    doc.styles["Normal"].font.name = "Arial"
    doc.styles["Normal"].font.size = Pt(11)
    props = doc.core_properties
    props.title = title
    props.author = "Auremont seed generator"
    props.last_modified_by = "Auremont seed generator"
    props.created = _FIXED_TIMESTAMP
    props.modified = _FIXED_TIMESTAMP
    props.revision = 1

    doc.add_heading(title, level=0)
    doc.add_paragraph(subtitle)
    notice = doc.add_paragraph()
    notice.add_run(DEMO_NOTICE).italic = True
    return doc


def _table(doc: DocxDocument, header: list[str], rows: list[list[str]]) -> None:
    table = doc.add_table(rows=1, cols=len(header))
    table.style = "Table Grid"
    for cell, text in zip(table.rows[0].cells, header, strict=True):
        cell.text = text
        for run in cell.paragraphs[0].runs:
            run.bold = True
    for row in rows:
        cells = table.add_row().cells
        for cell, text in zip(cells, row, strict=True):
            cell.text = text
    doc.add_paragraph()


def _key_value_table(doc: DocxDocument, pairs: list[tuple[str, str]]) -> None:
    if pairs:
        _table(doc, ["Hạng mục", "Thông tin"], [[k, v] for k, v in pairs if v])


def _bullets(doc: DocxDocument, items: list[str]) -> None:
    for item in items:
        doc.add_paragraph(item, style="List Bullet")


def _save(doc: DocxDocument, path: Path) -> None:
    """Save with fixed zip timestamps so an unchanged input gives byte-identical output."""
    raw = BytesIO()
    doc.save(raw)
    raw.seek(0)
    out = BytesIO()
    with zipfile.ZipFile(raw) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            fixed = zipfile.ZipInfo(info.filename, date_time=_FIXED_ZIP_DATE)
            fixed.compress_type = zipfile.ZIP_DEFLATED
            fixed.external_attr = info.external_attr
            dst.writestr(fixed, src.read(info.filename))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out.getvalue())


# --------------------------------------------------------------------------- content


def _display_name(project: dict) -> str:
    return project.get("full_name") or project.get("name") or project["id"]


def _location_line(project: dict) -> str:
    location = project.get("location") or {}
    parts = [location.get("within"), location.get("district"), location.get("city")]
    line = ", ".join(part for part in parts if part)
    if location.get("wards"):
        line += f" (gồm {_value(location['wards'])})"
    if location.get("area_hectares"):
        line += f"; quy mô {_number(location['area_hectares'])} ha"
    return line


def build_public_document(data: dict) -> DocxDocument:
    project = data["project"]
    name = _display_name(project)
    doc = _new_document(f"{name} — Giới thiệu dự án", "Tài liệu công khai, có thể gửi cho khách hàng.")

    doc.add_heading("1. Tổng quan", level=1)
    for key in ("description", "overview_description", "apartment_description", "villa_description"):
        if project.get(key):
            doc.add_paragraph(project[key])
    pairs = [
        ("Tên dự án", name),
        ("Tên gọi khác", _value(project.get("alternate_name") or project.get("aliases") or "")),
        ("Chủ đầu tư", project.get("developer") or ""),
        ("Thuộc khu", project.get("sub_zone") or ""),
        ("Vị trí", _location_line(project)),
    ]
    overview = project.get("overview") or {}
    pairs += [(OVERVIEW_LABELS.get(k, k), _value(v)) for k, v in overview.items() if k not in PRICE_OVERVIEW_KEYS]
    _key_value_table(doc, pairs)

    if project.get("location_description") or project.get("location_highlights") or project.get("highlights"):
        doc.add_heading("2. Vị trí và điểm nổi bật", level=1)
        if project.get("location_description"):
            doc.add_paragraph(project["location_description"])
        _bullets(doc, project.get("location_highlights") or [])
        _bullets(doc, [_value(item) for item in project.get("highlights") or []])

    if data.get("business_conditions", {}).get("description"):
        doc.add_heading("Điều kiện kinh doanh", level=2)
        doc.add_paragraph(data["business_conditions"]["description"])

    for tower, details in (data.get("tower_details") or {}).items():
        doc.add_heading(f"3. Thông tin tòa {tower}", level=1)
        _key_value_table(
            doc,
            [(TOWER_LABELS.get(k, k), _value(v)) for k, v in details.items() if not k.startswith("source")],
        )

    layouts = sorted(data.get("unit_layouts") or [], key=lambda item: item.get("display_order", 0))
    if layouts:
        doc.add_heading("4. Loại căn và diện tích mặt bằng", level=1)
        _table(
            doc,
            ["Mặt bằng", "Loại căn", "Diện tích (m²)"],
            [
                [item.get("name", ""), item.get("apartment_type", ""), _value(item.get("size_sqm") or "")]
                for item in layouts
            ],
        )
    elif data.get("pricing"):
        doc.add_heading("4. Loại sản phẩm và diện tích", level=1)
        _table(
            doc,
            ["Loại sản phẩm", "Loại căn", "Diện tích (m²)", "Số tầng"],
            [
                [
                    row.get("category", ""),
                    row.get("apartment_type", ""),
                    _range(row.get("size_min_sqm"), row.get("size_max_sqm"), _number),
                    row.get("storeys", ""),
                ]
                for row in data["pricing"]
            ],
        )

    amenities = data.get("amenities") or []
    if amenities or data.get("amenities_summary"):
        doc.add_heading("5. Tiện ích", level=1)
        if data.get("amenities_summary"):
            doc.add_paragraph(data["amenities_summary"])
        groups: dict[str, list[str]] = {}
        for item in amenities:
            text = item["name"]
            if item.get("description"):
                text += f": {item['description']}"
            groups.setdefault(item.get("category") or "Tiện ích khác", []).append(text)
        for group, items in groups.items():
            doc.add_heading(group, level=2)
            _bullets(doc, items)
    return doc


def build_internal_document(data: dict, *, title_suffix: str = "", version_note: str | None = None) -> DocxDocument:
    project = data["project"]
    name = _display_name(project)
    doc = _new_document(
        f"{name} — Bảng giá & chính sách bán hàng{title_suffix}",
        "Lưu hành nội bộ — chỉ dành cho Sale và Admin, không gửi nguyên văn cho khách hàng.",
    )
    if version_note:
        doc.add_paragraph(version_note)

    section = 1
    if data.get("pricing"):
        doc.add_heading(f"{section}. Bảng giá tham khảo", level=1)
        section += 1
        rows = []
        for row in data["pricing"]:
            price = _range(row.get("price_min"), row.get("price_max"), _price)
            rows.append(
                [
                    row.get("category", ""),
                    row.get("apartment_type", ""),
                    _range(row.get("size_min_sqm"), row.get("size_max_sqm"), _number),
                    f"{price} {row.get('currency', 'VND')}" if price else row.get("price_note") or "Liên hệ",
                    row.get("description", ""),
                ]
            )
        _table(doc, ["Loại sản phẩm", "Loại căn", "Diện tích (m²)", "Giá bán tham khảo", "Ghi chú"], rows)
        overview = project.get("overview") or {}
        for key, label in PRICE_OVERVIEW_KEYS.items():
            if overview.get(key):
                doc.add_paragraph(f"{label}: {_value(overview[key])}")

    if data.get("sales_policies"):
        doc.add_heading(f"{section}. Chính sách bán hàng", level=1)
        section += 1
        _table(
            doc,
            ["STT", "Nhóm chính sách", "Nội dung"],
            [
                [str(p.get("no", i + 1)), p.get("type", ""), p.get("content", "")]
                for i, p in enumerate(data["sales_policies"])
            ],
        )

    if data.get("payment_schedule"):
        doc.add_heading(f"{section}. Tiến độ thanh toán", level=1)
        _table(
            doc,
            ["Đợt", "Nội dung"],
            [[p.get("label", str(p.get("no", ""))), p.get("content", "")] for p in data["payment_schedule"]],
        )
    return doc


def _has_internal_content(data: dict) -> bool:
    return bool(data.get("pricing") or data.get("sales_policies") or data.get("payment_schedule"))


def _conflict_variant(data: dict) -> dict:
    """The Beverly price/policy sheet with contradicting figures, for the conflict demo."""
    variant = copy.deepcopy(data)
    for row in variant["pricing"]:
        if row.get("apartment_type") == "2 ngủ":
            row["price_min"], row["price_max"] = 3_600_000_000, 4_300_000_000
    for policy in variant["sales_policies"]:
        if "Early Bird" in policy["content"]:
            policy["content"] = "Early Bird chiết khấu 6% cho 200 căn đầu tiên"
        if policy.get("type") == "Vay vốn":
            policy["content"] = "Hỗ trợ vay 65% giá trị căn hộ, lãi suất 0%, ân hạn nợ gốc đến 20/06/2026"
    return variant


# --------------------------------------------------------------------------- main


def _source_files() -> list[Path]:
    return [
        SEED_DIR / "vinhomes_ocean_park.json",
        *sorted((SEED_DIR / "apartments").glob("*.json")),
        *sorted((SEED_DIR / "villas-shops").glob("*.json")),
    ]


def main() -> None:
    manifest: list[dict] = []

    def emit(doc: DocxDocument, folder: str, filename: str, project_id: str, visibility: str, kind: str, group: str):
        relative = f"{folder}/{filename}"
        _save(doc, OUTPUT_DIR / relative)
        manifest.append(
            {
                "file": relative,
                "project_id": project_id,
                "visibility": visibility,
                "kind": kind,
                "group": group,
            }
        )
        print(f"[docx] {relative}")

    for path in _source_files():
        data = json.loads(path.read_text(encoding="utf-8"))
        project = data["project"]
        base = _ascii_name(project.get("name") or project["id"])

        emit(
            build_public_document(data),
            "public",
            f"{base}_Gioi_thieu_du_an.docx",
            project["id"],
            "public",
            "project_overview",
            "default",
        )
        if _has_internal_content(data):
            emit(
                build_internal_document(data),
                "internal",
                f"{base}_Bang_gia_va_chinh_sach_ban_hang.docx",
                project["id"],
                "internal",
                "price_and_policy",
                "default",
            )
        if project["id"] == "the-beverly":
            emit(
                build_internal_document(
                    _conflict_variant(data),
                    title_suffix=" (bản điều chỉnh)",
                    version_note="Bản điều chỉnh bảng giá và chính sách căn hộ The Beverly, áp dụng cho cùng các tòa BE1–BE4.",
                ),
                "conflict-demo",
                f"{base}_Bang_gia_va_chinh_sach_ban_hang_ban_dieu_chinh.docx",
                project["id"],
                "internal",
                "price_and_policy",
                "conflict-demo",
            )

    MANIFEST_PATH.write_text(
        json.dumps({"count": len(manifest), "documents": manifest}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[manifest] {MANIFEST_PATH.relative_to(REPO_ROOT)} — {len(manifest)} documents")


if __name__ == "__main__":
    main()
