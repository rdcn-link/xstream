"""A golden graph expressed in six upstream Galaxy Graph Converter formats."""

from specs import Spec, table

VALUES = {
    "gml": 'graph [\n  directed 1\n  node [ id 0 label "north" ]\n  node [ id 1 label "south" ]\n'
           '  edge [ source 0 target 1 ]\n]\n',
    "gexf": '<gexf xmlns="http://www.gexf.net/1.2draft" version="1.2"><graph defaultedgetype="directed" mode="static">'
            '<nodes><node id="north" label="north" /><node id="south" label="south" /></nodes>'
            '<edges><edge id="0" source="north" target="south" /></edges></graph></gexf>\n',
    "xgmml": '<graph xmlns="http://www.cs.rpi.edu/XGMML" directed="1"><node id="north" label="north" />'
             '<node id="south" label="south" /><edge source="north" target="south" /></graph>\n',
    "graphml": '<graphml xmlns="http://graphml.graphdrawing.org/xmlns"><graph edgedefault="directed">'
               '<node id="north" /><node id="south" /><edge source="north" target="south" /></graph></graphml>\n',
    "json": '{"directed":true,"multigraph":false,"graph":{},"nodes":[{"id":"north"},{"id":"south"}],'
            '"links":[{"source":"north","target":"south"}]}\n',
    "pajek": '*Vertices 2\n1 "north"\n2 "south"\n*Arcs\n1 2\n',
}
LABELS = {"gml": "GML", "gexf": "GEXF", "xgmml": "XGMML", "graphml": "GraphML",
          "json": "node-link JSON", "pajek": "Pajek"}
TOOL = "tools/graph_converter/"
UPSTREAM = ("community", TOOL + "convert_graph.xml", TOOL + "convert_graph.py", TOOL + "xgmml_networkx.py")


def graph_exchange_specs():
    original = {("graphml", "json"), ("json", "graphml"), ("pajek", "json"), ("json", "pajek")}
    for source, example in VALUES.items():
        for target, expected in VALUES.items():
            if source == target or (source, target) in original:
                continue
            name = f"{source}_to_{target}"
            scope = ("Supports one static simple unweighted graph; preserves vertex identifiers, vertex order and edge direction. "
                     "Vertex identifiers use ASCII letters, numbers and selected punctuation. "
                     "Supports up to 4,096 vertices and 25,000 edges; GEXF uses version 1.2 and XGMML uses its standard XML namespace.")
            yield Spec(name, "graph_exchange", name, f"Convert {LABELS[source]} to {LABELS[target]}.",
                       scope, UPSTREAM, ("Data conversion", "Data transformation"), (table(example, expected),),
                       output_format="net" if target == "pajek" else target,
                       input_format="net" if source == "pajek" else source)
