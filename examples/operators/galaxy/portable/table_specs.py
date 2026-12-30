"""Published cases for text, tables and data format conversions."""

from pathlib import Path

from specs import Case, Spec, boolean, integer, string, table


def table_specs():
    jq = ("iuc", "tools/jq/jq.xml", "tools/jq/macros.xml")
    group = ("community", "tools/text_processing/split_file_on_column/split_file_on_column.xml")
    split = "tools/text_processing/split_file_to_collection/split_file_to_collection"
    join = "tools/text_processing/text_processing/"
    biom = "tools/biom_format/"

    def spec(name, family, op, description, scope, upstream, case, params=None, source="tsv", result="tsv",
             tags=("Tabular data",), extra_formats=None):
        return Spec(name, family, op, description, scope, upstream, tags, (case,), params or {}, result, source,
                    extra_formats=extra_formats or {})

    yield spec("jq_slurp", "tables", "jq_slurp", "Collect line-delimited JSON values into one array.",
               "Reads one JSON value per nonblank line and preserves input order. Equivalent subset of jq -s '.'.",
               jq, table('{"x":1}\n42\nnull\n', '[{"x":1},42,null]\n'), source="jsonl", result="json",
               tags=("JSON", "Data transformation"))
    yield spec("jq_to_tsv", "tables", "jq_to_tsv", "Convert arrays of JSON scalars to TSV rows.",
               "Implements jq @tsv for one scalar array per nonblank line. Escapes tabs, newlines, CR and backslashes.",
               jq, table('["a\\tb",1,null,true]\n', "a\\tb\t1\t\ttrue\n"), source="jsonl", result="tsv",
               tags=("JSON", "Tabular data"))
    yield spec("jq_raw_lines", "tables", "jq_raw_lines", "Convert text lines to JSON strings.",
               "Equivalent subset of jq -R '.'. Preserves blank rows and emits one JSON string per input row.",
               jq, table('north\n\n"ridge"\n', '"north"\n""\n"\\"ridge\\""\n'), source="txt", result="jsonl",
               tags=("JSON", "Text processing"))
    yield spec("jq_entries", "tables", "jq_entries", "Expand JSON objects or arrays into key-value entries.",
               "Implements jq to_entries on one object or array per line. Array keys are zero-based integers.",
               jq, table('{"a":4,"b":8}\n[9]\n', '[{"key":"a","value":4},{"key":"b","value":8}]\n[{"key":0,"value":9}]\n'),
               source="jsonl", result="jsonl", tags=("JSON", "Data transformation"))
    yield spec("jq_merge_objects", "tables", "jq_merge_objects", "Merge two JSON objects at the top level.",
               "One object per input. Like jq object addition, the reference value wins for a repeated key.",
               jq, table('{"a":1,"name":"north"}', '{"a":2,"name":"north","b":3}\n', reference='{"a":2,"b":3}'),
               source="json", result="json", tags=("JSON", "Merging"))

    yield spec("split_table_on_column", "tables", "split_column", "Group TSV rows by a selected column.",
               "Emits one JSON Lines object {key, rows} per group, sorted by key. Rows retain input order and optionally repeat the header.",
               group, table("site\tx\nb\t2\na\t3\nb\t4\n",
                            '{"key":"a","rows":["site\\tx","a\\t3"]}\n{"key":"b","rows":["site\\tx","b\\t2","b\\t4"]}\n'),
               {"column": integer(1, 1, 256, "One-based column used as the group key."),
                "header": boolean(True, "Repeat the first row at the start of each group.")},
               result="jsonl")
    yield spec("split_table_by_rows", "tables", "split_rows", "Group consecutive rows into fixed-size chunks.",
               "Implements batch allocation in Galaxy's split collection tool. Each chunk is a JSON Lines object {part, rows}; "
               "the final chunk may contain fewer rows.",
               ("community", split + ".xml", split + ".py"),
               table("header\na\nb\nc\n", '{"part":1,"rows":["header","a","b"]}\n{"part":2,"rows":["header","c"]}\n'),
               {"rows": integer(2, 1, 10000, "Number of data rows per part."),
                "header_lines": integer(1, 0, 100, "Number of leading lines to repeat in each part.")},
               result="jsonl")
    yield spec("multijoin_tables", "tables", "multijoin", "Outer-join three TSV streams by a common key.",
               "Requires headerless tables and unique keys within each port. Emits the key plus one value from each stream in "
               "source, reference, third order and sorts keys lexically.",
               ("community", join + "multijoin.xml", join + "multijoin", join + "macros.xml"),
               table("b\t2\na\t1\n", "a\t1\t0\t5\nb\t2\t3\t0\nc\t0\t4\t0\n",
                     reference="b\t3\nc\t4\n", third="a\t5\n"),
               {"key_column": integer(1, 1, 256, "One-based key column in each table."),
                "value_column": integer(2, 1, 256, "One-based value column in each table."),
                "fill": string("0", "Literal replacement for missing values.")}, tags=("Tabular data", "Joining"))

    source = ('{"format":"Biological Observation Matrix 1.0.0","matrix_type":"sparse","matrix_element_type":"int",'
              '"shape":[2,2],"rows":[{"id":"a","metadata":null},{"id":"b","metadata":{"kind":"rock"}}],'
              '"columns":[{"id":"s1","metadata":null},{"id":"s2","metadata":null}],"data":[[0,0,2],[1,1,4]]}')
    axis = {"axis": string("sample", "Axis used for the calculation.", ("sample", "observation"))}
    normalize = ("iuc", biom + "biom_normalize_table.xml", biom + "macros.xml")
    scope = "Supports BIOM 1.0 JSON with dense or sparse matrices up to 256 observations × 256 samples. "
    yield spec("biom_relative_abundance", "biom", "relative", "Normalize BIOM counts to relative abundance.",
               scope + "Divides by each selected axis total and keeps all-zero slices at zero.", normalize,
               table(source, source.replace('"int"', '"float"').replace('[[0,0,2],[1,1,4]]', '[[0,0,1.0],[1,1,1.0]]') + "\n"),
               axis, "biom", "biom", ("Tabular data", "Statistics"))
    yield spec("biom_presence_absence", "biom", "presence", "Convert BIOM counts to a presence-absence matrix.",
               scope + "Positive entries become one and zero entries stay zero. Axis metadata and sparse/dense representation are preserved.",
               normalize, table(source, source.replace('[[0,0,2],[1,1,4]]', '[[0,0,1],[1,1,1]]') + "\n"),
               {}, "biom", "biom", ("Tabular data", "Data transformation"))
    yield spec("biom_subset", "biom", "subset", "Retain BIOM observations or samples by identifier.",
               scope + "The reference is a newline-delimited allowlist. Original axis order and metadata are preserved.",
               ("iuc", biom + "biom_subset_table.xml", biom + "macros.xml"),
               table(source, source.replace('[2,2]', '[2,1]').replace('{"id":"s1","metadata":null},', '')
                     .replace('[[0,0,2],[1,1,4]]', '[[1,0,4]]') + "\n", reference="s2\n"),
               axis, "biom", "biom", ("Tabular data", "Filtering"), {"reference": "txt"})
    yield spec("biom_summarize", "biom", "summarize", "Summarize counts along a BIOM axis.",
               scope + "Reports one TSV count per sample or observation. The count is the sum or number of nonzero entries.",
               ("iuc", biom + "biom_summarize_table.xml", biom + "macros.xml"),
               table(source, "id\tcount\ns1\t2\ns2\t4\n"),
               {**axis, "qualitative": boolean(False, "Count nonzero entries instead of summing.")},
               "biom", "tsv", ("Tabular data", "Statistics"))

    graph_text = {
        "graphml": '<graphml xmlns="http://graphml.graphdrawing.org/xmlns"><graph edgedefault="directed">'
                   '<node id="north" /><node id="south" /><edge source="north" target="south" /></graph></graphml>\n',
        "json": '{"directed":true,"multigraph":false,"graph":{},"nodes":[{"id":"north"},{"id":"south"}],'
                '"links":[{"source":"north","target":"south"}]}\n',
        "pajek": '*Vertices 2\n1 "north"\n2 "south"\n*Arcs\n1 2\n',
    }
    graph_source = "tools/graph_converter/convert_graph"
    suffix = {"graphml": "graphml", "json": "json", "pajek": "net"}
    labels = {"graphml": "GraphML", "json": "node-link JSON", "pajek": "Pajek"}
    for source_type, target in (("graphml", "json"), ("json", "graphml"), ("pajek", "json"), ("json", "pajek")):
        op = source_type + "_to_" + target
        yield spec(op, "graphs", op, f"Convert {labels[source_type]} to {labels[target]}.",
                   "Supports one directed or undirected simple unweighted graph with up to 4,096 vertices and 25,000 edges. "
                   "Preserves vertex identifiers, edge direction and order.",
                   ("community", graph_source + ".xml", graph_source + ".py"),
                   table(graph_text[source_type], graph_text[target]), source=suffix[source_type], result=suffix[target],
                   tags=("Data conversion", "Data transformation"))

    path = "tools/beacon2/"
    fixture = Path(__file__).resolve().parent / "fixtures/literal-cells.xlsx"
    yield spec("csv_to_xlsx", "tables", "xlsx", "Convert a CSV stream to one XLSX worksheet.",
               "Adapts the single-file subset of the Galaxy Beacon CSV-to-XLSX wrapper. Writes one Data sheet with up to "
               "25,000 cells; keeps all values, including leading equals signs, as literal text.",
               ("iuc", path + "csv2xlsx.xml", path + "macros.xml"),
               Case({"source": b'city,note\nXi An,"  =a,b  "\n'}, fixture.read_bytes()),
               source="csv", result="xlsx", tags=("CSV", "Data conversion"))
