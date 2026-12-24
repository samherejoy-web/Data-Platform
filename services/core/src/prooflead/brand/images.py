"""Makes an uploaded logo safe. Treat every byte of the upload as hostile.

A raster file is decoded and encoded again, so only its pixels stay.
An SVG file is written again from an allow-list, so a part that we do not know goes away.
"""

import codecs
import io
import re
import warnings
from dataclasses import dataclass
from xml.etree.ElementTree import Element, SubElement, tostring

from defusedxml.ElementTree import fromstring
from PIL import Image, ImageOps

from prooflead.errors import ApiError

MAX_BYTES = 512 * 1024
MAX_SIDE = 4096
MAX_OUTPUT_BYTES = 2 * 1024 * 1024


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
    if len(content) > MAX_OUTPUT_BYTES:
        raise _invalid("This image is too large after the server cleans it. Use a simpler one.")
    return CleanImage(content, CONTENT_TYPES[extension], extension)


# Raster files


def _clean_raster(data: bytes) -> tuple[bytes, str]:
    try:
        # The open image has a large decoder. It is gone when _decode returns.
        if decoded := _decode(data):
            return _encode(*decoded)
    except Image.DecompressionBombError:
        pass  # Pillow refuses the size before we can read it.
    except Exception:
        # Pillow raises many error types for a broken file.
        raise _invalid("This file is not a usable image.") from None
    raise _invalid(f"An image can have at most {MAX_SIDE} pixels on one side.")


def _decode(data: bytes) -> tuple[Image.Image, str | None] | None:
    """The first frame without metadata, and the format. None if the image is too large."""
    with warnings.catch_warnings():
        # Pillow warns about a large size. We refuse that size with our own message.
        warnings.simplefilter("ignore")
        # This reads only the header. The formats that are not in the list stay closed.
        opened = Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP"))
    with opened as image:
        # An MPO file is a JPEG file with more pictures after the first one.
        kind = "JPEG" if image.format == "MPO" else image.format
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
_MAX_VALUE = 1_000
_MAX_NAMESPACES = 100

_ELEMENTS = frozenset(
    "svg g switch defs symbol use path rect circle ellipse line polyline polygon text tspan"
    " linearGradient radialGradient stop clipPath mask".split()
)
_TEXT_ELEMENTS = frozenset({"text", "tspan"})
# A shape without its main attribute draws nothing.
_SHAPES = {
    "path": "d",
    "polygon": "points",
    "polyline": "points",
    "rect": "width",
    "circle": "r",
    "ellipse": None,
    "line": None,
}
# A browser draws the content of these only if a link names them.
_HIDDEN = frozenset("defs symbol clipPath mask linearGradient radialGradient".split())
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

_TOO_COMPLEX = "This SVG file is too complex."
_NOT_AN_IMAGE = "This file is not a PNG, JPEG, WebP or SVG image."

_ID = r"[A-Za-z_][A-Za-z0-9_.-]*"
_NAME = re.compile(_ID)
_LOCAL_LINK = re.compile(rf"#({_ID})")
_LOCAL_URL = re.compile(rf"url\(\s*[\"']?#({_ID})[\"']?\s*\)")
_SHAPE = re.compile(r"[0-9A-Za-z\s.,+-]*", re.ASCII)
_LONG_NAMESPACE = re.compile(r"""xmlns[^=]*=\s*(?:"[^"]{200}|'[^']{200})""")
# No colon, slash, quote or backslash. So there is no address and no CSS escape.
_PLAIN = re.compile(r"[A-Za-z0-9_\s#%.,+()-]*", re.ASCII)
_SELECTOR = re.compile(r"[.#]?[A-Za-z_][A-Za-z0-9_-]*")

_Declarations = dict[str, str]


def _clean_value(value: str) -> str | None:
    """The value of a style or position, or None if it is not safe."""
    value = value.strip()
    if len(value) > _MAX_VALUE:
        return None
    if link := _LOCAL_URL.match(value):
        # A colour can follow, for a browser that does not find the link.
        fallback = _clean_plain(value[link.end() :].strip())
        return f"url(#{link[1]}) {fallback}" if fallback else f"url(#{link[1]})"
    return _clean_plain(value)


def _clean_plain(value: str) -> str | None:
    if not _PLAIN.fullmatch(value):
        return None
    for before in value.split("(")[:-1]:
        words = re.split(r"[\s,)]", before.rstrip())
        if words[-1].lower() not in _FUNCTIONS:
            return None
    return value


def _without_important(value: str) -> str:
    value = value.strip()
    if value.lower().endswith("important"):
        before = value[: -len("important")].rstrip()
        if before.endswith("!"):
            return before[:-1]
    return value


