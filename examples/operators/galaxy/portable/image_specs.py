"""Example rasters specified as independent pixel matrices."""

import struct
import zlib

from specs import Case, Spec, integer, number, string


def png(values):
    def chunk(key, value):
        return struct.pack(">I", len(value)) + key + value + struct.pack(">I", zlib.crc32(key + value))

    info = struct.pack(">IIBBBBB", len(values[0]), len(values), 8, 0, 0, 0, 0)
    content = bytes(v for row in values for v in [0, *row])
    return bytes.fromhex("89504e470d0a1a0a") + chunk(b"IHDR", info) + chunk(b"IDAT", zlib.compress(content)) + chunk(b"IEND", b"")


def imagej(tool):
    path = "tools/image_processing/imagej2/imagej2_"
    return ("community", path + tool + ".xml", path + tool + "_jython_script.py", path + "macros.xml")


def magick(tool):
    path = "tools/image_processing/imagemagick/"
    return ("community", path + tool + ".xml", path + "macros.xml")


def image_specs():
    def emit(name, category, operation, description, detail, upstream, source, expected, params=None, reference=None):
        image = not isinstance(expected, str)
        inputs = {"source": png(source)}
        if reference is not None:
            inputs["reference"] = png(reference)
        scope = (
            "The adapter accepts static, 8-bit, noninterlaced grayscale PNG up to 512 × 512 pixels. "
            + detail
        )
        return Spec(name, "images", category + "/" + operation, description, scope, upstream,
                    ("Data processing", "Visualization") if image else ("Data processing", "Statistics"),
                    (Case(inputs, png(expected) if image else expected.encode()),), params or {},
                    "png" if image else "tsv", "png")

    spatial = [[1, 2, 3], [4, 5, 6]]
    raster = [[1, 2], [3, 4]]
    constant = lambda value, label: {"value": integer(value, 0, 255, label)}
    point_ops = (
        ("add", "Add a constant to each pixel.", raster, [[3, 4], [5, 6]], constant(2, "Gray levels to add.")),
        ("subtract", "Subtract a constant from each pixel.", raster, [[0, 0], [1, 2]], constant(2, "Gray levels to subtract.")),
        ("multiply", "Scale gray levels by a gain.", raster, [[2, 4], [6, 8]],
         {"value": number(2, 0, 16, "Multiplicative gain.")}),
        ("divide", "Divide gray levels by a positive constant.", raster, [[1, 1], [2, 2]],
         {"value": number(2, 0.0625, 16, "Positive divisor.")}),
        ("and", "Keep the pixel bits selected by a mask.", raster, [[1, 0], [1, 0]], constant(1, "8-bit AND mask.")),
        ("or", "Set pixel bits using a mask.", raster, [[1, 3], [3, 5]], constant(1, "8-bit OR mask.")),
        ("xor", "Toggle pixel bits using a mask.", raster, [[0, 3], [2, 5]], constant(1, "8-bit XOR mask.")),
        ("min", "Clip pixels below a lower intensity limit.", raster, [[3, 3], [3, 4]], constant(3, "Minimum gray level.")),
        ("max", "Clip pixels above an upper intensity limit.", raster, [[1, 2], [2, 2]], constant(2, "Maximum gray level.")),
        ("gamma", "Apply a gamma curve to gray levels.", [[0, 64], [128, 255]], [[0, 16], [64, 255]],
         {"value": number(2, 0.0625, 16, "Exponent of the normalized gray level.")}),
        ("set", "Set all pixels to a specified gray level.", raster, [[17, 17], [17, 17]], constant(17, "Replacement gray level.")),
        ("log", "Apply a logarithmic gray-level transform.", [[0, 1], [16, 255]], [[0, 0], [128, 255]], {}),
        ("exp", "Apply an exponential gray-level transform.", [[0, 1], [128, 255]], [[1, 1], [16, 255]], {}),
        ("square", "Square each gray level.", [[1, 2], [3, 16]], [[1, 4], [9, 255]], {}),
        ("sqrt", "Take the square root of each gray level.", [[0, 4], [9, 16]], [[0, 2], [3, 4]], {}),
    )
    for op, description, source, expected, params in point_ops:
        yield emit("imagej_" + op, "point", op, description, "The output clips to 0–255 and rounds half up.",
                   imagej("math"), source, expected, params)

    geometries = (
        ("flip", "Flip an image vertically.", [[4, 5, 6], [1, 2, 3]], {}),
        ("flop", "Flip an image horizontally.", [[3, 2, 1], [6, 5, 4]], {}),
        ("rotate_90", "Rotate an image 90 degrees clockwise.", [[4, 1], [5, 2], [6, 3]], {}),
        ("rotate_180", "Rotate an image 180 degrees.", [[6, 5, 4], [3, 2, 1]], {}),
        ("rotate_270", "Rotate an image 90 degrees counterclockwise.", [[3, 6], [2, 5], [1, 4]], {}),
        ("resize", "Resize a grayscale image by a percentage using nearest-neighbor sampling.", [[4, 6]],
         {"percent": integer(50, 1, 400, "Output size as a percentage of source dimensions.")}),
        ("trim", "Remove a fixed number of pixels from one image side.", [[2, 3], [5, 6]],
         {"edge": string("west", "Side to trim.", ("north", "east", "south", "west")),
          "pixels": integer(1, 1, 511, "Number of pixels to remove.")}),
    )
    for op, description, expected, params in geometries:
        yield emit("imagemagick_" + op, "geometry", op, description, "The output preserves raw gray levels.",
                   magick("convert"), spatial, expected, params)
    yield emit("imagej_crop", "geometry", "crop", "Crop a rectangular region from an image.",
               "The crop must be fully inside the source raster.", imagej("crop"), spatial, [[5, 6]], {
                   "x": integer(1, 0, 511, "Zero-based left pixel."),
                   "y": integer(1, 0, 511, "Zero-based top pixel."),
                   "width": integer(2, 1, 512, "Crop width in pixels."),
                   "height": integer(1, 1, 512, "Crop height in pixels."),
               })

    impulse = [[0, 0, 0], [0, 16, 0], [0, 0, 0]]
    neighbourhoods = (
        ("gaussian_blur", "Blur pixels with a compact binomial approximation of a Gaussian kernel.",
         [[1, 2, 1], [2, 4, 2], [1, 2, 1]], {}),
        ("mean", "Replace each pixel with the local mean.", [[2] * 3] * 3, None),
        ("median", "Replace each pixel with the local median.", [[0] * 3] * 3, None),
        ("minimum", "Replace each pixel with the local minimum.", [[0] * 3] * 3, None),
        ("maximum", "Replace each pixel with the local maximum.", [[16] * 3] * 3, None),
        ("variance", "Map local population variance to grayscale.", [[25] * 3] * 3, None),
        ("unsharp_mask", "Sharpen an image using the residual of a compact Gaussian blur.",
         [[0, 0, 0], [0, 28, 0], [0, 0, 0]], {"amount": number(1, 0, 4, "Residual gain to add back.")}),
        ("top_hat", "Extract bright local features by subtracting a grayscale opening.", impulse, None),
    )
    for op, description, expected, params in neighbourhoods:
        if params is None:
            params = {"radius": integer(1, 1, 2, "Radius of the square neighborhood in pixels.")}
        yield emit("imagej_" + op, "filter", op, description,
                   "The filter extends border pixels. It uses a square or fixed 3 × 3 kernel.",
                   imagej("filter"), impulse, expected, params)
    yield emit("imagej_edges", "filter", "edges", "Detect edges with Sobel gradient magnitude.",
               "Uses a fixed 3 × 3 Sobel kernel, replicated edges and clipping at 255.",
               imagej("find_edges"), [[0, 10, 20]] * 3, [[40, 80, 40]] * 3)
    yield emit("imagej_sharpen", "filter", "sharpen", "Increase local contrast with a fixed sharpening kernel.",
               "Uses a 3 × 3 kernel with center coefficient 12, neighbor coefficients −1 and normalization by 4.",
               imagej("sharpen"), impulse, [[0, 0, 0], [0, 48, 0], [0, 0, 0]])

    thresholds = (
        ("threshold_manual", "Convert an inclusive band of intensities to a binary mask.", [[0, 255], [255, 0]],
         {"low": integer(2, 0, 255, "Lower bound inclusive."), "high": integer(3, 0, 255, "Upper bound inclusive.")}),
        ("threshold_mean", "Threshold an image using its global mean intensity.", [[0, 0], [255, 255]], {}),
        ("threshold_otsu", "Threshold an image using Otsu’s between-class variance criterion.", [[0, 0], [255, 255]], {}),
    )
    for op, description, expected, params in thresholds:
        yield emit("imagej_" + op, "tone", op, description,
                   "Foreground is 255, background is zero. Automatic thresholding applies a strict lower cutoff.",
                   imagej("adjust_threshold_binary"), raster, expected, params)
    yield emit("imagej_stretch", "tone", "stretch", "Stretch the minimum and maximum to the full gray range.",
               "Uses zero saturation and leaves a constant image unchanged.", imagej("enhance_contrast"),
               [[10, 20], [20, 30]], [[0, 128], [128, 255]])
    yield emit("imagej_equalize", "tone", "equalize", "Equalize a grayscale histogram.",
               "Uses the classic cumulative-distribution method; a constant image is unchanged.",
               imagej("enhance_contrast"), [[10, 10], [20, 30]], [[0, 0], [128, 255]])

    seeded = {"seed": integer(0, 0, 2147483647, "Seed for repeatable samples.")}
    yield emit("imagej_gaussian_noise", "noise", "gaussian_noise", "Add repeatable Gaussian noise to gray levels.",
               "Independent zero-mean samples are rounded and clipped to 0–255.",
               imagej("noise"), raster, [[2, 1], [2, 4]],
               {**seeded, "sigma": number(1, 0, 64, "Noise standard deviation in gray levels.")})
    yield emit("imagej_salt_pepper", "noise", "salt_pepper", "Add repeatable salt-and-pepper noise.",
               "Replaces chosen pixels with zero or 255 with equal probability.",
               imagej("noise"), raster, [[255, 255], [0, 0]],
               {**seeded, "probability": number(1, 0, 1, "Probability of replacing a pixel.")})

    comparisons = (
        ("ae", "Count pixels whose gray levels differ.", "2"),
        ("mae", "Calculate normalized mean absolute image error.", "0.00196078431373"),
        ("mse", "Calculate normalized mean squared image error.", "7.6893502499e-06"),
        ("pae", "Calculate normalized peak absolute image error.", "0.00392156862745"),
        ("psnr", "Calculate the peak signal-to-noise ratio in decibels.", "51.1411035653"),
        ("rmse", "Calculate normalized root mean squared image error.", "0.00277296776936"),
    )
    for op, description, value in comparisons:
        yield emit("imagemagick_compare_" + op, "compare", op, description,
                   "The two images must have equal dimensions. A TSV result gives the metric name and value.",
                   magick("compare"), raster, f"metric\tvalue\n{op.upper()}\t{value}\n", reference=[[1, 3], [2, 4]])
    yield emit("imagemagick_compare_ncc", "compare", "ncc", "Calculate the normalized grayscale correlation.",
               "Requires equal dimensions. Emits NA for a constant image.", magick("compare"), raster,
               "metric\tvalue\nNCC\t-1\n", reference=[[4, 3], [2, 1]])
    yield emit("imagemagick_composite", "combine", "composite", "Blend two grayscale images using constant opacity.",
               "Requires equal dimensions; the reference image is the overlay.", magick("compare"),
               raster, [[3, 4], [5, 6]], {"opacity": number(0.5, 0, 1, "Contribution of the overlay.")},
               reference=[[5, 6], [7, 8]])
    yield emit("imagemagick_montage", "combine", "montage", "Arrange two grayscale images side by side.",
               "Places the source on the left and the reference on the right, top-aligned with black padding.",
               magick("montage"), raster, [[1, 2, 5], [3, 4, 6]], reference=[[5], [6]])
