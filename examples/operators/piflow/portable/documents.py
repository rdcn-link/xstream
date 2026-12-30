"""Portable versions of PiFlow's document and archive transforms."""

import gzip
from html.parser import HTMLParser
import io
import re
import zipfile

import pyarrow as pa

RECORDS_TEXT = pa.schema([("text", pa.string())])
ARCHIVE_LIMIT = 32 * 1024 * 1024


class HtmlText(HTMLParser):
    blocks = {"article", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "p", "section", "td", "th"}
    excluded = {"head", "script", "style", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.lines = []
        self.buffer = []

    def handle_starttag(self, tag, attrs):
        if tag in self.excluded:
            self.hidden.append(tag)
        elif not self.hidden and (tag in self.blocks or tag == "br"):
            self.flush()

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
        elif tag in self.blocks:
            self.flush()

    def handle_data(self, data):
        if not self.hidden:
            self.buffer.append(data)

    def flush(self):
        text = " ".join("".join(self.buffer).split())
        if text:
            self.lines.append({"text": text})
        self.buffer.clear()


def html_text(data):
    parser = HtmlText()
    parser.feed(data.decode("utf-8-sig"))
    parser.close()
    parser.flush()
    return pa.Table.from_pylist(parser.lines, schema=RECORDS_TEXT)


def office_text(data, operation, parse):
    with zipfile.ZipFile(io.BytesIO(data)) as source:
        entries = source.infolist()
        if len(entries) > 5000:
            raise ValueError("Office package contains more than 5,000 entries")
        if operation == "docx_parser":
            parts = [entry for entry in entries if entry.filename == "word/document.xml"]
            ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        else:
            pattern = re.compile(r"ppt/slides/slide([1-9][0-9]{0,5})\.xml")
            parts = [entry for entry in entries if pattern.fullmatch(entry.filename)]
            parts.sort(key=lambda entry: int(pattern.fullmatch(entry.filename)[1]))
            ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
        if not parts or len({entry.filename for entry in parts}) != len(parts):
            raise ValueError("Office package must have unique matching document parts")
        if sum(entry.file_size for entry in parts) > ARCHIVE_LIMIT:
            raise ValueError("expanded document parts exceed 32 MiB")
        rows = []
        for index, entry in enumerate(parts, start=1):
            root = parse(source.read(entry))
            for paragraph in root.iter(ns + "p"):
                text = "".join(node.text or "" for node in paragraph.iter(ns + "t"))
                if text:
                    row = {"text": text}
                    if operation == "pptx_parser":
                        row["slide"] = index
                    rows.append(row)
    schema = RECORDS_TEXT if operation == "docx_parser" else RECORDS_TEXT.append(pa.field("slide", pa.int64()))
    return pa.Table.from_pylist(rows, schema=schema)


def json_field(data, path, parse):
    table = parse(data)
    fields = path.split(".")
    if any(not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_-]*", field) for field in fields):
        raise ValueError("tag must be a dot-separated JSON field path")

    def field_value(row):
        for field in fields:
            if not isinstance(row, dict):
                return None
            row = row.get(field)
        return row

    return pa.table({fields[-1]: [field_value(row) for row in table.to_pylist()]})


def tag_path(root, path):
    tags = path.strip("/").split("/")
    if len(tags) > 32 or any(not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.-]*", tag) for tag in tags):
        raise ValueError("XML path must contain at most 32 plain element names")
    if tags[0] != root.tag:
        raise ValueError("XML path must begin with the root tag")
    return root.findall("/".join(tags[1:])) if len(tags) > 1 else [root]


def flatten_xml(root, params):
    parent = tag_path(root, params["tagPath"].replace(",", "/"))
    if len(parent) != 1:
        raise ValueError("tagPath must select one parent element")
    group = params["openTag"]
    fields = [part.strip() for part in params["returnField"].split(",") if part.strip()]
    target = parent[0]
    shared = {node.tag: "".join(node.itertext()) for node in target if node.tag != group}
    if fields:
        shared = {key: shared.get(key) for key in fields}
    if not group:
        children = [shared]
    else:
        containers = [node for node in target if node.tag == group]
        children = [
            {**shared, **{f"{group}_{element.tag}": "".join(element.itertext()) for element in row}}
            for container in containers for row in container
        ]
    names = dict.fromkeys(key for row in children for key in row)
    return pa.table({key: pa.array([row.get(key) for row in children], type=pa.string()) for key in names})


def xml_value(value, path, parse):
    if value is None:
        return None
    return "".join("".join(element.itertext()) for element in tag_path(parse(value), path))


def decompress(data):
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as source:
        count = 0
        while chunk := source.read(64 * 1024):
            count += len(chunk)
            if count > ARCHIVE_LIMIT:
                raise ValueError("expanded gzip stream exceeds 32 MiB")
            yield chunk


def pdf_text(data, schema):
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data), strict=True)
    if reader.is_encrypted or len(reader.pages) > 100:
        raise ValueError("PDF input must be unencrypted and at most 100 pages")
    texts = []
    for number, page in enumerate(reader.pages, start=1):
        stream = page.get_contents()
        if stream is not None and len(stream.get_data()) > 2 * 1024 * 1024:
            raise ValueError("decoded PDF page content exceeds 2 MiB")
        texts.append({"page": number, "text": page.extract_text().strip()})
    return pa.Table.from_pylist(texts, schema=schema)
