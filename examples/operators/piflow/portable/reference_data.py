"""Parse scientific reference metadata from bounded XML or OBO documents."""

from calendar import month_abbr, month_name
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from datetime import date
from io import StringIO
import json
import re
from urllib.parse import unquote
from xml.etree import ElementTree

import pyarrow as pa


def text(node, path):
    element = node.find(path)
    return None if element is None else "".join(element.itertext()).strip() or None


def attribute(node, path, name):
    element = node.find(path)
    return None if element is None else element.get(name)


def source_xml(node):
    return ElementTree.tostring(node, encoding="unicode").strip()


MONTHS = {
    label.lower(): index
    for labels in (month_abbr, month_name)
    for index, label in enumerate(labels)
    if index
}


def normalized_date(node, path):
    year = text(node, path + "/Year")
    month = text(node, path + "/Month")
    day = text(node, path + "/Day")
    if month and not month.isdigit():
        month = MONTHS.get(month.lower())
    try:
        return date(int(year), int(month), int(day)).isoformat()
    except (TypeError, ValueError):
        return None

def iso_day(value):
    if not value:
        return None
    try:
        return date.fromisoformat(value.split("T", 1)[0]).isoformat()
    except ValueError:
        return None


def medline_article(citation):
    article = "Article/"
    publication = article + "Journal/JournalIssue/PubDate"
    year = text(citation, publication + "/Year")
    return {
        "pmid": text(citation, "PMID"),
        "title": text(citation, article + "ArticleTitle"),
        "created_date": normalized_date(citation, "DateCreated"),
        "completed_date": normalized_date(citation, "DateCompleted"),
        "revised_date": normalized_date(citation, "DateRevised"),
        "publication_year": int(year) if year and re.fullmatch(r"[0-9]{4}", year) else None,
        "publication_date": normalized_date(citation, publication),
        "article_date": normalized_date(citation, article + "ArticleDate"),
        "source_xml": source_xml(citation),
    }


def bio_project(package):
    prefix = "Project/Project/"
    description = prefix + "ProjectDescr/"
    return {
        "accession": attribute(package, prefix + "ProjectID/ArchiveID", "accession"),
        "title": text(package, description + "Title"),
        "description": text(package, description + "Description"),
        "release_date": iso_day(text(package, description + "ProjectReleaseDate")),
        "source_xml": source_xml(package),
    }


def bio_sample(sample):
    return {
        "accession": sample.get("accession"),
        "title": text(sample, "Description/Title"),
        "submission_date": iso_day(sample.get("submission_date")),
        "publication_date": iso_day(sample.get("publication_date")),
        "source_xml": source_xml(sample),
    }


def go_stanzas(data):
    stanza, fields = None, defaultdict(list)
    for raw in data.decode("utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("!"):
            continue
        if line.startswith("[") and line.endswith("]"):
            if stanza is not None:
                yield go_row(stanza, fields)
            stanza, fields = line[1:-1], defaultdict(list)
        elif stanza is not None:
            tag, sep, value = line.partition(":")
            if not sep or not tag.strip() or not value.strip():
                raise ValueError("OBO stanza fields must use tag: value")
            fields[tag.strip()].append(value.strip())
    if stanza is not None:
        yield go_row(stanza, fields)


def go_row(stanza, fields):
    identifiers = fields.get("id", [])
    if len(identifiers) != 1:
        raise ValueError("Each OBO stanza must contain one id")
    return {
        "stanza_name": stanza,
        "id": identifiers[0].split(" !", 1)[0],
        "name": next(iter(fields.get("name", ())), None),
        "namespace": next(iter(fields.get("namespace", ())), None),
        "fields_json": json.dumps(fields, ensure_ascii=False, separators=(",", ":")),
    }


def string_schema(*names):
    return pa.schema([(name, pa.string()) for name in names])


GENE_FIELDS = (
    "tax_id", "gene_id", "symbol", "locus_tag", "synonyms", "dbxrefs", "chromosome", "map_location",
    "description", "type_of_gene", "symbol_from_nomenclature_authority", "full_name_from_nomenclature_authority",
    "nomenclature_status", "other_designations", "modification_date", "feature_type",
)


def gene_rows(data):
    for index, line in enumerate(data.decode("utf-8-sig").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) not in (15, 16):
            raise ValueError(f"gene_info line {index} must have 15 or 16 tab-separated fields")
        row = {key: None if value == "-" else value for key, value in zip(GENE_FIELDS, fields)}
        row["tax_id"], row["gene_id"] = int(fields[0]), int(fields[1])
        if not re.fullmatch(r"[0-9]{8}", fields[14]):
            raise ValueError(f"gene_info line {index} requires a YYYYMMDD modification date")
        day = fields[14]
        row["modification_date"] = date.fromisoformat(f"{day[:4]}-{day[4:6]}-{day[6:]}").isoformat()
        yield row


def gff_attributes(raw):
    fields = defaultdict(list)
    if raw == ".":
        return fields
    for field in raw.rstrip(";").split(";"):
        key, separator, value = field.partition("=")
        if not separator or not key or not value:
            raise ValueError("GFF3 attributes must use key=value")
        fields[unquote(key, errors="strict")].extend(unquote(item, errors="strict") for item in value.split(","))
    return fields


def gff_rows(data):
    for index, line in enumerate(data.decode("utf-8-sig").splitlines(), 1):
        if line == "##FASTA":
            return
        if not line.strip() or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) != 9:
            raise ValueError(f"GFF3 line {index} must have nine tab-separated fields")
        seq, source, feature, start, end, score, strand, phase, attributes = fields
        start, end = int(start), int(end)
        if start < 1 or end < start or strand not in ("+", "-", ".", "?") or phase not in ("0", "1", "2", "."):
            raise ValueError(f"GFF3 line {index} contains invalid coordinates, strand or phase")
        if score != ".":
            try:
                if not Decimal(score).is_finite():
                    raise ValueError(f"GFF3 line {index} requires a finite score")
            except InvalidOperation as exc:
                raise ValueError(f"GFF3 line {index} contains an invalid score") from exc
        yield {"reference_sequence": unquote(seq, errors="strict"), "source": None if source == "." else source,
               "type": feature, "start_position": start, "end_position": end, "score": None if score == "." else score,
               "strand": strand, "phase": None if phase == "." else int(phase),
               "attributes_json": json.dumps(gff_attributes(attributes), ensure_ascii=False, separators=(",", ":"))}


