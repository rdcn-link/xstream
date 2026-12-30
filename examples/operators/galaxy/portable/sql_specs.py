"""Fixed query plans as reusable steps with named table inputs."""

from specs import Spec, boolean, integer, number, string, table

BASE = "b\t4\t1\na\t1\t8\nb\t2\t3\na\t3\t4\nc\t5\t2\n"
UPSTREAM_BASE = "tools/query_tabular/"
UPSTREAM = ("iuc", UPSTREAM_BASE + "query_tabular.xml", UPSTREAM_BASE + "query_tabular.py",
            UPSTREAM_BASE + "load_db.py", UPSTREAM_BASE + "query_db.py",
            UPSTREAM_BASE + "macros.xml", UPSTREAM_BASE + "LICENSE")


def sql_specs():
    columns = {
        "key_column": integer(1, 1, 256, "One-based key column of each TSV input."),
        "value_column": integer(2, 1, 256, "One-based primary numeric column."),
        "second_column": integer(0, 0, 256, "One-based optional secondary numeric column; zero supplies NULL."),
        "header": boolean(False, "Skip the first row of each TSV input."),
    }

    def op(name, description, query, expected, *, props=None, actual=None, source=BASE, reference=None, two=False):
        extra = {"reference": reference} if reference is not None else {}
        options = {**columns, **(props or {})}
        defaults = dict(actual or {})
        if two:
            options["second_column"] = integer(3, 1, 256, "One-based secondary numeric column.")
        scope = (
            "Runs a fixed SQLite query over bounded headerless TSV inputs. The key column is text; "
            "selected value columns contain finite numbers or NA. A header row labels the result. "
            "The header parameter can skip an input header. Named columns are projected in the documented order."
        )
        return Spec("sql_" + name, "sql_views", query, description, scope, UPSTREAM,
                    ("SQL", "Tabular data"), (table(source, expected, defaults, **extra),), options)

    yield op("distinct_keys", "List each distinct key in lexical order.",
             "SELECT DISTINCT k AS key FROM source ORDER BY k", "key\na\nb\nc\n")
    yield op("duplicate_keys", "List the keys that appear more than once.",
             "SELECT k AS key,count(*) AS copies FROM source GROUP BY k HAVING count(*)>1 ORDER BY k",
             "key\tcopies\na\t2\nb\t2\n")
    yield op("singleton_keys", "Return rows whose key appears exactly once.",
             "SELECT k AS key,v AS value FROM source GROUP BY k HAVING count(*)=1 ORDER BY k",
             "key\tvalue\nc\t5\n")
    yield op("first_per_key", "Keep the first observed value of each key.",
             "SELECT s.k AS key,s.v AS value FROM source s JOIN (SELECT min(i) i FROM source GROUP BY k) p USING(i) ORDER BY s.k",
             "key\tvalue\na\t1\nb\t4\nc\t5\n")
    yield op("last_per_key", "Keep the last observed value of each key.",
             "SELECT s.k AS key,s.v AS value FROM source s JOIN (SELECT max(i) i FROM source GROUP BY k) p USING(i) ORDER BY s.k",
             "key\tvalue\na\t3\nb\t2\nc\t5\n")
    yield op("unique_pairs", "Retain one row per distinct key and value pair.",
             "SELECT DISTINCT k AS key,v AS value FROM source ORDER BY k,v",
             "key\tvalue\na\t1\na\t3\nb\t2\nb\t4\nc\t5\n")
    yield op("filter_value_range", "Filter rows by an inclusive numeric range.",
             "SELECT k AS key,v AS value FROM source WHERE v BETWEEN :low AND :high ORDER BY i",
             "key\tvalue\nb\t4\nb\t2\na\t3\n",
             props={"low": number(2,-1e70,1e70,"Inclusive lower limit."),
                    "high": number(4,-1e70,1e70,"Inclusive upper limit.")})
    yield op("filter_key_prefix", "Filter rows by a literal prefix of the key.",
             "SELECT k AS key,v AS value FROM source WHERE substr(k,1,length(:prefix))=:prefix ORDER BY i",
             "key\tvalue\nb\t4\nb\t2\n", props={"prefix": string("b","Literal prefix.")})
    yield op("missing_values", "List rows that have missing numeric data.",
             "SELECT k AS key,i AS row FROM source WHERE v IS NULL ORDER BY i",
             "key\trow\na\t2\nb\t3\n", source="a\t4\na\tNA\nb\t\n")
    yield op("default_missing", "Fill missing numeric values with a supplied default.",
             "SELECT k AS key,coalesce(v,:replacement) AS value FROM source ORDER BY i",
             "key\tvalue\na\t4\nb\t0\n", source="a\t4\nb\tNA\n",
             props={"replacement": number(0,-1e70,1e70,"Replacement number for missing values.")})
    yield op("order_key_then_value", "Order rows by key and descending numeric value.",
             "SELECT k AS key,v AS value FROM source ORDER BY k,v DESC,i",
             "key\tvalue\na\t3\na\t1\nb\t4\nb\t2\nc\t5\n")
    yield op("largest_n", "Return the rows with the largest values.",
             "SELECT k AS key,v AS value FROM source WHERE v IS NOT NULL ORDER BY v DESC,i LIMIT :limit",
             "key\tvalue\nc\t5\nb\t4\n", props={"limit": integer(2,1,25000,"Maximum result rows.")})
    yield op("smallest_n", "Return the rows with the smallest values.",
             "SELECT k AS key,v AS value FROM source WHERE v IS NOT NULL ORDER BY v,i LIMIT :limit",
             "key\tvalue\na\t1\nb\t2\n", props={"limit": integer(2,1,25000,"Maximum result rows.")})
    yield op("key_row_number", "Number rows starting at one inside each key partition.",
             "SELECT k AS key,v AS value,row_number() OVER(PARTITION BY k ORDER BY i) AS position FROM source ORDER BY i",
             "key\tvalue\tposition\nb\t4\t1\na\t1\t1\nb\t2\t2\na\t3\t2\nc\t5\t1\n")
    tied = "a\t2\nb\t2\nc\t7\nd\t10\n"
    for name, sql, description, expected in (
        ("rank", "rank()", "Rank values with gaps after ties.", "1\n1\n3\n4\n"),
        ("dense_rank", "dense_rank()", "Rank values without gaps after ties.", "1\n1\n2\n3\n"),
        ("percent_rank", "percent_rank()", "Calculate each value’s relative rank from zero to one.", "0\n0\n0.666666666667\n1\n"),
        ("cumulative_distribution", "cume_dist()", "Calculate the cumulative fraction at or below each value.", "0.5\n0.5\n0.75\n1\n"),
    ):
        yield op(name, description, f"SELECT {sql} OVER(ORDER BY v) AS result FROM source ORDER BY i",
                 "result\n" + expected, source=tied)
    yield op("quantile_buckets", "Assign rows to approximately equal-sized ordered buckets.",
             "SELECT k AS key,ntile(:buckets) OVER(ORDER BY v,i) AS bucket FROM source ORDER BY i",
             "key\tbucket\na\t1\nb\t1\nc\t2\nd\t2\n", source=tied,
             props={"buckets": integer(2,1,256,"Number of ordered buckets.")})

    for name, expression, description, expected in (
        ("delta_previous", "v-lag(v) OVER(ORDER BY i)", "Calculate change from the previous row.", "NA\n-3\n1\n1\n2\n"),
        ("delta_next", "lead(v) OVER(ORDER BY i)-v", "Calculate change to the following row.", "-3\n1\n1\n2\nNA\n"),
        ("running_total", "sum(v) OVER(ORDER BY i)", "Calculate the cumulative sum in input order.", "4\n5\n7\n10\n15\n"),
        ("running_average", "avg(v) OVER(ORDER BY i)", "Calculate the cumulative average in input order.", "4\n2.5\n2.33333333333\n2.5\n3\n"),
        ("group_fraction", "v/nullif(sum(v) OVER(PARTITION BY k),0)", "Measure each value’s share of its group total.", "0.666666666667\n0.25\n0.333333333333\n0.75\n1\n"),
        ("group_center", "v-avg(v) OVER(PARTITION BY k)", "Subtract each group mean from its rows.", "1\n-1\n-1\n1\n0\n"),
    ):
        yield op(name, description, f"SELECT {expression} AS result FROM source ORDER BY i", "result\n" + expected)
    yield op("group_spread", "Calculate the range between each key’s maximum and minimum.",
             "SELECT k AS key,max(v)-min(v) AS span FROM source GROUP BY k ORDER BY k", "key\tspan\na\t2\nb\t2\nc\t0\n")
    yield op("above_group_average", "Select values above the mean for their own key.",
             "SELECT k AS key,v AS value FROM (SELECT *,avg(v) OVER(PARTITION BY k) av FROM source) WHERE v>av ORDER BY i",
             "key\tvalue\nb\t4\na\t3\n")
    yield op("weighted_average", "Calculate a weighted mean using the second numeric column.",
             "SELECT sum(v*w)/nullif(sum(w) FILTER(WHERE v IS NOT NULL),0) AS result FROM source",
             "result\n2.22222222222\n", source="a\t2\t8\nb\t4\t1\n", two=True)
    yield op("pair_dot_product", "Sum the row-wise products of two numeric columns.",
             "SELECT sum(v*w) AS result FROM source", "result\n20\n", source="a\t2\t8\nb\t4\t1\n", two=True)
    yield op("row_ratio", "Divide two numeric columns row by row.",
             "SELECT k AS key,v/nullif(w,0) AS ratio FROM source ORDER BY i",
             "key\tratio\na\t0.25\nb\tNA\n", source="a\t2\t8\nb\t4\t0\n", two=True)

    left, right = "a\t1\nb\t2\n", "b\t3\nc\t4\n"
    join_head = "key\tsource\treference\n"
    for name, kind, description, expected in (
        ("inner_join", "INNER JOIN", "Return rows with matching keys in both TSV streams.", "b\t2\t3\n"),
        ("left_join", "LEFT JOIN", "Keep all source rows and matching reference values.", "a\t1\tNA\nb\t2\t3\n"),
        ("full_join", "FULL OUTER JOIN", "Keep matched and unmatched rows from either TSV stream.", "a\t1\tNA\nb\t2\t3\nc\tNA\t4\n"),
    ):
        yield op(name, description,
                 f"""SELECT coalesce(s.k,r.k) AS key,s.v AS source,r.v AS reference
                      FROM source s {kind} reference r ON s.k=r.k ORDER BY key,s.i,r.i""",
                 join_head + expected, source=left, reference=right)
    for name, predicate, description, expected in (
        ("semi_join", "EXISTS", "Keep source rows with a matching reference key without duplicating matches.", "b\t2\n"),
        ("anti_join", "NOT EXISTS", "Keep source rows whose keys are absent from the reference.", "a\t1\n"),
    ):
        yield op(name, description,
                 f"SELECT k AS key,v AS value FROM source s WHERE {predicate}(SELECT 1 FROM reference r WHERE s.k=r.k) ORDER BY s.i",
                 "key\tvalue\n" + expected, source=left, reference=right)
    for name, kind, description, expected in (
        ("key_intersection", "INTERSECT", "Return distinct keys shared by two TSV streams.", "b\n"),
        ("key_union", "UNION", "Return the distinct keys from either TSV stream.", "a\nb\nc\n"),
        ("key_difference", "EXCEPT", "Return distinct source keys missing from the reference stream.", "a\n"),
    ):
        yield op(name, description,
                 f"SELECT k AS key FROM source {kind} SELECT k FROM reference ORDER BY key",
                 "key\n" + expected, source=left, reference=right)
    yield op("matched_value_difference", "Subtract the reference value from the source value for each matched key.",
             "SELECT s.k AS key,s.v-r.v AS difference FROM source s JOIN reference r USING(k) ORDER BY s.k,s.i,r.i",
             "key\tdifference\nb\t-1\n", source=left, reference=right)
    yield op("changed_keys", "List matching keys whose numeric values differ.",
             "SELECT DISTINCT s.k AS key FROM source s JOIN reference r USING(k) WHERE s.v IS NOT r.v ORDER BY s.k",
             "key\nb\n", source=left, reference=right)
    yield op("append_tagged_rows", "Stack TSV rows and mark the input stream of each row.",
             """SELECT k AS key,v AS value,origin FROM
                  (SELECT k,v,i,0 sort,'source' origin FROM source UNION ALL SELECT k,v,i,1,'reference' FROM reference)
                 ORDER BY sort,i""",
             "key\tvalue\torigin\na\t1\tsource\nb\t2\tsource\nb\t3\treference\nc\t4\treference\n",
             source=left, reference=right)
    yield op("matched_relative_change", "Report relative numeric change against the reference value for matched keys.",
             """SELECT s.k AS key,(s.v-r.v)/nullif(abs(r.v),0) AS relative_change
                  FROM source s JOIN reference r USING(k) ORDER BY s.k,s.i,r.i""",
             "key\trelative_change\nb\t-0.333333333333\n", source=left, reference=right)
