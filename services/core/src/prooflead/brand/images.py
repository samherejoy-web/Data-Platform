"""Makes an uploaded logo safe. Treat every byte of the upload as hostile.

A raster file is decoded and encoded again, so only its pixels stay.
An SVG file is written again from an allow-list, so a part that we do not know goes away.
"""

import io
import re
from dataclasses import dataclass
from xml.etree.ElementTree import Element, SubElement, tostring

from defusedxml.ElementTree import fromstring
from PIL import Image, ImageOps

from prooflead.errors import ApiError

MAX_BYTES = 512 * 1024
MAX_SIDE = 4096


@dataclass(frozen=True)
class CleanImage:
    data: bytes
    content_type: str
    extension: str


CONTENT_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "webp": "image/webp",
    "svg": "image/svg+xml",
}


def _invalid(message: str) -> ApiError:
    return ApiError(422, "invalid_image", message)


def clean_logo(data: bytes) -> CleanImage:
    """Uses much processor time and memory. Do not call it on the event loop."""
    if data.startswith((b"\x89PNG", b"\xff\xd8\xff", b"RIFF")):
        content, extension = _clean_raster(data)
    else:
        content, extension = _clean_svg(data), "svg"
    return CleanImage(content, CONTENT_TYPES[extension], extension)


# Raster files


def _clean_raster(data: bytes) -> tuple[bytes, str]:
    try:
        # The open image has a large decoder. It is gone when _decode returns.
        if decoded := _decode(data):
            return _encode(*decoded)
    except Exception:
        # Pillow raises many error types for a broken file.
        raise _invalid("This file is not a usable image.") from None
    raise _invalid(f"An image can have at most {MAX_SIDE} pixels on one side.")


def _decode(data: bytes) -> tuple[Image.Image, str | None] | None:
    """The first frame without metadata, and the format. None if the image is too large."""
    # This reads only the header. The formats that are not in the list stay closed.
    with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as image:
        kind = image.format
        if max(image.size) > MAX_SIDE:
            return None
        # A camera can store a turned photo with a note. The note goes away, so turn the pixels.
        ImageOps.exif_transpose(image, in_place=True)
        transparent = kind != "JPEG" and image.has_transparency_data
        pixels = image.convert("RGBA" if transparent else "RGB")
    pixels.info.clear()  # Pillow would write some of the metadata again.
    return pixels, kind


def _encode(pixels: Image.Image, kind: str | None) -> tuple[bytes, str]:
    output = io.BytesIO()
    if kind == "JPEG":
        pixels.save(output, "JPEG", quality=90)
        return output.getvalue(), "jpg"
    if kind == "WEBP":
        pixels.save(output, "WEBP", quality=90)
        return output.getvalue(), "webp"
    pixels.save(output, "PNG")
    return output.getvalue(), "png"


# SVG files

_SVG = "http://www.w3.org/2000/svg"
_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
_MAX_ELEMENTS = 5_000
_MAX_DEPTH = 50
_MAX_VISITS = 100_000
_MAX_CHARACTERS = 2 * 1024 * 1024
_MAX_VALUE = 1_000

_ELEMENTS = frozenset(
    "svg g defs symbol use path rect circle ellipse line polyline polygon text tspan"
    " linearGradient radialGradient stop clipPath mask".split()
)
_TEXT_ELEMENTS = frozenset({"text", "tspan"})
# CSS can set these too.
_STYLE_ATTRIBUTES = frozenset(
    "clip-path clip-rule color display dominant-baseline fill fill-opacity fill-rule"
    " font-family font-size font-style font-weight letter-spacing mask mask-type opacity"
    " paint-order stop-color stop-opacity stroke stroke-dasharray stroke-dashoffset"
    " stroke-linecap stroke-linejoin stroke-miterlimit stroke-opacity stroke-width"
    " text-anchor vector-effect visibility".split()
)
_OTHER_ATTRIBUTES = frozenset(
    "clipPathUnits cx cy dx dy fx fy gradientTransform gradientUnits height maskContentUnits"
    " maskUnits offset preserveAspectRatio r rx ry spreadMethod transform viewBox width"
    " x x1 x2 y y1 y2".split()
)
_SHAPE_ATTRIBUTES = frozenset({"d", "points"})  # These can be long.
_FUNCTIONS = frozenset(
    "rgb rgba hsl hsla matrix translate scale rotate skewx skewy".split()
)  # Not url().

