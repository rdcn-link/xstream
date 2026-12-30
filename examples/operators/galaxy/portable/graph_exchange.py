"""Simple static GML, GEXF and XGMML exchange for Galaxy Graph Converter."""

from xml.etree import ElementTree as ET
import re

from contract import text
from graphs import check, encode as encode_common, graphml, node_link, pajek

GEXF = "http://www.gexf.net/1.2draft"
XGMML = "http://www.cs.rpi.edu/XGMML"
TOKEN = re.compile(r'\s+|#[^\n]*|[A-Za-z][A-Za-z_0-9]*|-?[0-9]+|"[^"\r\n]*"|\[|\]')


def gml(data):
    raw = text(data)
    tokens = []
    offset = 0
    for match in TOKEN.finditer(raw):
        if match.start() != offset:
            raise ValueError("invalid GML token")
        word = match[0]
        offset = match.end()
        if not (word[0].isspace() or word[0] == "#"):
            tokens.append(word)
        if len(tokens) > 175000:
            raise ValueError("GML graph is too large")
    if offset != len(raw) or tokens[:2] != ["graph", "["] or tokens[-1:] != ["]"]:
        raise ValueError("expected one GML graph")
    names = {}
    edges = []
    directed = False
    cursor = 2
    while cursor < len(tokens) - 1:
        kind = tokens[cursor]
        if kind == "directed" and tokens[cursor + 1] in ("0", "1") and cursor == 2:
            directed = tokens[cursor + 1] == "1"
            cursor += 2
            continue
        if kind not in {"node", "edge"} or tokens[cursor + 1] != "[":
            raise ValueError("expected a GML node or edge")
        # This subset deliberately forbids nested or attribute-bearing records.
        end = cursor + 2
        while end < len(tokens) - 1 and end - cursor <= 6 and tokens[end] not in {"[", "]"}:
            end += 1
        if tokens[end] != "]" or (end - cursor) % 2:
            raise ValueError("invalid GML record")
        record = dict(zip(tokens[cursor + 2:end:2], tokens[cursor + 3:end:2]))
        if len(record) * 2 != end - cursor - 2:
            raise ValueError("duplicate GML attributes")
        if kind == "node":
            if record.keys() not in ({"id", "label"}, {"id"}) or not re.fullmatch(r"-?[0-9]{1,16}", record["id"]):
                raise ValueError("invalid GML node")
            key = int(record["id"])
            label = record.get("label", f'"{key}"')
            if key in names or label[:1] != '"' or label[-1:] != '"':
                raise ValueError("invalid or duplicate GML label")
            names[key] = label[1:-1]
        else:
            if record.keys() != {"source", "target"} or any(not re.fullmatch(r"-?[0-9]{1,16}", v) for v in record.values()):
                raise ValueError("invalid GML edge")
            edges.append((int(record["source"]), int(record["target"])))
        cursor = end + 1
    if any(a not in names or b not in names for a, b in edges):
        raise ValueError("unknown GML edge endpoint")
    return check(directed, list(names.values()), [(names[a], names[b]) for a, b in edges])


def xml_root(data):
    raw = text(data)
    if "<!" in raw:
        raise ValueError("XML declarations defining markup are outside the graph format")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as error:
        raise ValueError("invalid graph XML") from error


def gexf(data):
    root = xml_root(data)
    tag = lambda name: "{" + GEXF + "}" + name
    if root.tag != tag("gexf") or root.get("version") != "1.2":
        raise ValueError("expected GEXF 1.2")
    graphs = [e for e in root if e.tag != tag("meta")]
    if len(graphs) != 1 or graphs[0].tag != tag("graph"):
        raise ValueError("expected one static GEXF graph")
    graph = graphs[0]
    directed = graph.get("defaultedgetype", "undirected")
    if directed not in ("directed", "undirected") or graph.get("mode", "static") != "static":
        raise ValueError("dynamic or mixed-direction GEXF graphs are unsupported")
    if sorted(e.tag for e in graph) != sorted((tag("nodes"), tag("edges"))):
        raise ValueError("expected a nodes and an edges collection in GEXF")
    nodes, edges = [], []
    for node in graph.find(tag("nodes")):
        identifier = node.get("id")
        if (node.tag != tag("node") or len(node) or identifier is None
                or node.get("label", identifier) != identifier or not node.attrib.keys() <= {"id", "label"}):
            raise ValueError("GEXF node contains unsupported attributes")
        nodes.append(identifier)
    for edge in graph.find(tag("edges")):
        if (edge.tag != tag("edge") or len(edge) or not
                {"source", "target"} <= edge.attrib.keys() <= {"id", "source", "target"}):
            raise ValueError("expected an unweighted GEXF edge")
        edges.append((edge.get("source"), edge.get("target")))
    return check(directed == "directed", nodes, edges)


def xgmml(data):
    root = xml_root(data)
    tag = lambda name: "{" + XGMML + "}" + name
    if root.tag != tag("graph") or root.get("directed", "0") not in ("0", "1"):
        raise ValueError("expected one XGMML graph")
    nodes, edges = [], []
    for element in root:
        if len(element):
            raise ValueError("expected an unweighted, attribute-free XGMML graph")
        if element.tag == tag("node") and {"id"} <= element.attrib.keys() <= {"id", "label"}:
            identifier = element.get("id")
            if element.get("label", identifier) != identifier:
                raise ValueError("XGMML node identifiers and labels must agree")
            nodes.append(identifier)
        elif element.tag == tag("edge") and {"source", "target"} <= element.attrib.keys() <= {"id", "source", "target"}:
            edges.append((element.get("source"), element.get("target")))
        else:
            raise ValueError("invalid XGMML element")
    return check(root.get("directed", "0") == "1", nodes, edges)


def encode_gml(directed, nodes, edges):
    index = {n: i for i, n in enumerate(nodes)}
    result = ["graph [\n", f"  directed {int(directed)}\n"]
    result.extend(f'  node [ id {i} label "{n}" ]\n' for n, i in index.items())
    result.extend(f"  edge [ source {index[s]} target {index[t]} ]\n" for s, t in edges)
    return ("".join(result) + "]\n").encode()


def encode_gexf(directed, nodes, edges):
    root = ET.Element("gexf", xmlns=GEXF, version="1.2")
    graph = ET.SubElement(root, "graph", defaultedgetype="directed" if directed else "undirected", mode="static")
    node_list = ET.SubElement(graph, "nodes")
    for node in nodes:
        ET.SubElement(node_list, "node", id=node, label=node)
    edge_list = ET.SubElement(graph, "edges")
    for i, (source, target) in enumerate(edges):
        ET.SubElement(edge_list, "edge", id=str(i), source=source, target=target)
    return ET.tostring(root, encoding="utf-8") + b"\n"


def encode_xgmml(directed, nodes, edges):
    root = ET.Element("graph", xmlns=XGMML, directed=str(int(directed)))
    for node in nodes:
        ET.SubElement(root, "node", id=node, label=node)
    for source, target in edges:
        ET.SubElement(root, "edge", source=source, target=target)
    return ET.tostring(root, encoding="utf-8") + b"\n"


def execute(route, inputs, params):
    source, target = route.split("_to_")
    readers = {"gml": gml, "gexf": gexf, "xgmml": xgmml, "graphml": graphml, "json": node_link, "pajek": pajek}
    writers = {"gml": encode_gml, "gexf": encode_gexf, "xgmml": encode_xgmml}
    graph = readers[source](inputs["source"])
    if target in writers:
        return writers[target](*graph)
    return encode_common(*graph, target)
