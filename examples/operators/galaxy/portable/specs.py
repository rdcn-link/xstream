"""Operators, pinned upstream wrappers, schemas and independent golden fixtures."""

from dataclasses import dataclass, field


def integer(default, minimum, maximum, description):
    return dict(type="integer", default=default, minimum=minimum, maximum=maximum, description=description)


def number(default, minimum, maximum, description):
    return dict(type="number", default=default, minimum=minimum, maximum=maximum, description=description)


def boolean(default, description):
    return dict(type="boolean", default=default, description=description)


def string(default, description, choices=None, max_length=64):
    entry = dict(type="string", default=default, description=description, maxLength=max_length)
    if choices is not None:
        entry["enum"] = list(choices)
    return entry


@dataclass
class Case:
    inputs: dict
    expected: bytes
    params: dict = field(default_factory=dict)


@dataclass
class Spec:
    name: str
    family: str
    operation: str
    description: str
    scope: str
    upstream: tuple
    tags: tuple
    cases: tuple
    params: dict = field(default_factory=dict)
    output_format: str = "tsv"
    input_format: str = "tsv"
    extra_formats: dict = field(default_factory=dict)
    runtime: str = "python-arrow@2.0"

    def port_format(self, name):
        return self.extra_formats.get(name, self.input_format)

    @property
    def ports(self):
        return tuple(sorted(self.cases[0].inputs))

    @property
    def operator(self):
        return "galaxy_" + self.name


def table(source, output, params=None, **extra):
    return Case(
        {port: data.encode() for port, data in dict(source=source, **extra).items()},
        output.encode(),
        params or {},
    )


def datamash_specs():
    operations = {
        "count": ("Count table values", "4"),
        "sum": ("Sum numeric table values", "10"),
        "min": ("Find the minimum numeric value", "1"),
        "max": ("Find the maximum numeric value", "4"),
        "absmin": ("Find the value closest to zero", "1"),
        "absmax": ("Find the value farthest from zero", "4"),
        "mean": ("Calculate the arithmetic mean", "2.5"),
        "pstdev": ("Calculate population standard deviation", "1.11803398875"),
        "sstdev": ("Calculate sample standard deviation", "1.29099444874"),
        "median": ("Calculate the median", "2.5"),
        "q1": ("Calculate the first quartile", "1.75"),
        "q3": ("Calculate the third quartile", "3.25"),
        "iqr": ("Calculate the interquartile range", "1.5"),
        "mad": ("Calculate the scaled median absolute deviation", "1.4826"),
        "pvar": ("Calculate population variance", "1.25"),
        "svar": ("Calculate sample variance", "1.66666666667"),
        "sskew": ("Calculate corrected sample skewness", "0"),
        "pskew": ("Calculate population skewness", "0"),
        "skurt": ("Calculate corrected sample excess kurtosis", "-1.2"),
        "pkurt": ("Calculate population excess kurtosis", "-1.36"),
        "mode": ("Find the most frequent numeric value", "1"),
        "antimode": ("Find the least frequent numeric value", "1"),
        "unique": ("Sort and collect distinct table values", "1,2,3,4"),
        "collapse": ("Collect table values in input order", "1,2,3,4"),
        "countunique": ("Count distinct table values", "4"),
    }
    params = {
        "column": integer(1, 1, 256, "One-based value column."),
        "group_column": integer(0, 0, 256, "One-based grouping column. Zero aggregates the whole input."),
        "header": boolean(False, "Read a first-row header and emit column labels."),
        "skip_missing": boolean(False, "Ignore case-insensitive NA and NaN values."),
    }
    supplementary = {
        "sum": [table("group\tamount\nb\t4\na\tNA\na\t2\n", "GroupBy(group)\tsum(amount)\na\t2\nb\t4\n",
                      {"column": 2, "group_column": 1, "header": True, "skip_missing": True})],
        "absmin": [table("-3\n-2\n4\n", "-2\n")],
        "absmax": [table("-8\n4\n", "-8\n")],
        "sstdev": [table("7\n", "NA\n")],
        "mode": [table("2\n2.0\n1\n", "2\n")],
    }
    prefix = "tools/datamash/"
    for operation, (description, expected) in operations.items():
        cases = [table("1\n2\n3\n4\n", expected + "\n"), *supplementary.get(operation, [])]
        scope = (
            "One named Datamash metric per step on a UTF-8 TSV stream. Optional grouping sorts keys "
            "lexically. Uses 12 significant digits and emits NA when a statistic is undefined. "
            "The input is limited to 4 MiB and 25,000 rows."
        )
        yield Spec(
            "datamash_" + operation, "datamash", operation, description + ".", scope,
            ("iuc", prefix + "datamash-ops.xml", prefix + "macros.xml"),
            ("Tabular data", "Statistics"), tuple(cases), params,
        )
    yield Spec(
        "datamash_reverse", "datamash", "reverse", "Reverse the fields within each table row.",
        "UTF-8 TSV. Keeps the row order and reverses the fields, including empty ones.",
        ("iuc", prefix + "datamash-reverse.xml", prefix + "macros.xml"), ("Tabular data",),
        (table("a\tb\tc\n1\t\t3\n", "c\tb\ta\n3\t\t1\n"),),
    )


def all_specs():
    from image_specs import image_specs
    from table_specs import table_specs
    from jq_specs import jq_specs
    from sql_specs import sql_specs
    from graph_exchange_specs import graph_exchange_specs
    from rolling_specs import rolling_specs
    from image_extra_specs import image_extra_specs
    specs = (*datamash_specs(), *image_specs(), *table_specs(), *jq_specs(), *sql_specs(),
             *graph_exchange_specs(), *rolling_specs(), *image_extra_specs())
    catalog = {spec.name: spec for spec in specs}
    if len(catalog) != len(specs):
        raise ValueError("duplicated operator name")
    return catalog
