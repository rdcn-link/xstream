"""Read RDF triples as entity and relationship streams."""

import pyarrow as pa

TEXT = pa.string()
ATTRIBUTE = pa.struct([("predicate", TEXT), ("value", TEXT), ("language", TEXT), ("datatype", TEXT)])
ENTITY = pa.schema([("id", TEXT), ("labels", pa.list_(TEXT)), ("properties", pa.list_(ATTRIBUTE))])
RELATION = pa.schema([("source", TEXT), ("predicate", TEXT), ("target", TEXT)])


def parse_rdf(data, syntax):
    from rdflib import BNode, Graph, Literal, RDF

    if syntax not in {"nt", "turtle"}:
        raise ValueError("syntax must be nt or turtle")
    graph = Graph()
    graph.parse(data=data.decode("utf-8"), format=syntax, publicID="urn:piflow:input")
    if len(graph) > 100_000:
        raise ValueError("RDF graph exceeds 100,000 triples")

    def resource(term):
        return "_:" + str(term) if isinstance(term, BNode) else str(term)

    entities = {}
    relations = []
    for a, predicate, b in sorted(graph, key=lambda row: [part.n3() for part in row]):
        origin = resource(a)
        entity = entities.setdefault(origin, dict(id=origin, labels=[], properties=[]))
        if isinstance(b, Literal):
            entity["properties"].append(dict(predicate=str(predicate), value=str(b),
                                             language=b.language, datatype=str(b.datatype) if b.datatype else None))
        elif predicate == RDF.type:
            entity["labels"].append(resource(b))
        else:
            target = resource(b)
            entities.setdefault(target, dict(id=target, labels=[], properties=[]))
            relations.append(dict(source=origin, predicate=str(predicate), target=target))
    return {"entityOut": pa.Table.from_pylist([entities[name] for name in sorted(entities)], schema=ENTITY),
            "relationshipOut": pa.Table.from_pylist(relations, schema=RELATION)}
