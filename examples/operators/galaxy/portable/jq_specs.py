"""Selected jq filters from the Galaxy wrapper, each with its own contract."""

import json

from specs import Case, Spec, integer, number, string

UPSTREAM = ("iuc", "tools/jq/jq.xml", "tools/jq/macros.xml")


def json_line(value):
    return (json.dumps(value, separators=(",", ":"), ensure_ascii=False) + "\n").encode()


def jq_specs():
    def entry(name, program, description, value, expected, params=None, tags=("JSON", "Data transformation")):
        return Spec(
            "jq_" + name, "jq_adapters", program, description,
            f"Runs the fixed jq filter `{program}` on a JSON value stream (up to 1 MiB per input). "
            "Each emitted value is serialized on its own JSON Lines row.",
            UPSTREAM, tags, (Case({"source": json_line(value)}, json_line(expected)),),
            params or {}, "jsonl", "jsonl", runtime="galaxy-jq@1.0",
        )

    key = {"key": string("rank", "Object property name used as the key.")}
    arrays = (
        ("keys", "keys", "List object keys in Unicode order.", {"z": 1, "a": 2}, ["a", "z"]),
        ("keys_in_order", "keys_unsorted", "List object keys in their input order.", {"z": 1, "a": 2}, ["z", "a"]),
        ("length", "length", "Measure array, object or string length using jq semantics.", [1, 4, 7], 3),
        ("utf8_length", "utf8bytelength", "Count bytes in a string’s UTF-8 encoding.", "雨x", 4),
        ("type", "type", "Report the JSON type of a value.", {"x": 9}, "object"),
        ("has_key", "has($key)", "Report whether an object contains a selected key.", {"rank": None}, True, key),
        ("offsets", "indices($needle)", "Return all offsets of a substring.", "abab",
         [0, 2], {"needle": string("ab", "Substring to locate.")}),
        ("first_index", "index($needle)", "Return the first offset of a substring.", "abab", 0,
         {"needle": string("ab", "Substring to locate.")}),
        ("last_index", "rindex($needle)", "Return the last offset of a substring.", "abab", 2,
         {"needle": string("ab", "Substring to locate.")}),
        ("contains_text", "contains($needle)", "Test whether a string contains a literal fragment.", "DACP",
         True, {"needle": string("AC", "Literal fragment to find.")}),
        ("sort_array", "sort", "Sort the elements of a JSON array using jq ordering.", [3, 1, 2], [1, 2, 3]),
        ("sort_by_key", "sort_by(.[$key])", "Sort an array of objects by a property value.",
         [{"rank": 2}, {"rank": 1}], [{"rank": 1}, {"rank": 2}], key),
        ("group_by_key", "group_by(.[$key])", "Group objects by equal property values.",
         [{"rank": 2}, {"rank": 1}, {"rank": 2}], [[{"rank": 1}], [{"rank": 2}, {"rank": 2}]], key),
        ("unique_array", "unique", "Deduplicate and sort JSON array elements.", [2, 1, 2], [1, 2]),
        ("unique_by_key", "unique_by(.[$key])", "Retain one object per distinct property value.",
         [{"rank": 2}, {"rank": 1}, {"rank": 2}], [{"rank": 1}, {"rank": 2}], key),
        ("min_item", "min", "Return the least element of a JSON array.", [5, 2, 9], 2),
        ("max_item", "max", "Return the greatest element of a JSON array.", [5, 2, 9], 9),
        ("min_by_key", "min_by(.[$key])", "Select the object with the least property value.",
         [{"rank": 2}, {"rank": 1}], {"rank": 1}, key),
        ("max_by_key", "max_by(.[$key])", "Select the object with the greatest property value.",
         [{"rank": 2}, {"rank": 1}], {"rank": 2}, key),
        ("reverse_array", "reverse", "Reverse the elements of a JSON array.", [4, 8, 3], [3, 8, 4]),
        ("flatten", "flatten", "Flatten all nested arrays into a single array.", [1, [2, [3]]], [1, 2, 3]),
        ("flatten_depth", "flatten($depth)", "Flatten nested arrays through a given number of levels.",
         [1, [2, [3]]], [1, 2, [3]], {"depth": integer(1, 0, 64, "Maximum flattening depth.")}),
        ("array_slice", ".[$start:$end]", "Extract a half-open range from an array.",
         [10, 20, 30, 40], [20, 30], {"start": integer(1, -25000, 25000, "First index inclusive."),
                                    "end": integer(3, -25000, 25000, "End index exclusive.")}),
        ("transpose", "transpose", "Transpose a JSON matrix, padding ragged rows with nulls.",
         [[1, 2], [3]], [[1, 3], [2, None]]),
        ("array_add", "add", "Combine array elements using jq addition.", [2, 3, 5], 10),
        ("all_true", "all", "Test whether every array element is truthy.", [True, 0, None], False),
        ("any_true", "any", "Test whether any array element is truthy.", [False, "yes"], True),
    )
    for item in arrays:
        yield entry(*item)

    path = {"path": string('["a",0]', "JSON array of object keys and array indices.", max_length=256)}
    objects = (
        ("from_entries", "from_entries", "Construct an object from key-value entries.",
         [{"key": "name", "value": "north"}], {"name": "north"}),
        ("prefix_keys", 'with_entries(.key |= ($prefix + .))', "Prepend a literal prefix to top-level keys.",
         {"site": "north"}, {"x_site": "north"}, {"prefix": string("x_", "Literal prefix.")}),
        ("paths", "[paths]", "Enumerate the paths to inner and leaf JSON values.",
         {"a": [8]}, [["a"], ["a", 0]]),
        ("leaf_paths", "[paths(scalars)]", "Enumerate only paths to scalar JSON values.",
         {"a": [8]}, [["a", 0]]),
        ("set_path", "setpath(($path|fromjson); ($value|fromjson))", "Set a selected nested value.",
         {"a": [8]}, {"a": [9]}, {**path, "value": string("9", "Replacement JSON value.", max_length=1024)}),
        ("delete_path", "delpaths([($path|fromjson)])", "Delete a selected nested value.",
         {"a": [8, 9]}, {"a": [9]}, path),
        ("pick_key", 'pick(.[$key])', "Keep a named top-level property.",
         {"rank": 2, "site": "west"}, {"rank": 2}, key),
        ("to_json_string", "tojson", "Serialize a JSON value inside a JSON string.", {"x": 4}, '{"x":4}'),
        ("parse_json_string", "fromjson", "Parse JSON embedded inside a string.", '{"x":4}', {"x": 4}),
    )
    for item in objects:
        yield entry(*item)

    separator = {"separator": string(";", "Literal delimiter.")}
    literal = {"fragment": string("ab", "Literal prefix or suffix.")}
    strings = (
        ("uppercase_ascii", "ascii_upcase", "Convert ASCII letters to uppercase.", "aßc", "AßC"),
        ("lowercase_ascii", "ascii_downcase", "Convert ASCII letters to lowercase.", "AÉC", "aÉc"),
        ("split_string", "split($separator)", "Split a string at a literal separator.", "a;b;c", ["a", "b", "c"], separator),
        ("join_strings", "join($separator)", "Join array items with a literal separator.", ["a", "b"], "a;b", separator),
        ("starts_with", "startswith($fragment)", "Test whether a string begins with a literal value.", "abcd", True, literal),
        ("ends_with", "endswith($fragment)", "Test whether a string ends with a literal value.", "xabc", False, literal),
        ("remove_prefix", "ltrimstr($fragment)", "Remove an exact prefix from a string.", "abcd", "cd", literal),
        ("remove_suffix", "rtrimstr($fragment)", "Remove an exact suffix from a string.", "cdab", "cd", literal),
        ("code_points", "explode", "Convert a string to Unicode code points.", "A中", [65, 20013]),
        ("from_code_points", "implode", "Construct a string from Unicode code points.", [65, 20013], "A中"),
        ("to_number", "tonumber", "Convert numeric text to a JSON number.", "-4.5", -4.5),
        ("trim_whitespace", "trim", "Remove surrounding Unicode whitespace.", "  x \t", "x"),
        ("trim_left", "ltrim", "Remove leading Unicode whitespace.", "  x ", "x "),
        ("trim_right", "rtrim", "Remove trailing Unicode whitespace.", "  x ", "  x"),
        ("encode_base64", "@base64", "Encode the UTF-8 content of a string as Base64.", "DACP", "REFDUA=="),
        ("decode_base64", "@base64d", "Decode Base64 content as UTF-8.", "REFDUA==", "DACP"),
        ("escape_uri", "@uri", "Percent-encode UTF-8 bytes for a URI component.", "a /b", "a%20%2Fb"),
        ("unescape_uri", "@urid", "Decode percent-encoded URI component text.", "a%20%2Fb", "a /b"),
        ("escape_html", "@html", "Escape special characters for HTML text.", "A<&B", "A&lt;&amp;B"),
        ("array_to_csv", "@csv", "Format one array as a CSV row string.", ['a"b', 7], '"a""b",7'),
        ("format_iso_date", "todateiso8601", "Convert epoch seconds to an ISO 8601 UTC string.", 0, "1970-01-01T00:00:00Z"),
        ("parse_iso_date", "fromdateiso8601", "Convert an ISO 8601 UTC string to epoch seconds.", "1970-01-02T00:00:00Z", 86400),
    )
    for item in strings:
        yield entry(*item)

    maths = (
        ("abs", "abs", "Return absolute magnitude.", -9, 9),
        ("floor", "floor", "Round a number down to an integer.", -1.25, -2),
        ("ceil", "ceil", "Round a number up to an integer.", -1.25, -1),
        ("round", "round", "Round a number to its nearest integer.", 2.6, 3),
        ("trunc", "trunc", "Truncate a number toward zero.", -3.8, -3),
        ("sqrt", "sqrt", "Compute the square root.", 81, 9),
        ("cbrt", "cbrt", "Compute the cube root.", 8, 2),
        ("hypot", "hypot(.; $other)", "Compute the Euclidean length of two components.", 3, 5,
         {"other": number(4, -1e50, 1e50, "Other vector component.")}),
        ("pow", "pow(.; $exponent)", "Raise each input number to a fixed exponent.", 3, 27,
         {"exponent": number(3, -128, 128, "Exponent.")}),
        ("log", "log", "Compute the natural logarithm.", 1, 0),
        ("log2", "log2", "Compute the base-two logarithm.", 8, 3),
        ("log10", "log10", "Compute the base-ten logarithm.", 1000, 3),
        ("exp", "exp", "Compute the natural exponential.", 0, 1),
        ("expm1", "expm1", "Compute the natural exponential minus one accurately near zero.", 0, 0),
        ("sin", "sin", "Compute the sine of an angle in radians.", 0, 0),
        ("cos", "cos", "Compute the cosine of an angle in radians.", 0, 1),
        ("tan", "tan", "Compute the tangent of an angle in radians.", 0, 0),
        ("asin", "asin", "Compute arcsine in radians.", 0, 0),
        ("acos", "acos", "Compute arccosine in radians.", 1, 0),
        ("atan", "atan", "Compute arctangent in radians.", 0, 0),
        ("sinh", "sinh", "Compute the hyperbolic sine.", 0, 0),
        ("cosh", "cosh", "Compute the hyperbolic cosine.", 0, 1),
        ("tanh", "tanh", "Compute the hyperbolic tangent.", 0, 0),
        ("significand", "significand", "Extract the normalized binary significand.", 6, 1.5),
        ("is_normal", "isnormal", "Identify finite nonzero normal floating-point numbers.", 5, True),
        ("atan2", "atan2(.; $x)", "Compute the quadrant-aware angle in radians.", 0, 0,
         {"x": number(1, -1e50, 1e50, "Horizontal coordinate.")}),
    )
    for item in maths:
        yield entry(*item, tags=("JSON", "Numbers"))
