"""The simple, unweighted GraphML, Pajek and node-link JSON conversion subset."""

from xml.etree import ElementTree as ET
import re
import shlex

from contract import lines, text
from tables import json_lines, parse_json

GRAPHML = "http://graphml.graphdrawing.org/xmlns"
SAFE_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,63}")


def check(directed, nodes, edges):
    if type(directed) is not bool or len(nodes) > 4096 or len(edges) > 25000:
        raise ValueError("invalid graph or too many nodes or edges")
    if any(not isinstance(n, str) or not SAFE_ID.fullmatch(n) for n in nodes):
        raise ValueError("expected simple alphanumeric node IDs")
    known = set(nodes)
    if len(known) != len(nodes):
        raise ValueError("duplicate node")
    seen = set()
    for source, target in edges:
        if not isinstance(source, str) or not isinstance(target, str) or source not in known or target not in known:
            raise ValueError("edge endpoints must name existing nodes")
        key = (source, target) if directed else tuple(sorted((source, target)))
        if key in seen:
            raise ValueError("parallel edges are outside the simple-graph contract")
        seen.add(key)
    return directed, nodes, edges


def graphml(data):
    decoded = text(data)
    if "<!" in decoded:
        raise ValueError("GraphML markup declarations are unsupported")
    try:
        root = ET.fromstring(decoded)
    except ET.ParseError as error:
        raise ValueError("invalid GraphML") from error
    qualify = lambda tag: "{" + GRAPHML + "}" + tag
    if root.tag != qualify("graphml") or len(root) != 1 or root[0].tag != qualify("graph"):
        raise ValueError("expected one GraphML graph without attributes")
    graph = root[0]
    direction = graph.get("edgedefault")
    if direction not in {"directed", "undirected"}:
        raise ValueError("invalid default edge direction")
    nodes, edges = [], []
    for item in graph:
        if item.tag == qualify("node") and not len(item) and set(item.attrib) == {"id"}:
            nodes.append(item.get("id"))
        elif item.tag == qualify("edge") and not len(item) and {"source", "target"} <= item.attrib.keys() <= {"source", "target", "id"}:
            edges.append((item.get("source"), item.get("target")))
        else:
            raise ValueError("GraphML only supports simple nodes and edges")
    return check(direction == "directed", nodes, edges)


def node_link(data):
    graph = parse_json(text(data))
    if (not isinstance(graph, dict) or graph.keys() != {"directed", "multigraph", "graph", "nodes", "links"}
            or graph["multigraph"] is not False or graph["graph"] != {}):
        raise ValueError("expected a simple node-link graph")
    nodes, edges = graph.get("nodes"), graph.get("links")
    if not isinstance(nodes, list) or any(not isinstance(n, dict) or n.keys() != {"id"} for n in nodes):
        raise ValueError("invalid graph nodes")
    if not isinstance(edges, list) or any(not isinstance(e, dict) or e.keys() != {"source", "target"} for e in edges):
        raise ValueError("invalid graph links")
    return check(graph.get("directed"), [n["id"] for n in nodes], [(e["source"], e["target"]) for e in edges])


def pajek(data):
    rows = [row for row in lines(data) if row.strip()]
    if not rows or not re.fullmatch(r"\*Vertices [0-9]{1,4}", rows[0], re.IGNORECASE):
        raise ValueError("expected a Pajek vertices header")
    count = int(rows[0].split()[1])
    if count > 4096 or len(rows) < count + 2:
        raise ValueError("Pajek vertex count mismatch")
    nodes = []
    for index, row in enumerate(rows[1:count + 1], 1):
        fields = shlex.split(row)
        if len(fields) != 2 or fields[0] != str(index):
            raise ValueError("expected consecutive Pajek indices and node names")
        nodes.append(fields[1])
    direction = rows[count + 1].strip().lower()
    if direction not in {"*arcs", "*edges"}:
        raise ValueError("expected Pajek arcs or edges")
    edges = []
    for row in rows[count + 2:]:
        indices = row.split()
        if len(indices) != 2 or any(not re.fullmatch(r"[1-9][0-9]{0,3}", s) or int(s) > count for s in indices):
            raise ValueError("invalid Pajek edge")
        edges.append(tuple(nodes[int(s) - 1] for s in indices))
    return check(direction == "*arcs", nodes, edges)


def execute(operation, inputs, params):
    source, target = operation.split("_to_")
    directed, nodes, edges = {"graphml": graphml, "json": node_link, "pajek": pajek}[source](inputs["source"])
    return encode(directed, nodes, edges, target)


def encode(directed, nodes, edges, target):
    if target == "json":
        return json_lines([dict(directed=directed, multigraph=False, graph={},
                                nodes=[{"id": n} for n in nodes], links=[{"source": s, "target": t} for s, t in edges])])
    if target == "graphml":
        root = ET.Element("graphml", xmlns=GRAPHML)
        graph = ET.SubElement(root, "graph", edgedefault="directed" if directed else "undirected")
        for node in nodes:
            ET.SubElement(graph, "node", id=node)
        for source, target in edges:
            ET.SubElement(graph, "edge", source=source, target=target)
        return ET.tostring(root, encoding="utf-8") + b"\n"
    positions = {name: index for index, name in enumerate(nodes, 1)}
    labels = [f'{index} "{name}"\n' for name, index in positions.items()]
    edge_lines = [f"{positions[source]} {positions[target]}\n" for source, target in edges]
    return ("".join([f"*Vertices {len(nodes)}\n", *labels, "*Arcs\n" if directed else "*Edges\n", *edge_lines])).encode()
