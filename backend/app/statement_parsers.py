"""Deterministic, bounded CSV / XLSX / PDF statement parsers (zero AI usage)."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import asyncio
import csv
import io
import math
import re
from typing import Literal
import zipfile
import anyio
from fastapi import HTTPException

MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_BINARY_BYTES = 5 * 1024 * 1024
MAX_XLSX_UNCOMPRESSED_BYTES = 30 * 1024 * 1024
MAX_XLSX_ZIP_ENTRIES = 500
MAX_XLSX_SCAN_SHEETS = 20
MAX_ROWS = 500
MAX_COLS = 50
MAX_RAW_ROWS = 2000
MAX_PDF_PAGES = 30
MAX_SCAN_ROWS = 60
PARSE_TIMEOUT_SECONDS = 25.0
_PARSE_SEMAPHORE = asyncio.Semaphore(2)

ALIASES: dict[str, list[str]] = {
    'date': [
        'date', 'transaction date', 'trans date', 'posting date', 'value date', 'date/time',
        'วันที่', 'วันที่ทำรายการ', 'วันที่รายการ', 'วัน/เวลา', 'วันที่/เวลา', 'วันที่ทำรายการ/เวลา',
    ],
    'description': [
        'description', 'details', 'description/details', 'particulars', 'channel', 'memo',
        'รายละเอียด', 'รายการ', 'รายละเอียดรายการ', 'รายการเดินบัญชี', 'รายละเอียดการทำรายการ', 'รายการย่อ', 'คำอธิบาย',
    ],
    'amount': [
        'amount', 'amount (thb)', 'จำนวนเงิน', 'จำนวนเงิน (บาท)', 'ยอดเงิน',
    ],
    'debit': [
        'debit', 'debit (thb)', 'withdrawal', 'withdrawals', 'withdrawal (thb)',
        'ถอน', 'เงินออก', 'รายจ่าย', 'ถอนเงิน', 'ถอน/จ่าย', 'ถอน/โอนออก', 'จำนวนเงินถอน', 'จ่ายออก',
    ],
    'credit': [
        'credit', 'credit (thb)', 'deposit', 'deposits', 'deposit (thb)',
        'ฝาก', 'เงินเข้า', 'รายรับ', 'ฝากเงิน', 'ฝาก/รับ', 'ฝาก/โอนเข้า', 'จำนวนเงินฝาก', 'รับเข้า',
    ],
    'kind': ['type', 'kind', 'ประเภท'],
    'category': ['category', 'หมวดหมู่', 'หมวด'],
    'reference': [
        'reference', 'transaction id', 'reference no', 'ref no', 'ref.', 'cheque/ref no',
        'เลขที่รายการ', 'รหัสรายการ', 'เลขที่อ้างอิง',
    ],
    'balance': [
        'balance', 'running balance', 'closing balance', 'ending balance', 'outstanding balance',
        'ยอดคงเหลือ', 'ยอดคงเหลือ (บาท)', 'ยอดคงเหลือ (thb)', 'ยอดปิดงวด',
    ],
}

_ALL_ALIASES = frozenset(a.casefold() for vals in ALIASES.values() for a in vals)
_FOOTER_RE = re.compile(
    r'^(?:รวม|ยอดรวม|รวมทั้งสิ้น|สรุป|total|grand total|ending balance|opening balance|brought forward|carried forward|หมายเหตุ|note)(?:$|[\s:：\-/])',
    re.IGNORECASE,
)


@dataclass
class ParsedTable:
    file_type: Literal['csv', 'xlsx', 'pdf']
    headers: list[str]
    rows: list[dict[str, str]]
    sheets: list[str]
    selected_sheet: str
    header_row: int


def _fail(detail):
    raise HTTPException(422, detail)


def detect_format(filename: str, raw: bytes) -> Literal['csv', 'xlsx', 'pdf']:
    ext = (filename or '').rsplit('.', 1)[-1].lower() if '.' in (filename or '') else ''
    if raw.startswith(b'%PDF-'):
        return 'pdf'
    if raw.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1') or ext == 'xls':
        _fail('ยังไม่รองรับไฟล์ .xls รุ่นเก่า กรุณาบันทึกเป็น .xlsx หรือ .csv')
    if raw.startswith(b'PK\x03\x04') and (ext == 'xlsx' or b'xl/workbook.xml' in raw[:65536] or b'xl/' in raw[:65536]):
        return 'xlsx'
    if ext == 'pdf':
        _fail('ไฟล์นี้ไม่ใช่ PDF ที่ถูกต้อง')
    if ext == 'xlsx':
        _fail('ไฟล์นี้ไม่ใช่ .xlsx ที่ถูกต้อง')
    return 'csv'


def _normalize_cell(value) -> str:
    if value is None:
        return ''
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return ''
        dec = Decimal(str(value))
        if dec == dec.to_integral_value():
            return str(int(dec))
        return format(dec.normalize(), 'f')
    if isinstance(value, Decimal):
        return format(value, 'f')
    return re.sub(r'\s+', ' ', str(value)).strip()


def _dedupe_headers(raw_headers: list[str]) -> list[str]:
    headers: list[str] = []
    seen: dict[str, int] = {}
    for idx, cell in enumerate(raw_headers, 1):
        name = cell.strip() or f'คอลัมน์ {idx}'
        count = seen.get(name, 0) + 1
        seen[name] = count
        if count > 1:
            name = f'{name} ({count})'
        headers.append(name)
    return headers


def _header_score(row: list[str]) -> int:
    score = 0
    matched_fields: set[str] = set()
    for cell in row:
        norm = cell.strip().casefold()
        if not norm:
            continue
        for field, aliases in ALIASES.items():
            if field in matched_fields:
                continue
            if norm in aliases:
                score += 10
                matched_fields.add(field)
                break
            if len(norm) >= 3 and any(a in norm or norm in a for a in aliases if len(a) >= 4):
                score += 3
                matched_fields.add(field)
                break
    return score


def _trim_empty_edges(row: list[str]) -> list[str]:
    end = len(row)
    while end > 0 and not row[end - 1].strip():
        end -= 1
    return row[:end]


def _is_footer_row(row: list[str]) -> bool:
    non_empty = [c.strip() for c in row if c.strip()]
    if not non_empty:
        return True
    first = non_empty[0]
    if _FOOTER_RE.match(first):
        return True
    return False


def _is_repeated_header(row: list[str], headers_folded: list[str]) -> bool:
    if len(row) < 2:
        return False
    matches = 0
    compared = 0
    for a, b in zip(row, headers_folded):
        af = a.strip().casefold()
        if not af and not b:
            continue
        compared += 1
        if af == b:
            matches += 1
    return compared >= 2 and matches >= max(2, int(compared * 0.7))


def _assemble_table(
    file_type: Literal['xlsx', 'pdf'],
    raw_rows: list[list[str]],
    sheets: list[str],
    selected_sheet: str,
    header_row: int | None = None,
) -> ParsedTable:
    non_empty = [(idx + 1, _trim_empty_edges(r)) for idx, r in enumerate(raw_rows) if any(c.strip() for c in r)]
    if len(non_empty) < 2:
        _fail('ต้องมีหัวคอลัมน์และอย่างน้อยหนึ่งรายการในไฟล์')

    if header_row is not None:
        if header_row < 1:
            _fail('หมายเลขแถวหัวตารางต้องตั้งแต่ 1 ขึ้นไป')
        pos = next((i for i, (rn, _) in enumerate(non_empty) if rn == header_row), None)
        if pos is None:
            _fail(f'ไม่พบแถวหัวตารางที่แถว {header_row}')
        chosen_pos = pos
        chosen_row_no = header_row
    else:
        candidates = non_empty[:25]
        best_pos = 0
        best_score = -1
        for i, (_, cells) in enumerate(candidates):
            score = _header_score(cells)
            if score > best_score and sum(1 for c in cells if c.strip()) >= 2:
                best_score = score
                best_pos = i
        chosen_pos = best_pos
        chosen_row_no = non_empty[chosen_pos][0]

    header_cells = non_empty[chosen_pos][1]
    if not header_cells:
        _fail('ไม่พบหัวคอลัมน์ในแถวที่เลือก')
    if len(header_cells) > MAX_COLS:
        _fail(f'จำนวนคอลัมน์ต้องไม่เกิน {MAX_COLS} คอลัมน์')

    headers = _dedupe_headers(header_cells)
    headers_folded = [h.strip().casefold() for h in header_cells]
    width = len(headers)

    records: list[dict[str, str]] = []
    for _, cells in non_empty[chosen_pos + 1:]:
        if _is_repeated_header(cells, headers_folded):
            continue
        if _is_footer_row(cells):
            continue
        # Pad or merge trailing overflow into last column carefully only if empty trailing cells.
        padded = cells[:width] + [''] * max(0, width - len(cells))
        if not any(c.strip() for c in padded):
            continue
        records.append(dict(zip(headers, padded)))
        if len(records) > MAX_ROWS:
            raise HTTPException(413, 'นำเข้าได้ไม่เกิน 500 รายการต่อไฟล์')

    if not records:
        _fail('ไม่พบแถวรายการเงินใต้หัวตาราง กรุณาลองเปลี่ยนชีตหรือหมายเลขแถวหัวตาราง')
    return ParsedTable(
        file_type=file_type,
        headers=headers,
        rows=records,
        sheets=sheets,
        selected_sheet=selected_sheet,
        header_row=chosen_row_no,
    )


def parse_csv(raw: bytes, encoding: str, header_row: int | None = None) -> ParsedTable:
    if len(raw) > MAX_CSV_BYTES:
        raise HTTPException(413, 'ไฟล์ต้องไม่เกิน 2 MB')
    if encoding not in ('utf-8-sig', 'cp874'):
        _fail('เลือก UTF-8 หรือ Thai Windows-874')
    try:
        text = raw.decode(encoding)
    except UnicodeError:
        _fail('อ่านภาษาในไฟล์ไม่ได้ ลองเปลี่ยนการเข้ารหัสไฟล์')
    if '\x00' in text:
        _fail('รองรับไฟล์ CSV, XLSX หรือ PDF เท่านั้น')
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=',;\t')
    except csv.Error:
        dialect = csv.excel
    try:
        all_rows: list[list[str]] = []
        non_empty_seen = 0
        for row_idx, r in enumerate(csv.reader(io.StringIO(text, newline=''), dialect), 1):
            all_rows.append(r)
            if any(c.strip() for c in r):
                non_empty_seen += 1
                if non_empty_seen > MAX_ROWS + MAX_SCAN_ROWS:
                    raise HTTPException(413, 'นำเข้าได้ไม่เกิน 500 รายการต่อไฟล์')
            if row_idx >= MAX_RAW_ROWS:
                break
    except csv.Error:
        _fail('โครงสร้าง CSV ไม่ถูกต้อง')
    if header_row is not None and header_row > 1:
        if header_row > len(all_rows):
            _fail(f'ไม่พบแถวหัวตารางที่แถว {header_row}')
        all_rows = all_rows[header_row - 1:]
        chosen_row_no = header_row
    else:
        chosen_row_no = 1
    rows = [r for r in all_rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        _fail('ต้องมีหัวคอลัมน์และอย่างน้อยหนึ่งรายการ')
    headers = [h.strip() for h in rows[0]]
    if not all(headers) or len(set(headers)) != len(headers) or len(headers) > MAX_COLS:
        _fail('ชื่อคอลัมน์ต้องไม่ว่าง ไม่ซ้ำ และไม่เกิน 50 คอลัมน์')
    if len(rows) - 1 > MAX_ROWS:
        raise HTTPException(413, 'นำเข้าได้ไม่เกิน 500 รายการต่อไฟล์')
    if any(len(r) != len(headers) for r in rows[1:]):
        _fail('จำนวนคอลัมน์บางแถวไม่ตรงกับหัวตาราง')
    return ParsedTable(
        file_type='csv',
        headers=headers,
        rows=[dict(zip(headers, r)) for r in rows[1:]],
        sheets=[],
        selected_sheet='',
        header_row=chosen_row_no,
    )


def _check_xlsx_zip_bounds(raw: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_XLSX_ZIP_ENTRIES:
                raise HTTPException(413, 'ไฟล์ XLSX มีโครงสร้างภายในใหญ่เกินขีดจำกัดที่ปลอดภัย')
            # Verify actual decompressed stream size, not just spoofable central directory headers.
            total_uncompressed = 0
            for info in infos:
                if info.file_size > MAX_XLSX_UNCOMPRESSED_BYTES:
                    raise HTTPException(413, 'ไฟล์ XLSX มีขนาดข้อมูลภายในใหญ่เกินขีดจำกัดที่ปลอดภัย')
                with zf.open(info, 'r') as member:
                    while True:
                        chunk = member.read(65536)
                        if not chunk:
                            break
                        total_uncompressed += len(chunk)
                        if total_uncompressed > MAX_XLSX_UNCOMPRESSED_BYTES:
                            raise HTTPException(413, 'ไฟล์ XLSX มีขนาดข้อมูลภายในใหญ่เกินขีดจำกัดที่ปลอดภัย')
    except HTTPException:
        raise
    except (zipfile.BadZipFile, RuntimeError, OSError):
        _fail('เปิดไฟล์ XLSX ไม่ได้ กรุณาตรวจสอบว่าไฟล์ไม่เสียหายและไม่มีรหัสผ่าน')


def _read_sheet_rows(ws) -> list[list[str]]:
    raw_rows: list[list[str]] = []
    non_empty_seen = 0
    for total_seen, row in enumerate(ws.iter_rows(max_row=MAX_RAW_ROWS, max_col=MAX_COLS, values_only=True), 1):
        cells = [_normalize_cell(v) for v in row[:MAX_COLS]]
        raw_rows.append(cells)
        if any(cells):
            non_empty_seen += 1
            if non_empty_seen > MAX_ROWS + MAX_SCAN_ROWS:
                raise HTTPException(413, 'นำเข้าได้ไม่เกิน 500 รายการต่อไฟล์')
        if total_seen >= MAX_RAW_ROWS:
            break
    return raw_rows


def parse_xlsx(raw: bytes, sheet: str = '', header_row: int | None = None) -> ParsedTable:
    if len(raw) > MAX_BINARY_BYTES:
        raise HTTPException(413, 'ไฟล์ XLSX ต้องไม่เกิน 5 MB')
    _check_xlsx_zip_bounds(raw)
    try:
        import openpyxl
    except ImportError:
        _fail('ระบบยังไม่ได้ติดตั้งตัวอ่านไฟล์ XLSX (openpyxl)')

    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception:
        _fail('เปิดไฟล์ XLSX ไม่ได้ กรุณาตรวจสอบว่าไฟล์ไม่เสียหายและไม่มีรหัสผ่าน')

    try:
        sheets = list(wb.sheetnames)
        if not sheets:
            _fail('ไฟล์ XLSX ไม่มีชีตข้อมูล')
        requested = sheet.strip() if sheet else ''
        if requested:
            if requested not in sheets:
                raise HTTPException(
                    422,
                    detail={'message': f'ไม่พบชีตชื่อ "{requested}" ในไฟล์นี้', 'sheets': sheets, 'selected_sheet': sheets[0]},
                )
            raw_rows = _read_sheet_rows(wb[requested])
            try:
                return _assemble_table('xlsx', raw_rows, sheets, requested, header_row=header_row)
            except HTTPException as exc:
                if exc.status_code == 422 and isinstance(exc.detail, str):
                    raise HTTPException(422, detail={'message': exc.detail, 'sheets': sheets, 'selected_sheet': requested})
                raise

        # Auto-select the best sheet when the user hasn't picked one yet (handles bank cover sheets).
        best_table: ParsedTable | None = None
        best_rank: tuple[int, int] = (-1, -1)
        last_error: str | None = None
        for name in sheets[:MAX_XLSX_SCAN_SHEETS]:
            raw_rows = _read_sheet_rows(wb[name])
            try:
                table = _assemble_table('xlsx', raw_rows, sheets, name, header_row=header_row)
            except HTTPException as exc:
                if exc.status_code == 413:
                    raise
                if isinstance(exc.detail, str):
                    last_error = exc.detail
                continue
            rank = (_header_score(table.headers), len(table.rows))
            if rank > best_rank:
                best_rank = rank
                best_table = table
        if best_table is not None:
            return best_table
        raise HTTPException(
            422,
            detail={
                'message': last_error or 'ไม่พบตารางรายการเงินในไฟล์ XLSX นี้',
                'sheets': sheets,
                'selected_sheet': sheets[0],
            },
        )
    finally:
        wb.close()


def _is_pdf_password_error(exc: Exception) -> bool:
    for err in (exc, getattr(exc, '__cause__', None), getattr(exc, '__context__', None)):
        if err is None:
            continue
        blob = f'{err.__class__.__name__} {err!r} {err}'.lower()
        if 'password' in blob or 'encrypt' in blob:
            return True
    return False


def parse_pdf(raw: bytes, password: str = '', header_row: int | None = None) -> ParsedTable:
    if len(raw) > MAX_BINARY_BYTES:
        raise HTTPException(413, 'ไฟล์ PDF ต้องไม่เกิน 5 MB')
    try:
        import pdfplumber
    except ImportError:
        _fail('ระบบยังไม่ได้ติดตั้งตัวอ่านไฟล์ PDF (pdfplumber)')

    try:
        pdf = pdfplumber.open(io.BytesIO(raw), password=password or None)
    except Exception as exc:
        if _is_pdf_password_error(exc):
            raise HTTPException(
                422,
                detail={'message': 'PDF นี้มีรหัสผ่าน กรุณากรอกรหัสผ่านให้ถูกต้อง', 'needs_password': True},
            )
        _fail('เปิดไฟล์ PDF ไม่ได้ กรุณาตรวจสอบว่าไฟล์ไม่เสียหาย')

    try:
        if len(pdf.pages) > MAX_PDF_PAGES:
            raise HTTPException(413, f'ไฟล์ PDF ต้องไม่เกิน {MAX_PDF_PAGES} หน้า')

        total_text_chars = 0
        merged_rows: list[list[str]] = []
        for page in pdf.pages:
            page_text = (page.extract_text() or '').strip()
            total_text_chars += len(re.sub(r'\s+', '', page_text))
            tables = page.extract_tables() or []
            if not tables:
                tables = page.extract_tables(
                    table_settings={'vertical_strategy': 'text', 'horizontal_strategy': 'text'}
                ) or []
            for table in tables:
                for row in table:
                    if not row:
                        continue
                    cleaned = [_normalize_cell(c) for c in row[:MAX_COLS]]
                    if any(cleaned):
                        merged_rows.append(cleaned)
                        if len(merged_rows) > MAX_ROWS + MAX_SCAN_ROWS:
                            raise HTTPException(413, 'นำเข้าได้ไม่เกิน 500 รายการต่อไฟล์')
    except HTTPException:
        raise
    except Exception as exc:
        if _is_pdf_password_error(exc):
            raise HTTPException(
                422,
                detail={'message': 'PDF นี้มีรหัสผ่าน กรุณากรอกรหัสผ่านให้ถูกต้อง', 'needs_password': True},
            )
        _fail('ไม่สามารถอ่านตารางในไฟล์ PDF นี้ได้ กรุณาลองส่งออกเป็น CSV หรือ XLSX')
    finally:
        pdf.close()

    if total_text_chars < 20:
        _fail('PDF นี้เป็นภาพสแกน (ไม่มีข้อความ) จึงนำเข้าแบบ Statement โดยตรงไม่ได้ กรุณาใช้ไฟล์ e-Statement ต้นฉบับ หรือส่งรูปสลิปทาง AI Inbox/แชท')
    if len(merged_rows) < 2:
        _fail('ไม่พบตารางรายการเงินในไฟล์ PDF นี้ กรุณาลองส่งออกเป็น CSV หรือ XLSX')

    return _assemble_table('pdf', merged_rows, [], '', header_row=header_row)


def _subprocess_parse_entry(input_path: str, output_path: str) -> None:
    import pickle
    try:
        with open(input_path, 'rb') as fh:
            fmt, raw, sheet, header_row, pdf_password = pickle.load(fh)
        if fmt == 'xlsx':
            table = parse_xlsx(raw, sheet=sheet, header_row=header_row)
        elif fmt == 'pdf':
            table = parse_pdf(raw, password=pdf_password, header_row=header_row)
        else:
            table = parse_csv(raw, encoding='utf-8-sig', header_row=header_row)
        payload = ('ok', table)
    except HTTPException as exc:
        payload = ('http', exc.status_code, exc.detail)
    except Exception:
        payload = ('http', 422, 'ไม่สามารถอ่านไฟล์ได้ กรุณาตรวจสอบว่าไฟล์ไม่เสียหาย')
    with open(output_path, 'wb') as fh:
        pickle.dump(payload, fh)


def _run_isolated_binary_parse(
    fmt: str,
    raw: bytes,
    sheet: str,
    header_row: int | None,
    pdf_password: str,
    timeout: float = PARSE_TIMEOUT_SECONDS,
) -> ParsedTable:
    """Run untrusted PDF/XLSX parsing in a killable spawn subprocess to prevent zombie threads & OOM."""
    import multiprocessing
    import os
    import pickle
    import tempfile

    fd_in, input_path = tempfile.mkstemp(prefix='sf-parse-in-')
    fd_out, output_path = tempfile.mkstemp(prefix='sf-parse-out-')
    try:
        os.chmod(input_path, 0o600)
        os.chmod(output_path, 0o600)
        with os.fdopen(fd_in, 'wb') as fh:
            pickle.dump((fmt, raw, sheet, header_row, pdf_password), fh)
        os.close(fd_out)
        ctx = multiprocessing.get_context('spawn')
        proc = ctx.Process(target=_subprocess_parse_entry, args=(input_path, output_path), daemon=True)
        proc.start()
        proc.join(timeout=timeout)
        if proc.is_alive():
            proc.kill()
            proc.join(timeout=5)
            raise HTTPException(422, 'ไฟล์ซับซ้อนเกินไปและใช้เวลาอ่านนานเกินกำหนด กรุณาลองส่งออกเป็น CSV หรือลดจำนวนหน้า')
        if proc.exitcode != 0 or os.path.getsize(output_path) == 0:
            raise HTTPException(422, 'ไม่สามารถอ่านไฟล์ได้ กรุณาตรวจสอบว่าไฟล์ไม่เสียหายหรือลดขนาดไฟล์')
        with open(output_path, 'rb') as fh:
            status, *rest = pickle.load(fh)
        if status == 'ok':
            return rest[0]
        raise HTTPException(rest[0], detail=rest[1])
    finally:
        for path in (input_path, output_path):
            try:
                os.unlink(path)
            except OSError:
                pass


async def parse_upload(
    file,
    encoding: str = 'utf-8-sig',
    sheet: str = '',
    header_row: int | None = None,
    pdf_password: str = '',
) -> ParsedTable:
    raw = await file.read(MAX_BINARY_BYTES + 1)
    if len(raw) > MAX_BINARY_BYTES:
        raise HTTPException(413, 'ไฟล์ต้องไม่เกิน 5 MB (CSV สูงสุด 2 MB)')
    fmt = detect_format(getattr(file, 'filename', '') or '', raw)

    async with _PARSE_SEMAPHORE:
        if fmt in ('xlsx', 'pdf'):
            return await anyio.to_thread.run_sync(
                _run_isolated_binary_parse, fmt, raw, sheet, header_row, pdf_password, PARSE_TIMEOUT_SECONDS
            )
        try:
            return await asyncio.wait_for(
                anyio.to_thread.run_sync(parse_csv, raw, encoding, header_row),
                timeout=PARSE_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            raise HTTPException(422, 'ไฟล์ซับซ้อนเกินไปและใช้เวลาอ่านนานเกินกำหนด กรุณาลองส่งออกเป็น CSV หรือลดจำนวนหน้า') from None
