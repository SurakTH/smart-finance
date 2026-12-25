"""Tests for deterministic XLSX and PDF statement imports (including password & scanned PDFs)."""
from datetime import date
import io
import openpyxl
from pypdf import PdfReader, PdfWriter
from test_finance import ids


def _make_xlsx_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws_cover = wb.active
    ws_cover.title = 'Cover'
    ws_cover.append(['Bank Statement Export'])
    ws_cover.append(['Not transaction data'])

    ws = wb.create_sheet('Transactions')
    ws.append(['ธนาคารตัวอย่าง'])
    ws.append(['บัญชีออมทรัพย์ 123-4-56789-0'])
    ws.append([''])
    ws.append(['วันที่ทำรายการ', 'รายละเอียด', 'ถอน/จ่าย', 'ฝาก/รับ', 'ยอดคงเหลือ'])
    ws.append([date(2026, 10, 20), 'กาแฟอเมซอน', 75.50, None, 9924.50])
    ws.append(['21/10/2569 14:35', 'เงินเดือน', None, 30000, 39924.50])
    ws.append(['รวมทั้งสิ้น', '', 75.50, 30000, ''])

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _make_pdf_table_bytes(password: str = '', scanned_only: bool = False, pages: int = 1, borderless: bool = False) -> bytes:
    """Create a minimal valid PDF 1.4 file with bordered/borderless table lines & text across N pages."""
    def page_content(page_idx: int) -> bytes:
        if scanned_only:
            return b'q Q\n'
        lines = []
        x_cols = [40, 140, 320, 420, 520]
        y_rows = [720, 695, 670, 645]
        if not borderless:
            for y in y_rows:
                lines.append(f'{x_cols[0]} {y} m {x_cols[-1]} {y} l S')
            for x in x_cols:
                lines.append(f'{x} {y_rows[0]} m {x} {y_rows[-1]} l S')
        rows = [
            ('Date', 'Description', 'Debit', 'Credit'),
            (f'2026-10-{20 + page_idx * 2:02d}', f'Coffee P{page_idx + 1}', '80.00', ''),
            (f'2026-10-{21 + page_idx * 2:02d}', f'Salary P{page_idx + 1}', '', '25000.00'),
        ] if pages > 1 else [
            ('Date', 'Description', 'Debit', 'Credit'),
            ('2026-10-20', 'Coffee Shop', '80.00', ''),
            ('2026-10-21', 'Salary Deposit', '', '25000.00'),
        ]
        for r_idx, row in enumerate(rows):
            y_text = y_rows[r_idx] - 17
            for c_idx, cell in enumerate(row):
                if cell:
                    lines.append(f'BT /F1 10 Tf {x_cols[c_idx] + 6} {y_text} Td ({cell}) Tj ET')
        return '\n'.join(lines).encode('latin-1')

    objs: list[bytes] = []
    # Reserve obj 1 (Catalog) and obj 2 (Pages).
    kids_refs = []
    page_objs = []
    next_id = 3
    font_id = None
    if not scanned_only:
        font_id = next_id
        next_id += 1
    font_ref = f'/Font << /F1 {font_id} 0 R >>'.encode() if font_id else b''

    for p_idx in range(pages):
        pid = next_id
        cid = next_id + 1
        next_id += 2
        kids_refs.append(f'{pid} 0 R')
        content = page_content(p_idx)
        page_objs.append((
            pid,
            f'{pid} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << '.encode()
            + font_ref + f' >> /Contents {cid} 0 R >>\nendobj\n'.encode(),
        ))
        page_objs.append((
            cid,
            f'{cid} 0 obj\n<< /Length {len(content)} >>\nstream\n'.encode() + content + b'\nendstream\nendobj\n',
        ))

    objs.append(b'1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n')
    objs.append(f'2 0 obj\n<< /Type /Pages /Kids [{" ".join(kids_refs)}] /Count {pages} >>\nendobj\n'.encode())
    if font_id:
        objs.append(f'{font_id} 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n'.encode())
    for _, obj_bytes in page_objs:
        objs.append(obj_bytes)

    buf = io.BytesIO()
    buf.write(b'%PDF-1.4\n')
    offsets = [0]
    for obj in objs:
        offsets.append(buf.tell())
        buf.write(obj)
    xref_pos = buf.tell()
    buf.write(f'xref\n0 {len(objs) + 1}\n'.encode())
    buf.write(b'0000000000 65535 f \n')
    for off in offsets[1:]:
        buf.write(f'{off:010d} 00000 n \n'.encode())
    buf.write(f'trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n'.encode())
    raw = buf.getvalue()

    if password:
        reader = PdfReader(io.BytesIO(raw))
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        writer.encrypt(password)
        enc = io.BytesIO()
        writer.write(enc)
        return enc.getvalue()
    return raw