def _declarations(css: str) -> _Declarations:
    found = {}
    for item in css.split(";"):
        name, _, value = item.partition(":")
        name = name.strip().lower()
        if name in _STYLE_ATTRIBUTES and (clean := _clean_value(_without_important(value))):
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
        css = "\n".join(item.text or "" for item in root.iter(f"{{{_SVG}}}style"))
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
        of_id = self._rules.get(f"#{source.get('id', '')}", {})
        found |= {key: value for key, (_, value) in of_id.items()}
        return found | _declarations(_without_comments(source.get("style", "")))


class _SvgCopy:
    """Copies the safe elements and attributes of an SVG tree."""

    def __init__(self, root: Element) -> None:
        self._styles = _Styles(root)
        self._characters = 0
        # With a plain attribute the namespace needs no prefix.
        self.root = Element("svg", {"xmlns": _SVG})
        self._fill(self.root, root, "svg")

    def _count(self, *texts: str) -> None:
        self._characters += sum(map(len, texts))
        if self._characters > MAX_OUTPUT_BYTES:
            raise _invalid(_TOO_COMPLEX)

    def _fill(self, target: Element, source: Element, name: str) -> None:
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
            self._fill(copy, child, child_name)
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


def _links(element: Element) -> list[str]:
    found = []
    for key, value in element.items():
        link = _LOCAL_LINK.fullmatch(value) if key == "href" else _LOCAL_URL.match(value)
        if link:
            found.append(link[1])
    return found


def _check_drawing(root: Element) -> None:
    """Follows each link as a browser does. A small file can draw millions of elements."""
    targets: dict[str, Element] = {}
    for element in root.iter():
        targets.setdefault(element.get("id", ""), element)
    # For each element: the elements that its links name.
    linked = {
        element: [targets[name] for name in _links(element) if name in targets]
        for element in root.iter()
    }
    visits = 1
    waiting = [root]
    while waiting:
        element = waiting.pop()
        # Count before the list grows, so that the list also has a limit.
        visits += len(element) + len(linked[element])
        if visits > _MAX_VISITS:  # A link to a parent also ends here.
            raise _invalid(_TOO_COMPLEX)
        waiting.extend(element)
        waiting.extend(linked[element])
    if not _draws(root, linked):
        raise _invalid("This SVG file has nothing to draw.")


def _has_own_text(element: Element) -> bool:
    """The text of the element itself. The loop in _draws visits a tspan on its own."""
    texts = [element.text, *(child.tail for child in element)]
    return any(text and not text.isspace() for text in texts)


def _draws(root: Element, linked: dict[Element, list[Element]]) -> bool:
    """Looks at each element one time only, because many links can name one large element."""
    seen: set[Element] = set()
    shown_symbols: set[Element] = set()
    waiting = [root]
    while waiting:
        element = waiting.pop()
        if element in seen:
            continue
        seen.add(element)
        if element.tag in _SHAPES:
            attribute = _SHAPES[element.tag]
            if attribute is None or element.get(attribute, "").strip():
                return True
        elif element.tag in _TEXT_ELEMENTS and _has_own_text(element):
            return True
        elif element.tag == "use":
            for target in linked[element]:
                # A link shows the content of a symbol. It does not show other hidden elements.
                if target.tag != "symbol":
                    waiting.append(target)
                elif target not in shown_symbols:
                    shown_symbols.add(target)
                    waiting.extend(target)
        if element.tag not in _HIDDEN:
            waiting.extend(element)
    return False


def _parse_svg(data: bytes) -> Element:
    """The tree of a file that is not too complex. All later steps depend on these limits."""
    try:
        utf_16 = data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
        # The parser gets text. So it reads the same characters as the checks here.
        text = data.decode("utf-16" if utf_16 else "utf-8-sig")
    except UnicodeDecodeError:
        raise _invalid(_NOT_AN_IMAGE) from None
    # The parser copies a namespace address into each name, and a default value of the
    # document type into each element. Both can use much memory, so check them first.
    if text.count("xmlns") > _MAX_NAMESPACES or "<!ATTLIST" in text:
        raise _invalid(_TOO_COMPLEX)
    if _LONG_NAMESPACE.search(text):
        raise _invalid(_TOO_COMPLEX)
    try:
        # This refuses entities. It does not read an external document type.
        root: Element = fromstring(text)
    except (SyntaxError, ValueError):
        raise _invalid(_NOT_AN_IMAGE) from None
    if root.tag != f"{{{_SVG}}}svg":
        raise _invalid(_NOT_AN_IMAGE)
    count = 0
    level = [root]
    for _ in range(_MAX_DEPTH):
        count += len(level)
        level = [child for element in level for child in element]
    if level or count > _MAX_ELEMENTS:
        raise _invalid(_TOO_COMPLEX)
    if any(len(style) for style in root.iter(f"{{{_SVG}}}style")):
        raise _invalid("A style element of this SVG file contains other elements.")
    return root


def _clean_svg(data: bytes) -> bytes:
    root = _SvgCopy(_parse_svg(data)).root
    _check_drawing(root)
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