def interpro_entry(entry):
    return {"id": entry.get("id"), "type": entry.get("type"), "name": text(entry, "name"),
            "abstract": text(entry, "abstract"), "source_xml": source_xml(entry)}


def pathway_rows(data):
    sections, key = defaultdict(list), None
    for index, line in enumerate(data.decode("utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        if line.strip() == "///":
            entries = sections.get("ENTRY", [])
            if len(entries) != 1:
                raise ValueError(f"KEGG PATHWAY record ending on line {index} requires one ENTRY")
            yield {"entry": entries[0].split()[0], "name": "\n".join(sections.get("NAME", ())) or None,
                   "description": "\n".join(sections.get("DESCRIPTION", ())) or None,
                   "fields_json": json.dumps(sections, ensure_ascii=False, separators=(",", ":"))}
            sections, key = defaultdict(list), None
            continue
        heading, value = line[:12].strip(), line[12:].strip()
        if heading:
            key = heading
        if key is None or not value:
            raise ValueError(f"KEGG PATHWAY line {index} requires a section and a value")
        sections[key].append(value)
    if sections:
        raise ValueError("KEGG PATHWAY record is missing its /// terminator")


def dump_rows(data, label, width):
    for index, line in enumerate(data.decode("utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        fields = line.removesuffix("\t|").split("\t|\t")
        if not line.endswith("\t|") or len(fields) < width:
            raise ValueError(f"{label} line {index} requires at least {width} tab-pipe separated fields")
        yield fields


def taxonomy_rows(nodes, names, division, gencode):
    tax_names = defaultdict(list)
    for identifier, name, unique, category, *_ in dump_rows(names, "names.dmp", 4):
        tax_names[int(identifier)].append({"name": name, "unique_name": unique or None, "class": category})

    division_by_id = {
        int(identifier): {"code": code, "name": name}
        for identifier, code, name, *_ in dump_rows(division, "division.dmp", 3)
    }
    code_by_id = {int(fields[0]): fields[2] for fields in dump_rows(gencode, "gencode.dmp", 5)}
    for fields in dump_rows(nodes, "nodes.dmp", 9):
        identifier, parent, rank, embl, division, _, code, _, mitochondrial = fields[:9]
        tax_id, division_id, code_id = int(identifier), int(division), int(code)
        if tax_id in tax_names and division_id in division_by_id and code_id in code_by_id:
            yield {"tax_id": tax_id, "parent_tax_id": int(parent), "rank": rank, "embl_code": embl or None,
                   "division_id": division_id, "genetic_code_id": code_id, "mitochondrial_genetic_code_id": int(mitochondrial),
                   "names": tax_names[tax_id], "division_name": division_by_id[division_id]["name"],
                   "division_code": division_by_id[division_id]["code"], "genetic_code_name": code_by_id[code_id]}


def pdb_rows(data):
    groups = defaultdict(list)
    header_lines = data.decode("ascii").splitlines()
    coordinate_records = {"ATOM", "HETATM", "ANISOU", "MODEL", "ENDMDL", "TER", "CONECT", "END"}
    for line in header_lines:
        record = line[:6].strip()
        if record and record not in coordinate_records:
            groups[record].append(line[6:].rstrip())
    headers = groups.get("HEADER", [])
    if len(headers) != 1 or len(headers[0]) < 60:
        raise ValueError("Expected one fixed-width PDB HEADER with a deposition date and identifier")
    header = headers[0]
    raw_date = header[44:53].strip()
    day, month, year = raw_date.split("-")
    year = int(year)
    deposited = date(year + (1900 if year >= 70 else 2000), MONTHS[month.lower()], int(day)).isoformat()
    title = " ".join(value[4:].strip() for value in groups.get("TITLE", ())) or None
    techniques = " ".join(value[4:].strip() for value in groups.get("EXPDTA", ()))
    yield {"id": header[56:60].strip(), "classification": header[4:44].strip(), "deposition_date": deposited,
           "title": title, "techniques": [value.strip() for value in techniques.split(";") if value.strip()],
           "header_records_json": json.dumps(groups, ensure_ascii=False, separators=(",", ":"))}


def pfam_rows(data):
    lines = []
    annotations = None
    for line in data.decode("utf-8-sig").splitlines():
        if not line.strip():
            if annotations is not None:
                lines.append(line)
            continue
        if annotations is None:
            if line != "# STOCKHOLM 1.0":
                raise ValueError("Pfam alignment requires a Stockholm 1.0 header")
            annotations, lines = defaultdict(list), [line]
            continue
        lines.append(line)
        if line == "//":
            if len(annotations.get("AC", [])) != 1 or len(annotations.get("ID", [])) != 1:
                raise ValueError("Pfam alignment requires one AC and one ID annotation")
            yield {"accession": annotations["AC"][0], "identification": annotations["ID"][0],
                   "definition": "\n".join(annotations.get("DE", [])) or None,
                   "annotations_json": json.dumps(annotations, ensure_ascii=False, separators=(",", ":")),
                   "stockholm": "\n".join(lines) + "\n"}
            annotations, lines = None, []
        elif line.startswith("#=GF "):
            parts = line.split(maxsplit=2)
            if len(parts) != 3:
                raise ValueError("Pfam global annotations require a tag and value")
            annotations[parts[1]].append(parts[2])
    if annotations is not None:
        raise ValueError("Pfam alignment is missing its // terminator")


SEQUENCE_FORMATS = {"embl_data": ("embl", "ID   "), "genbank_data": ("genbank", "LOCUS "),
                    "swissprot_data": ("swiss", "ID   ")}
SEQUENCE_SCHEMA = pa.schema([
    ("id", pa.string()), ("name", pa.string()), ("description", pa.string()), ("organism", pa.string()),
    ("accessions", pa.list_(pa.string())), ("sequence_length", pa.int64()), ("sequence", pa.string()),
    ("features", pa.list_(pa.struct([("type", pa.string()), ("location", pa.string()), ("qualifiers_json", pa.string())]))),
    ("source_flatfile", pa.string()),
])


def flatfile_entries(data, header):
    lines = []
    for line in data.decode("utf-8-sig").splitlines(keepends=True):
        if not lines:
            if not line.strip():
                continue
            if not line.startswith(header):
                raise ValueError(f"Expected a {header.strip()} flat-file header")
        lines.append(line)
        if line.strip() == "//":
            yield "".join(lines)
            lines.clear()
    if lines:
        raise ValueError("Flat-file record is missing its // terminator")


def sequence_rows(data, operation):
    from Bio import SeqIO
    from Bio.Seq import UndefinedSequenceError

    format_name, header = SEQUENCE_FORMATS[operation]
    for source in flatfile_entries(data, header):
        record = SeqIO.read(StringIO(source), format_name)
        try:
            sequence = str(record.seq)
        except UndefinedSequenceError:
            sequence = None
        yield {"id": record.id, "name": record.name, "description": record.description,
               "organism": record.annotations.get("organism"), "accessions": record.annotations.get("accessions", []),
               "sequence_length": len(record.seq), "sequence": sequence, "features": [
                   {"type": feature.type, "location": str(feature.location) if feature.location is not None else None,
                    "qualifiers_json": json.dumps(feature.qualifiers, ensure_ascii=False, separators=(",", ":"))}
                   for feature in record.features
               ], "source_flatfile": source}


SCHEMAS = {
    "medline_data": pa.schema([
        ("pmid", pa.string()), ("title", pa.string()), ("created_date", pa.string()),
        ("completed_date", pa.string()), ("revised_date", pa.string()), ("publication_year", pa.int32()),
        ("publication_date", pa.string()), ("article_date", pa.string()), ("source_xml", pa.string()),
    ]),
    "bio_project_data": string_schema("accession", "title", "description", "release_date", "source_xml"),
    "bio_sample": string_schema("accession", "title", "submission_date", "publication_date", "source_xml"),
    "go_data": string_schema("stanza_name", "id", "name", "namespace", "fields_json"),
    "gene": pa.schema([(name, pa.int64() if name in ("tax_id", "gene_id") else pa.string()) for name in GENE_FIELDS]),
    "ensembl": pa.schema([
        ("reference_sequence", pa.string()), ("source", pa.string()), ("type", pa.string()),
        ("start_position", pa.int64()), ("end_position", pa.int64()), ("score", pa.string()),
        ("strand", pa.string()), ("phase", pa.int8()), ("attributes_json", pa.string()),
    ]),
    "interpro_data": string_schema("id", "type", "name", "abstract", "source_xml"),
    "pathway": string_schema("entry", "name", "description", "fields_json"),
    "pdb_data": pa.schema([
        ("id", pa.string()), ("classification", pa.string()), ("deposition_date", pa.string()), ("title", pa.string()),
        ("techniques", pa.list_(pa.string())), ("header_records_json", pa.string()),
    ]),
    "pfam_data": string_schema("accession", "identification", "definition", "annotations_json", "stockholm"),
    **dict.fromkeys(SEQUENCE_FORMATS, SEQUENCE_SCHEMA),
}
TAXONOMY_SCHEMA = pa.schema([
    ("tax_id", pa.int64()), ("parent_tax_id", pa.int64()), ("rank", pa.string()), ("embl_code", pa.string()),
    ("division_id", pa.int64()), ("genetic_code_id", pa.int64()), ("mitochondrial_genetic_code_id", pa.int64()),
    ("names", pa.list_(pa.struct([("name", pa.string()), ("unique_name", pa.string()), ("class", pa.string())]))),
    ("division_name", pa.string()), ("division_code", pa.string()), ("genetic_code_name", pa.string()),
])

DOCUMENTS = {
    "medline_data": ("PubmedArticleSet", "PubmedArticle", "MedlineCitation", medline_article),
    "bio_project_data": ("PackageSet", "Package", ".", bio_project),
    "bio_sample": ("BioSampleSet", "BioSample", ".", bio_sample),
    "interpro_data": ("interprodb", "interpro", ".", interpro_entry),
}
TEXT_READERS = {"go_data": go_stanzas, "gene": gene_rows, "ensembl": gff_rows, "pathway": pathway_rows,
                "pdb_data": pdb_rows, "pfam_data": pfam_rows}

# An external declaration at the start of a recognized export is skipped.
# The shared parser still rejects all remaining DTDs and never resolves external entities.
_QUOTED = rb"""(?:"[^"<>\[\]]*"|'[^'<>\[\]]*')"""
_PROLOG = re.compile(
    rb"\A((?:\xef\xbb\xbf)?(?:<\?xml\s+[^?]*\?>)?\s*)"
    rb"<!DOCTYPE\s+(PubmedArticleSet|PackageSet|BioSampleSet|interprodb)\s+"
    rb"(?:(?:PUBLIC\s+" + _QUOTED + rb"\s+" + _QUOTED + rb")|SYSTEM\s+" + _QUOTED + rb")\s*>"
)


def xml_rows(data, operation, parse_xml):
    root_name, element, child, parse_row = DOCUMENTS[operation]
    declaration = _PROLOG.match(data)
    if declaration is not None and declaration[2].decode("ascii") == root_name:
        data = declaration[1] + data[declaration.end():]
    root = parse_xml(data)
    if root.tag == element:
        records = (root,)
    elif root.tag == root_name:
        records = root.iterfind(element)
    else:
        raise ValueError("Expected " + root_name + " or " + element)
    for record in records:
        selected = record.find(child)
        if selected is None:
            raise ValueError("Missing " + child + " in " + element)
        yield parse_row(selected)


def records(data, operation, parse_xml):
    if not data.strip():
        return ()
    if operation in TEXT_READERS:
        return TEXT_READERS[operation](data)
    if operation in SEQUENCE_FORMATS:
        return sequence_rows(data, operation)
    return xml_rows(data, operation, parse_xml)