def test_xlsx_multi_sheet_preamble_detection_and_confirm(actor):
    c, w, _ = actor
    a = ids(c, w)
    base = f'/workspaces/{w}/imports'
    xlsx = _make_xlsx_bytes()

    cols = c.post(
        base + '/columns',
        files={'file': ('bank.xlsx', xlsx, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')},
        data={'sheet': 'Transactions'},
    )
    assert cols.status_code == 200, cols.text
    meta = cols.json()
    assert meta['file_type'] == 'xlsx'
    assert meta['sheets'] == ['Cover', 'Transactions']
    assert meta['selected_sheet'] == 'Transactions'
    assert meta['header_row'] == 4
    assert meta['count'] == 2
    assert len(meta['sample_rows']) == 2
    assert meta['suggested']['date'] == 'วันที่ทำรายการ'
    assert meta['suggested']['debit'] == 'ถอน/จ่าย'

    preview = c.post(
        base + '/preview',
        files={'file': ('bank.xlsx', xlsx, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')},
        data={'account_id': a['asset'], 'date_format': 'dmy', 'sheet': 'Transactions'},
    )
    assert preview.status_code == 200, preview.text
    p = preview.json()
    assert p['rows'][0]['occurred_on'] == '2026-10-20' and p['rows'][0]['amount'] == 7550 and p['rows'][0]['kind'] == 'expense'
    assert p['rows'][1]['occurred_on'] == '2026-10-21' and p['rows'][1]['amount'] == 3000000 and p['rows'][1]['kind'] == 'income'

    confirm = c.post(
        f'{base}/{p["id"]}/confirm',
        json={'rows': [{'index': r['index'], 'category_id': a[r['kind']]} for r in p['rows']]},
    )
    assert confirm.status_code == 200 and confirm.json()['imported'] == 2


def test_pdf_table_import_and_password_and_scanned_guards(actor):
    c, w, _ = actor
    a = ids(c, w)
    base = f'/workspaces/{w}/imports'
    plain_pdf = _make_pdf_table_bytes()

    cols = c.post(base + '/columns', files={'file': ('stmt.pdf', plain_pdf, 'application/pdf')})
    assert cols.status_code == 200, cols.text
    meta = cols.json()
    assert meta['file_type'] == 'pdf' and meta['count'] == 2
    assert meta['suggested']['date'] == 'Date'

    preview = c.post(
        base + '/preview',
        files={'file': ('stmt.pdf', plain_pdf, 'application/pdf')},
        data={'account_id': a['asset'], 'date_format': 'iso'},
    )
    assert preview.status_code == 200, preview.text
    p = preview.json()
    assert p['rows'][0]['description'] == 'Coffee Shop' and p['rows'][0]['amount'] == 8000
    assert p['rows'][1]['description'] == 'Salary Deposit' and p['rows'][1]['amount'] == 2500000

    # Password-protected PDF: missing password returns needs_password=true.
    locked_pdf = _make_pdf_table_bytes(password='123456')
    no_pw = c.post(base + '/columns', files={'file': ('locked.pdf', locked_pdf, 'application/pdf')})
    assert no_pw.status_code == 422 and no_pw.json()['detail'].get('needs_password') is True

    wrong_pw = c.post(base + '/columns', files={'file': ('locked.pdf', locked_pdf, 'application/pdf')}, data={'pdf_password': 'wrong'})
    assert wrong_pw.status_code == 422 and wrong_pw.json()['detail'].get('needs_password') is True

    ok_pw = c.post(base + '/columns', files={'file': ('locked.pdf', locked_pdf, 'application/pdf')}, data={'pdf_password': '123456'})
    assert ok_pw.status_code == 200 and ok_pw.json()['count'] == 2

    # Scanned / empty-text PDF returns friendly Thai error.
    scanned_pdf = _make_pdf_table_bytes(scanned_only=True)
    scanned = c.post(base + '/columns', files={'file': ('scan.pdf', scanned_pdf, 'application/pdf')})
    assert scanned.status_code == 422 and 'ภาพสแกน' in scanned.json()['detail']

    # Legacy .xls rejected cleanly.
    xls = c.post(base + '/columns', files={'file': ('old.xls', b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1test', 'application/vnd.ms-excel')})
    assert xls.status_code == 422 and '.xls' in xls.json()['detail']


def test_xlsx_auto_selects_best_sheet_thai_dates_parens_and_zip_bomb_guard(actor):
    import zipfile
    c, w, _ = actor
    a = ids(c, w)
    base = f'/workspaces/{w}/imports'
    xlsx = _make_xlsx_bytes()

    # Without specifying sheet, auto-picks 'Transactions' over 'Cover'.
    cols = c.post(
        base + '/columns',
        files={'file': ('bank.xlsx', xlsx, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')},
    )
    assert cols.status_code == 200, cols.text
    meta = cols.json()
    assert meta['selected_sheet'] == 'Transactions'
    assert meta['sheets'] == ['Cover', 'Transactions']

    # Invalid explicit sheet returns 422 along with available sheets list for UI recovery.
    bad_sheet = c.post(
        base + '/columns',
        files={'file': ('bank.xlsx', xlsx, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')},
        data={'sheet': 'NoSuchSheet'},
    )
    assert bad_sheet.status_code == 422
    assert bad_sheet.json()['detail']['sheets'] == ['Cover', 'Transactions']

    # Thai month abbreviation, English month name, parenthesized negative, and THB suffix.
    csv_thai = (
        'date,description,amount\n'
        '20 ต.ค. 69,กาแฟไทย,"(80.00)"\n'
        '21 Oct 2026,โบนัส,"1,250.00 THB"\n'
    ).encode('utf-8-sig')
    preview = c.post(
        base + '/preview',
        files={'file': ('thai.csv', csv_thai, 'text/csv')},
        data={'account_id': a['asset'], 'date_format': 'dmy'},
    )
    assert preview.status_code == 200, preview.text
    rows = preview.json()['rows']
    assert rows[0]['occurred_on'] == '2026-10-20' and rows[0]['kind'] == 'expense' and rows[0]['amount'] == 8000
    assert rows[1]['occurred_on'] == '2026-10-21' and rows[1]['kind'] == 'income' and rows[1]['amount'] == 125000

    # Synthetic zip-bomb XLSX (>30 MB uncompressed XML) rejected with 413.
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('xl/workbook.xml', b'A' * (32 * 1024 * 1024))
    bomb = c.post(
        base + '/columns',
        files={'file': ('bomb.xlsx', bomb_buf.getvalue(), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')},
    )
    assert bomb.status_code == 413


def test_pdf_multipage_repeated_headers_borderless_row_numbers_and_limits(actor):
    c, w, _ = actor
    a = ids(c, w)
    base = f'/workspaces/{w}/imports'

    # 2-page PDF with repeated header row -> 4 data rows, header not duplicated.
    mp_pdf = _make_pdf_table_bytes(pages=2)
    mp_prev = c.post(
        base + '/preview',
        files={'file': ('multi.pdf', mp_pdf, 'application/pdf')},
        data={'account_id': a['asset'], 'date_format': 'iso'},
    )
    assert mp_prev.status_code == 200, mp_prev.text
    mp_rows = mp_prev.json()['rows']
    assert len(mp_rows) == 4
    assert [r['description'] for r in mp_rows] == ['Coffee P1', 'Salary P1', 'Coffee P2', 'Salary P2']

    # Borderless text-aligned PDF exercises pdfplumber text-strategy fallback.
    bl_pdf = _make_pdf_table_bytes(borderless=True)
    bl_cols = c.post(base + '/columns', files={'file': ('borderless.pdf', bl_pdf, 'application/pdf')})
    assert bl_cols.status_code == 200, bl_cols.text
    assert bl_cols.json()['count'] == 2

    # 31-page PDF rejected with 413.
    big_pdf = _make_pdf_table_bytes(pages=31)
    assert c.post(base + '/columns', files={'file': ('big.pdf', big_pdf, 'application/pdf')}).status_code == 413

    # Exact line number on XLSX with header_row=4 -> first data row has line=5.
    xlsx = _make_xlsx_bytes()
    xp = c.post(
        base + '/preview',
        files={'file': ('bank.xlsx', xlsx, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')},
        data={'account_id': a['asset'], 'date_format': 'dmy', 'sheet': 'Transactions', 'header_row': '4'},
    )
    assert xp.status_code == 200, xp.text
    assert xp.json()['rows'][0]['line'] == 5
    assert xp.json()['rows'][1]['line'] == 6

    # Binary upload > 5 MB rejected with 413.
    oversized = b'%PDF-1.4\n' + b'0' * (5 * 1024 * 1024 + 10)
    assert c.post(base + '/columns', files={'file': ('huge.pdf', oversized, 'application/pdf')}).status_code == 413
