"""Pinned CellProfiler and ImageJ adapters with pixel-level expectations."""

from image_specs import imagej, png
from specs import Case, Spec, boolean, integer


def image_extra_specs():
    def make(name, operation, purpose, detail, source, expected, upstream, extra=None, reference=None):
        image = not isinstance(expected, str)
        inputs = {"source": png(source)}
        if reference is not None:
            inputs["reference"] = png(reference)
        scope = "Accepts static, 8-bit, noninterlaced grayscale PNG up to 512 × 512 pixels. " + detail
        return Spec(name, "image_extra", operation, purpose, scope, upstream,
                    ("Data processing", "Visualization") if image else ("Data processing", "Statistics"),
                    (Case(inputs, png(expected) if image else expected.encode()),), extra or {},
                    "png" if image else "tsv", "png")

    cell = "tools/cellprofiler/"
    math_tool = ("community", cell+"image_math.xml", cell+"image_math.py", cell+"macros.xml")
    tools = (
        ("add", "Add corresponding gray levels from two images.", [[0, 255], [255, 129]]),
        ("subtract", "Subtract reference gray levels from source gray levels.", [[0, 0], [1, 127]]),
        ("difference", "Calculate per-pixel absolute intensity difference.", [[0, 1], [1, 127]]),
        ("multiply", "Multiply corresponding intensities on a normalized zero-to-one scale.", [[0, 64], [254, 1]]),
        ("divide", "Divide source intensity by reference intensity.", [[0, 253], [255, 255]]),
        ("minimum", "Select the darker value at each pair of corresponding pixels.", [[0, 127], [254, 1]]),
        ("maximum", "Select the brighter value at each pair of corresponding pixels.", [[0, 128], [255, 128]]),
        ("and", "Mark pixels where both input images are nonzero.", [[0, 255], [255, 255]]),
        ("or", "Mark pixels where either input image is nonzero.", [[0, 255], [255, 255]]),
        ("equals", "Mark pixels with equal gray levels in both images.", [[255, 0], [0, 0]]),
    )
    left = [[0, 127], [255, 128]]
    right = [[0, 128], [254, 1]]
    for name, purpose, expected in tools:
        source, reference = left, right
        if name in ("and", "or"):
            source, reference = [[0, 1], [0, 4]], [[0, 0], [2, 4]]
            expected = [[0, 0], [0, 255]] if name == "and" else [[0, 255], [255, 255]]
        yield make("cellprofiler_image_" + name, "pair/" + name, purpose,
                   "Requires equal dimensions. The result is clipped to 0–255 and rounded half up. "
                   "For division, a positive numerator divided by zero maps to 255 and 0/0 maps to 0.",
                   source, expected, math_tool, reference=reference)

    for name, purpose, source, expected in (
        ("invert", "Invert each grayscale intensity.", [[0, 127, 255]], [[255, 128, 0]]),
        ("not", "Select the zero-valued pixels as a binary mask.", [[0, 1, 255]], [[255, 0, 0]]),
        ("log_2", "Apply the CellProfiler log2(1+x) intensity transform.", [[0, 255]], [[0, 255]]),
        ("log_legacy", "Calculate unshifted log2 intensity as a numeric matrix.",
         [[0, 255]], "-inf\t0\n"),
    ):
        detail = ("Normalizes the input to [0,1]. The TSV has one row per image row and one column per pixel."
                  if name == "log_legacy" else "Output is an 8-bit grayscale PNG of the same dimensions.")
        yield make("cellprofiler_image_" + name, "unary/" + name, purpose, detail, source, expected, math_tool)

    yield make("cellprofiler_mask_image", "pair/mask", "Apply one image as a mask to another.",
               "The mask is the equally sized reference image. Nonzero mask values preserve the source; other positions become zero.",
               [[1,2],[3,4]], [[1,0],[0,4]], ("community", cell+"mask_image.xml",cell+"macros.xml"),
               {"invert": boolean(False,"Invert the mask before applying it.")}, reference=[[1,0],[0,1]])

    peak = [[1,1,0],[1,8,8],[0,8,2]]
    peak_tool = imagej("find_maxima")
    cutoff = {"minimum": integer(1,1,255,"Minimum intensity for a peak.")}
    for name, purpose, expected in (
        ("mask", "Mark one representative pixel per regional maximum.", [[0,0,0],[0,255,0],[0,0,0]]),
        ("coordinates", "List regional maxima and their gray levels.", "x\ty\tvalue\n1\t1\t8\n"),
        ("count", "Count regional maxima in a grayscale image.", "count\n1\n"),
    ):
        yield make("imagej_maxima_"+name, "peak/"+name, purpose,
                   "Peaks join equal 8-neighbor gray levels and have no brighter neighbor. "
                   "Uses the first row-major pixel of a plateau and zero-based coordinates.",
                   peak, expected, peak_tool, cutoff)

    component = [[255,255,0,0],[255,255,0,255],[0,0,0,0]]
    particle_props = {"min_area": integer(2,1,262144,"Minimum component area in pixels."),
                      "connectivity": integer(4,4,8,"Pixel adjacency.",) | {"enum":[4,8]}}
    for name, purpose, source, expected in (
        ("measure", "Measure area and centroid of each retained connected particle.", component,
         "particle\tarea\tcenter_x\tcenter_y\n1\t4\t0.5\t0.5\n"),
        ("mask", "Keep binary particles meeting a minimum pixel area.", component,
         [[255,255,0,0],[255,255,0,0],[0,0,0,0]]),
        ("outlines", "Extract one-pixel inner boundaries of binary particles.",
         [[255]*3]*3, [[255,255,255],[255,0,255],[255,255,255]]),
    ):
        yield make("imagej_particle_"+name, "particles/"+name, purpose,
                   "Binary PNG uses 0 for background and 255 for foreground. Uses the selected connectivity "
                   "and measures in pixel units without image calibration.", source, expected,
                   imagej("analyze_particles_binary"), particle_props)

    yield make("imagej_euclidean_distance", "filter/edm", "Calculate a Euclidean foreground distance map.",
               "Uses nearest zero-valued pixels inside the image. Results round to the nearest integer and clip at 255.",
               [[0,255,255],[255,255,255],[255,255,255]], [[0,1,2],[1,1,2],[2,2,3]], imagej("binary_to_edm"))
    yield make("imagej_remove_outliers", "filter/outliers", "Replace isolated bright or dark outliers with the local median.",
               "Square neighborhoods replicate edge pixels. A pixel is changed only when the directional deviation exceeds the limit.",
               [[10,10,10],[10,250,10],[10,10,10]], [[10]*3]*3, imagej("noise"),
               {"radius": integer(1,1,2,"Neighborhood radius in pixels."),
                "bright": boolean(True,"Select bright outliers; false selects dark outliers."),
                "difference": integer(20,0,255,"Minimum directional difference exclusive.")})

    for name, description, expected in (
        ("max_entropy", "Threshold grayscale by maximizing the two-class histogram entropy.", [[0,0,0],[255,255,255]]),
        ("yen", "Threshold grayscale using Yen’s two-class histogram criterion.", [[0,0,0],[255,255,255]]),
        ("percentile", "Threshold grayscale near the middle histogram percentile.", [[0,0,0],[255,255,255]]),
    ):
        yield make("imagej_threshold_"+name, "threshold/"+name, description,
                   "The output uses 255 strictly above the selected intensity and zero elsewhere.",
                   [[0,0,80],[140,240,240]], expected, imagej("adjust_threshold_binary"))