_ID = r"[A-Za-z_][A-Za-z0-9_.-]*"
_NAME = re.compile(_ID)
_LOCAL_LINK = re.compile(rf"#({_ID})")
_LOCAL_URL = re.compile(rf"url\(\s*[\"']?#({_ID})[\"']?\s*\)")
_SHAPE = re.compile(r"[0-9A-Za-z\s.,+-]*", re.ASCII)
# No colon, slash, quote or backslash. So there is no address and no CSS escape.
_PLAIN = re.compile(r"[A-Za-z0-9_\s#%.,+()-]*", re.ASCII)
_SELECTOR = re.compile(r"[.#]?[A-Za-z_][A-Za-z0-9_-]*")

_Declarations = dict[str, str]


def _clean_value(value: str) -> str | None:
    """The value of a style or position, or None if it is not safe."""
    value = value.strip()
    if len(value) > _MAX_VALUE:
        return None
    if link := _LOCAL_URL.fullmatch(value):
        return f"url(#{link[1]})"
    if not _PLAIN.fullmatch(value):
        return None
    for before in value.split("(")[:-1]:
        words = re.split(r"[\s,)]", before.rstrip())
        if words[-1].lower() not in _FUNCTIONS:
            return None
    return value


def _declarations(css: str) -> _Declarations:
    found = {}
    for item in css.split(";"):
        name, _, value = item.partition(":")
        name = name.strip().lower()
        if name in _STYLE_ATTRIBUTES and (clean := _clean_value(value)):
            found[name] = clean
    return found


def _without_comments(css: str) -> str:
    first, *others = css.split("/*")
    return first + "".join(item.partition("*/")[2] for item in others)


class _Styles:
    """The rules of all style elements. Only simple selectors work: name, .class and #id."""

    def __init__(self, root: Element) -> None:
        # For each selector and property: the place of the last rule in the file, and its value.
        self._rules: dict[str, dict[str, tuple[int, str]]] = {}
        css = "\n".join("".join(item.itertext()) for item in root.iter(f"{{{_SVG}}}style"))
        place = 0
        for block in _without_comments(css).split("}"):
            selectors, _, body = block.partition("{")
            declarations = _declarations(body)
            for selector in selectors.split(","):
                place += 1
                if place > _MAX_ELEMENTS:
                    raise _invalid("This SVG file has too many style rules.")
                if _SELECTOR.fullmatch(name := selector.strip()):
                    self._rules.setdefault(name, {}).update(
                        {key: (place, value) for key, value in declarations.items()}
                    )

    def of(self, source: Element, name: str) -> _Declarations:
        found = {key: value for key, (_, value) in self._rules.get(name, {}).items()}
        # A class wins over an element name. Of two classes, the later rule wins.
        of_classes: dict[str, tuple[int, str]] = {}
        for item in set(source.get("class", "").split(maxsplit=20)[:20]):
            for key, rule in self._rules.get(f".{item}", {}).items():
                of_classes[key] = max(rule, of_classes.get(key, rule))
        found |= {key: value for key, (_, value) in of_classes.items()}
        # An ID wins over a class, and the style attribute wins over all rules.
        of_id = self._rules.get(f"#{source.get('id')}", {})
        found |= {key: value for key, (_, value) in of_id.items()}
        return found | _declarations(_without_comments(source.get("style", "")))


