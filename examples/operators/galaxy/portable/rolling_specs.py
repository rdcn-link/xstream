"""Galaxy Rolling Window statistics and weighted means with golden TSV cases."""

from specs import Spec, boolean, integer, number, table

UPSTREAM = ("community", "tools/pandas_rolling_window/pandas_rolling.xml")


def rolling_specs():
    def make(name, description, values, expected, extra=None, grouping_case=False, window=3):
        base = {
            "value_column": integer(1, 1, 256, "One-based numeric column to process."),
            "group_column": integer(0, 0, 256, "Optional one-based grouping column. Zero uses one window sequence."),
            "window": integer(window, 2, 128, "Number of rows per window."),
            "center": boolean(False, "Assign the result to the center row instead of the end of the window."),
        }
        case = table("\n".join(values) + "\n", "".join(line + "\t" + val + "\n" for line, val in zip(values, expected)))
        cases = [case]
        if grouping_case:
            cases.append(table("a\t1\nb\t2\na\t3\nb\t4\n", "a\t1\tNA\nb\t2\tNA\na\t3\t2\nb\t4\t3\n",
                               {"window": 2, "value_column": 2, "group_column": 1}))
        scope = (
            "Headerless UTF-8 TSV. Appends one value per row, with 12 significant digits. "
            "Windows stay within each group and results remain in input order. "
            "Incomplete or undefined windows emit NA. Empty fields and NA are treated as missing."
        )
        if name == "count":
            scope += " Counts present values within a full row window."
        return Spec("rolling_" + name, "rolling", name, description, scope, UPSTREAM,
                    ("Statistics", "Tabular data"), tuple(cases), {**base, **(extra or {})})

    first = ["1", "4", "8", "10"]
    simple = (
        ("count", "Count present numeric values inside each rolling window.", ["1", "NA", "8", "10"], ["NA", "NA", "2", "2"]),
        ("sum", "Calculate a rolling sum.", first, ["NA", "NA", "13", "22"]),
        ("mean", "Calculate an unweighted rolling arithmetic mean.", first, ["NA", "NA", "4.33333333333", "7.33333333333"]),
        ("median", "Calculate the median in each rolling window.", first, ["NA", "NA", "4", "8"]),
        ("min", "Return the minimum of each rolling window.", first, ["NA", "NA", "1", "4"]),
        ("max", "Return the maximum of each rolling window.", first, ["NA", "NA", "8", "10"]),
        ("std", "Calculate Bessel-corrected rolling standard deviation.", ["1", "4", "7", "10"], ["NA", "NA", "3", "3"]),
        ("var", "Calculate rolling sample variance.", ["1", "4", "7", "10"], ["NA", "NA", "9", "9"]),
        ("skew", "Calculate bias-corrected sample skewness inside each window.", ["1", "4", "7", "10"], ["NA", "NA", "0", "0"]),
    )
    for name, description, values, expected in simple:
        yield make(name, description, values, expected, grouping_case=name == "mean")
    yield make("kurt", "Calculate bias-corrected excess kurtosis inside each window.",
               ["1", "2", "3", "4", "5"], ["NA", "NA", "NA", "-1.2", "-1.2"], window=4)
    yield make("quantile", "Calculate the linearly interpolated rolling quantile.", first,
               ["NA", "NA", "2.5", "6"], {"quantile": number(0.25, 0, 1, "Quantile in the interval [0,1].")})
    other = {"second_column": integer(2, 1, 256, "One-based second numeric column.")}
    both = ["1\t3", "3\t7", "5\t11", "7\t15"]
    yield make("cov", "Calculate rolling sample covariance between two numeric columns.", both, ["NA", "NA", "8", "8"], other)
    yield make("corr", "Calculate rolling Pearson correlation between two numeric columns.", both, ["NA", "NA", "1", "1"], other)
    weighted = {
        "triang": ("triangular", "4"),
        "blackman": ("Blackman", "5.36904761905"),
        "hamming": ("Hamming", "4.50892857143"),
        "bartlett": ("Bartlett", "4.75"),
        "parzen": ("Parzen", "4.9829787234"),
        "bohman": ("Bohman", "5.47160055729"),
        "blackmanharris": ("Blackman–Harris", "6.02955277131"),
        "nuttall": ("Nuttall", "5.96905293388"),
        "barthann": ("Bartlett–Hann", "4.75"),
    }
    for name, (label, expected) in weighted.items():
        yield make(name, f"Smooth numeric values with a {label} weighted rolling mean.",
                   ["0", "1", "8", "2", "6"], ["NA"] * 4 + [expected], window=5)
