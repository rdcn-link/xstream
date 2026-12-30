"""First-sheet ingestion and sorted workbook export."""

from contextlib import contextmanager
import io
from types import SimpleNamespace
from zipfile import ZipFile

import pyarrow as pa


@contextmanager
def excel_rows(data, extension):
    if extension == ".xls":
        from xlrd import open_workbook

        book = open_workbook(file_contents=data, on_demand=True)
        try:
            sheet = book.sheet_by_index(0)
            if sheet.nrows * sheet.ncols > 1_000_000:
                raise ValueError("workbook exceeds one million cells")
            yield iter(sheet.get_rows()), lambda cell: cell.value
        finally:
            book.release_resources()
    else:
        from openpyxl import load_workbook

        with ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 3000 or sum(info.file_size for info in entries) > 32 * 1024 * 1024:
                raise ValueError("expanded XLSX package exceeds supported limits")
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
        try:
            sheet = book.worksheets[0]
            yield sheet.iter_rows(values_only=True), lambda cell: cell
        finally:
            book.close()


def text_cell(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def first_sheet_collection(ctx, collect):
    tables = []
    size = 0
    for item in ctx.input("source").items():
        name = item["name"].lower()
        if item["kind"] != "data" or not name.endswith((".xls", ".xlsx")):
            continue
        if len(tables) >= 32:
            raise ValueError("at most 32 Excel workbooks can be combined")
        with ctx.open_item(item, "bytes") as stream:
            data = collect(stream.bytes())
        size += len(data)
        if size > 24 * 1024 * 1024:
            raise ValueError("workbook inputs exceed 24 MiB")
        extension = ".xlsx" if name.endswith(".xlsx") else ".xls"
        with excel_rows(data, extension) as (rows, value):
            header = [text_cell(value(cell)).lower().replace(" ", "_") for cell in next(rows, [])]
            if not header or not all(header) or len(header) != len(set(header)):
                raise ValueError("each workbook requires unique, nonempty first-sheet columns")
            contents = []
            schema = pa.schema([(key, pa.string()) for key in header])
            width = len(header)
            for i, row in enumerate(rows, start=2):
                if i * width > 1_000_000:
                    raise ValueError("workbook exceeds one million cells")
                values = [text_cell(value(cell)) for cell in row[:width]]
                if any(values):
                    contents.append(dict(zip(header, values)))
            tables.append(pa.Table.from_pylist(contents, schema=schema))
    if not tables:
        raise ValueError("no matching Excel Items")
    return pa.concat_tables(tables, promote_options="default")


def write_sorted(ctx, table):
    from piflow_excel_writer import process

    read = SimpleNamespace(schema=table.schema, records=table.to_batches)
    params = {key: ctx.params[key] for key in ("header", "dataAddress")}
    process(SimpleNamespace(params=params, input=lambda name: read, bytes_output=ctx.bytes_output))