class _SvgCopy:
    """Copies the safe elements and attributes of an SVG tree."""

    def __init__(self, root: Element) -> None:
        self._styles = _Styles(root)
        self._elements = 0
        self._characters = 0
        # With a plain attribute the namespace needs no prefix.
        self.root = Element("svg", {"xmlns": _SVG})
        self._fill(self.root, root, "svg", 1)

    def _count(self, *texts: str) -> None:
        self._characters += sum(map(len, texts))
        if self._characters > _MAX_CHARACTERS:
            raise _invalid("This SVG file is too complex.")

    def _fill(self, target: Element, source: Element, name: str, depth: int) -> None:
        self._elements += 1
        if self._elements > _MAX_ELEMENTS or depth > _MAX_DEPTH:
            raise _invalid("This SVG file is too complex.")
        for key, value in self._attributes(source, name).items():
            self._count(key, value)
            target.set(key, value)
        if name in _TEXT_ELEMENTS:
            target.text = source.text
            self._count(source.text or "")
        for child in source:
            namespace, _, child_name = child.tag.rpartition("}")
            if namespace != f"{{{_SVG}" or child_name not in _ELEMENTS:
                continue
            copy = SubElement(target, child_name)
            self._fill(copy, child, child_name, depth + 1)
            if name in _TEXT_ELEMENTS:
                copy.tail = child.tail
                self._count(child.tail or "")

    def _attributes(self, source: Element, name: str) -> dict[str, str]:
        found = {}
        for key, value in source.attrib.items():
            if key in _STYLE_ATTRIBUTES or key in _OTHER_ATTRIBUTES:
                if clean := _clean_value(value):
                    found[key] = clean
            elif (key in _SHAPE_ATTRIBUTES and _SHAPE.fullmatch(value)) or (
                key == "id" and len(value) <= _MAX_VALUE and _NAME.fullmatch(value)
            ):
                found[key] = value
        link = source.get("href", source.get(_XLINK_HREF, "")).strip()
        if len(link) <= _MAX_VALUE and _LOCAL_LINK.fullmatch(link):
            found["href"] = link
        # CSS wins over an attribute. The output needs no CSS, so it has none.
        return found | self._styles.of(source, name)


def _check_growth(root: Element) -> None:
    """Follows each link as a browser does. A small file can draw millions of elements."""
    targets: dict[str, Element] = {}
    for element in root.iter():
        targets.setdefault(element.get("id", ""), element)
    visits = 0
    waiting = [root]
    while waiting:
        element = waiting.pop()
        visits += 1
        if visits > _MAX_VISITS:  # A link to a parent also ends here.
            raise _invalid("This SVG file is too complex.")
        waiting.extend(element)
        for key, value in element.items():
            link = _LOCAL_LINK.fullmatch(value) if key == "href" else _LOCAL_URL.fullmatch(value)
            if link and link[1] in targets:
                waiting.append(targets[link[1]])


def _clean_svg(data: bytes) -> bytes:
    try:
        # This refuses entities. It does not read an external document type.
        source: Element = fromstring(data)
    except (SyntaxError, ValueError, LookupError):
        raise _invalid("This file is not a PNG, JPEG, WebP or SVG image.") from None
    if source.tag != f"{{{_SVG}}}svg":
        raise _invalid("This file is not a PNG, JPEG, WebP or SVG image.")
    root = _SvgCopy(source).root
    _check_growth(root)
    return tostring(root, encoding="unicode").encode()


# Colours


def _luminance(color: str) -> float:
    channels = [int(color[start : start + 2], 16) / 255 for start in (1, 3, 5)]
    red, green, blue = (
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
        for value in channels
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(a: str, b: str) -> float:
    """The WCAG contrast of two #rrggbb colours, from 1 to 21."""
    dark, light = sorted((_luminance(a), _luminance(b)))
    return (light + 0.05) / (dark + 0.05)
