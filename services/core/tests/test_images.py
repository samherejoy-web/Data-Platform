import io
import random
import re
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zlib

import pytest
from PIL import Image, PngImagePlugin

from prooflead.brand.images import MAX_BYTES, CleanImage, clean_logo, contrast
from prooflead.errors import ApiError

SVG = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"
PATH = '<path d="M0 0h10v10z" fill="#ff8d6b"/>'


def svg(content: str, attributes: str = "") -> bytes:
    return (
        f'<svg xmlns="{SVG}" xmlns:xlink="{XLINK}" viewBox="0 0 10 10" {attributes}>{content}</svg>'
    ).encode()


def raster(image: Image.Image, kind: str = "PNG", **options: object) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, kind, **options)
    return buffer.getvalue()


def opened(clean: CleanImage) -> Image.Image:
    image = Image.open(io.BytesIO(clean.data))
    image.load()
    return image


def assert_rejected(data: bytes, message: str = "") -> None:
    with pytest.raises(ApiError) as caught:
        clean_logo(data)
    assert (caught.value.status, caught.value.code) == (422, "invalid_image")
    assert message in caught.value.message


def local(name: str) -> str:
    return name.rpartition("}")[2]


# SVG


@pytest.mark.parametrize(
    "data",
    [
        svg(PATH + "<script>alert(1)</script>"),
        svg(PATH + '<script href="https://evil.example/x.js"/>'),
        svg(PATH, 'onload="alert(1)"'),
        svg(PATH + '<g OnClick="alert(1)"/>'),
        svg(PATH + '<foreignObject><p xmlns="http://www.w3.org/1999/xhtml">x</p></foreignObject>'),
        svg(PATH + '<a href="javascript:alert(1)"><path d="M0 0"/></a>'),
        svg(PATH + '<use xlink:href="javascript:alert(1)"/>'),
        svg(PATH + '<use href="https://evil.example/x.svg#a"/>'),
        svg(PATH + '<use href="//evil.example/x.svg#a"/>'),
        svg(PATH + '<use href="data:image/svg+xml;base64,PHN2Zy8+#a"/>'),
        svg(PATH + '<image href="https://evil.example/x.png" width="1" height="1"/>'),
        svg(PATH + '<path d="M0 0" fill="url(https://evil.example/x)"/>'),
        svg(PATH + '<path d="M0 0" style="fill:url(http://evil.example/x)"/>'),
        svg(PATH + '<path d="M0 0" style="fill:u\\72l(http://evil.example/x)"/>'),
        svg(PATH + '<path d="M0 0" style="fill:ur/**/l(http://evil.example/x)"/>'),
        svg(PATH + "<style>path{fill:url(http://evil.example/x)}</style>"),
        svg(PATH + "<style>@import 'http://evil.example/x.css';</style>"),
        svg(PATH + "<style>@font-face{src:url(http://evil.example/x)}</style>"),
        svg(PATH + '<animate attributeName="href" to="javascript:alert(1)"/>'),
        svg(PATH + '<set attributeName="onload" to="alert(1)"/>'),
        svg(PATH + "<!-- <script>alert(1)</script> --><?php evil ?>"),
        b'<?xml-stylesheet href="http://evil.example/x.css"?>' + svg(PATH),
        svg(PATH + '<h:script xmlns:h="http://www.w3.org/1999/xhtml">alert(1)</h:script>'),
        svg(PATH + '<g xml:base="https://evil.example/"/>'),
        b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://evil.example/svg.dtd">'
        + svg(PATH),
    ],
)
def test_the_dangerous_parts_of_an_svg_go_away(data: bytes) -> None:
    clean = clean_logo(data)

    text = clean.data.decode()
    assert not re.search(
        r"script|\son|foreign|evil|import|animate|<set|<style|style=|base|data:|<!|<\?|alert",
        text,
        re.IGNORECASE,
    )
    root = ET.fromstring(clean.data)  # noqa: S314 - our own output
    assert root.tag == f"{{{SVG}}}svg"
    paths = [item for item in root.iter() if local(item.tag) == "path"]
    assert paths[0].attrib == {"d": "M0 0h10v10z", "fill": "#ff8d6b"}


@pytest.mark.parametrize(
    "data",
    [
        b'<!DOCTYPE svg [<!ENTITY a "x">]>' + svg("<text>&a;</text>"),
        b'<!DOCTYPE svg [<!ENTITY a SYSTEM "file:///etc/passwd">]>' + svg("<text>&a;</text>"),
        b'<!DOCTYPE svg [<!ENTITY % a SYSTEM "http://evil.example/x">%a;]>' + svg(PATH),
        b"<!DOCTYPE html><html><body>Hello</body></html>",
        b"<html><body><svg xmlns='http://www.w3.org/2000/svg'/></body></html>",
        b"<svg><path d='M0 0'/></svg>",  # Without the namespace a browser shows nothing.
        svg(PATH)[:-3],
        svg(PATH).decode().replace("10", "\u00e9").encode("latin-1"),
        b"",
        b"plain text",
        b"GIF89a" + bytes(50),
        b"%PDF-1.7",
    ],
)
def test_files_that_are_not_safe_images_are_rejected(data: bytes) -> None:
    assert_rejected(data)


def test_a_normal_svg_stays_usable() -> None:
    clean = clean_logo(
        svg(
            '<defs><linearGradient id="a" x1="0" x2="1" gradientUnits="userSpaceOnUse">'
            '<stop offset="0" stop-color="#ff8d6b"/><stop offset="100%" stop-color="red"/>'
            '</linearGradient><linearGradient id="b" xlink:href="#a"/>'
            '<clipPath id="c"><rect width="10" height="10" rx="2"/></clipPath></defs>'
            '<g clip-path="url(#c)" transform="translate(1 1) rotate(45)">'
            '<path d="M0,0 L1e-3-2.5 A1 1 0 01 2 2Z" fill="url(\'#b\')" fill-rule="evenodd"/>'
            '<circle cx="5" cy="5" r="2" stroke="rgba(1, 2, 3, .5)" stroke-width="0.5"/></g>'
            '<text x="1" y="2" font-size="3">A &amp; B <tspan>C</tspan> D</text>',
            'width="10" height="10"',
        )
    )

    assert (clean.content_type, clean.extension) == ("image/svg+xml", "svg")
    root = ET.fromstring(clean.data)  # noqa: S314 - our own output
    found = {local(item.tag): item for item in root.iter()}
    assert root.attrib == {"viewBox": "0 0 10 10", "width": "10", "height": "10"}
    assert found["path"].attrib == {
        "d": "M0,0 L1e-3-2.5 A1 1 0 01 2 2Z",
        "fill": "url(#b)",
        "fill-rule": "evenodd",
    }
    assert found["g"].attrib == {
        "clip-path": "url(#c)",
        "transform": "translate(1 1) rotate(45)",
    }
    assert found["linearGradient"].attrib == {"id": "b", "href": "#a"}
    assert found["stop"].attrib == {"offset": "100%", "stop-color": "red"}
    assert found["circle"].get("stroke") == "rgba(1, 2, 3, .5)"
    assert "".join(found["text"].itertext()) == "A & B C D"


def test_simple_css_becomes_attributes() -> None:
    """Illustrator writes the colours of a logo in a style element."""
    clean = clean_logo(
        svg(
            "<defs><style>/* c */ .a,.b{fill:#111;stroke:none} .b{fill:url(#g)}"
            " path{fill:blue;opacity:.5} #i{fill:#222}</style></defs>"
            '<path class="b a" d="M1 1" fill="green"/><path id="i" class="a" d="M2 2"/>'
            '<path id="i2" class="a" style="fill: #333; stroke : red" d="M3 3"/>'
        )
    )

    root = ET.fromstring(clean.data)  # noqa: S314 - our own output
    first, second, third = (item for item in root.iter() if local(item.tag) == "path")
    assert first.attrib == {"d": "M1 1", "fill": "url(#g)", "stroke": "none", "opacity": ".5"}
    assert second.get("fill") == "#222"
    assert (third.get("fill"), third.get("stroke")) == ("#333", "red")


def nested_uses() -> bytes:
    levels = "".join(
        f'<g id="l{n}">' + f'<use href="#l{n - 1}"/>' * 10 + "</g>" for n in range(1, 10)
    )
    return svg(f'<g id="l0">{PATH}</g>{levels}')


def three_levels_of_uses(target: str, count: int = 35) -> bytes:
    """Links to `target` (with the ID l0) count ** 3 times."""
    levels = "".join(
        f'<g id="l{n}">' + f'<use href="#l{n - 1}"/>' * count + "</g>" for n in range(1, 4)
    )
    return svg(target + levels)


def nested_masks_from_css() -> bytes:
    rules = "".join(f".m{n}{{mask:url(#l{n})}}" for n in range(9))
    masks = "".join(
        f'<mask id="l{n}">' + f'<path class="m{n - 1}" d="M0 0"/>' * 10 + "</mask>"
        for n in range(1, 10)
    )
    return svg(f'<style>{rules}</style><mask id="l0">{PATH}</mask>{masks}<g mask="url(#l9)"/>')


LONG_NAME = "x" * 200_000

# A child process cleans the file. It can use 128 MB more than an idle process.
CLEAN_WITH_LITTLE_MEMORY = """
import resource, sys
from prooflead.brand.images import clean_logo
from prooflead.errors import ApiError
data = sys.stdin.buffer.read()
with open("/proc/self/statm") as file:
    limit = int(file.read().split()[0]) * resource.getpagesize() + 128 * 1024 * 1024
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
try:
    clean_logo(data)
except ApiError as error:
    print(error.code)
else:
    print("accepted")
"""


def clean_in_child(data: bytes) -> str:
    result = subprocess.run(  # noqa: S603 - a fixed program
        [sys.executable, "-c", CLEAN_WITH_LITTLE_MEMORY],
        input=data,
        capture_output=True,
        timeout=20,
    )
    return result.stdout.decode().strip() or result.stderr.decode()[-300:]


@pytest.mark.parametrize(
    "data",
    [
        nested_uses(),
        nested_masks_from_css(),
        svg('<g id="a"><use href="#a"/></g>'),
        svg("<g>" * 40_000 + "</g>" * 40_000),
        svg("<g/>" * 60_000),
        svg("<style>" + "a," * 200_000 + "a{fill:red}</style>" + PATH),
        svg(
            "<style>.a{" + "".join(f"{p}:{'1' * 900};" for p in ("fill", "stroke", "color"))
            + "}</style>" + '<g class="a"/>' * 4_000
        ),
        svg("<style>a" * 25_000 + "</style>" * 25_000 + PATH),
        svg("<style>" * 40 + "a" * 400_000 + "</style>" * 40 + PATH),
        svg(PATH + "<style><g/></style>"),
        svg(PATH + f'<g xmlns="{LONG_NAME}">' + "".join(f"<a{n}/>" for n in range(4_000)) + "</g>"),
        svg(PATH + f'<g xmlns:p="{LONG_NAME}" '
            + " ".join(f'p:a{n}=""' for n in range(4_000)) + "/>"),
        svg(PATH + "".join(f'<g xmlns:p{n}="u"/>' for n in range(4_000))),
        f'<!DOCTYPE svg [<!ATTLIST g class CDATA "{LONG_NAME}">]>'.encode()
        + svg(PATH + "<g/>" * 4_000),
        svg("<style>.a{fill:" + "1" * 990 + "}</style>" + '<path class="a" d="M0 0"/>' * 3_000),
        three_levels_of_uses(f'<text id="l0">{chr(0x2003) * 163_000}</text>'),
        three_levels_of_uses(f'<path id="l0" d="{" " * 490_000}"/>'),
        three_levels_of_uses(f'<defs><path id="l0" d="{" " * 490_000}"/></defs>', 21),
        svg('<g id="a">' + '<use href="#a"/>' * 4_900 + "</g>"),
        svg('<symbol id="a">' + "<g/>" * 2_400 + "</symbol>" + '<use href="#a"/>' * 2_400),
        svg(PATH + "<g " + "xmlns " * 100 + "=" + " " * 480_000 + "/>"),
    ],
    ids=["uses", "masks", "cycle", "deep", "many", "selectors", "css-copies", "deep-styles",
         "nested-styles", "style-child", "namespace-elements", "namespace-attributes",
         "many-namespaces", "default-attributes", "long-output", "space-text", "space-path",
         "space-path-defs",
         "wide-cycle", "wide-symbol", "namespace-spaces"],
)  # fmt: skip
def test_an_svg_that_grows_is_rejected_quickly(data: bytes) -> None:
    assert len(data) <= MAX_BYTES
    started = time.monotonic()

    assert clean_in_child(data) == "invalid_image"

    assert time.monotonic() - started < 4


@pytest.mark.parametrize(
    "data",
    [
        svg("<style>" + "a" * 500_000 + "</style>" + PATH),
        svg("<style>" + "/*" * 250_000 + "</style>" + PATH),
        svg(f'<path d="{"1" * 500_000}"/>'),
        svg(f'<path fill="{"a" * 500_000}" d="M0 0"/>'),
        svg(f'<path fill="url({" " * 500_000}" d="M0 0"/>'),
        svg(f'<path id="{"a" * 500_000}!" d="M0 0"/>'),
        svg(f'<path d="M0 0" class="{"a " * 250_000}"/>'),
        svg(
            "<style>"
            + ".a{fill:#111;stroke:#222}" * 4_900
            + "</style>"
            + PATH
            + '<g class="a"/>' * 4_900
        ),
        svg(PATH + '<g fill="#111" stroke="#222" color="#333" opacity="1" mask="none"/>' * 4_900),
    ],
)
def test_long_values_do_not_slow_the_cleaner(data: bytes) -> None:
    started = time.monotonic()

    clean_logo(data)

    assert time.monotonic() - started < 3


def drawn(content: str) -> dict[str, str]:
    """The attributes of the last path in the output."""
    root = ET.fromstring(clean_logo(svg(content)).data)  # noqa: S314 - our own output
    return [item for item in root.iter() if local(item.tag) == "path"][-1].attrib


def test_an_important_mark_does_not_lose_the_colour() -> None:
    assert drawn('<style>.a{fill:#111 !important}</style><path class="a" d="M0 0"/>') == {
        "d": "M0 0",
        "fill": "#111",
    }
    assert drawn('<path style="fill:url(#g)! IMPORTANT" d="M0 0"/>')["fill"] == "url(#g)"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("url(#g) #ff0000", "url(#g) #ff0000"),
        ("url('#g') none", "url(#g) none"),
        ("url(#g) rgb(1, 2, 3)", "url(#g) rgb(1, 2, 3)"),
        ("url(#g) url(https://evil.example/x)", "url(#g)"),
    ],
)
def test_a_gradient_keeps_its_fallback_colour(value: str, expected: str) -> None:
    assert drawn(f'<path fill="{value}" d="M0 0"/>')["fill"] == expected


def test_a_link_with_a_fallback_counts_as_growth() -> None:
    masks = "".join(
        f'<mask id="l{n}">' + f'<path mask="url(#l{n - 1}) none" d="M0 0"/>' * 10 + "</mask>"
        for n in range(1, 10)
    )
    assert_rejected(svg(f'<mask id="l0">{PATH}</mask>{masks}<g mask="url(#l9) none">{PATH}</g>'))


def test_the_children_of_a_switch_stay() -> None:
    """Illustrator puts the whole logo in a switch."""
    content = f'<switch><foreignObject width="1" height="1"/><g>{PATH}</g></switch>'

    assert drawn(content)["fill"] == "#ff8d6b"
    assert b"foreignObject" not in clean_logo(svg(content)).data


@pytest.mark.parametrize(
    "content",
    [
        "",
        "<g/>",
        "<script>alert(1)</script>",
        '<image href="data:image/png;base64,AAAA" width="1" height="1"/>',
        "<path/>",
        "<text> </text>",
        f"<defs>{PATH}</defs>",
        f'<symbol id="a">{PATH}</symbol>',
        '<use href="#nothing"/>',
        '<defs><g id="a"/></defs><use href="#a"/>',
    ],
)
def test_an_svg_with_nothing_to_draw_is_rejected(content: str) -> None:
    assert_rejected(svg(content), "nothing to draw")


@pytest.mark.parametrize(
    "content",
    [
        '<rect width="1" height="1"/>',
        '<circle r="1"/>',
        '<line x2="1"/>',
        '<polygon points="0,0 1,1 1,0"/>',
        "<text>A</text>",
        "<text><tspan>A</tspan></text>",
        f'<symbol id="a">{PATH}</symbol><use href="#a"/>',
        f'<defs><g id="a">{PATH}</g></defs><g><use href="#a"/></g>',
    ],
)
def test_an_svg_with_a_shape_is_accepted(content: str) -> None:
    clean_logo(svg(content))


def test_a_utf_16_svg_is_accepted() -> None:
    clean_logo(svg(PATH).decode().encode("utf-16"))


# Raster files


def noise(width: int, height: int) -> Image.Image:
    return Image.frombytes("RGB", (width, height), random.Random(1).randbytes(width * height * 3))  # noqa: S311


def test_an_output_over_2_mb_is_rejected() -> None:
    assert_rejected(raster(noise(1_000, 1_000)), "too large")
    clean_logo(raster(noise(500, 500)))


def test_a_jpeg_with_several_pictures_stays_a_jpeg() -> None:
    pictures = [Image.new("RGB", (4, 4), color) for color in ("#ff0000", "#0000ff")]
    data = raster(pictures[0], "MPO", save_all=True, append_images=pictures[1:])
    assert Image.open(io.BytesIO(data)).format == "MPO"

    clean = clean_logo(data)

    assert (clean.content_type, clean.extension) == ("image/jpeg", "jpg")
    image = opened(clean)
    assert (image.format, getattr(image, "n_frames", 1)) == ("JPEG", 1)
    pixel = image.getpixel((1, 1))
    assert isinstance(pixel, tuple)
    assert pixel[0] > 200


@pytest.mark.parametrize(
    ("kind", "content_type", "extension"),
    [("PNG", "image/png", "png"), ("JPEG", "image/jpeg", "jpg"), ("WEBP", "image/webp", "webp")],
)
def test_raster_files_are_encoded_again(kind: str, content_type: str, extension: str) -> None:
    data = raster(Image.new("RGB", (30, 20), "#ff8d6b"), kind) + b"<script>alert(1)</script>"

    clean = clean_logo(data)

    assert (clean.content_type, clean.extension) == (content_type, extension)
    assert b"script" not in clean.data
    image = opened(clean)
    assert (image.format, image.size) == (kind, (30, 20))


@pytest.mark.parametrize("kind", ["PNG", "WEBP"])
def test_a_raster_file_keeps_its_transparency(kind: str) -> None:
    clean = clean_logo(raster(Image.new("RGBA", (4, 4), (255, 0, 0, 0)), kind))

    pixel = opened(clean).convert("RGBA").getpixel((1, 1))
    assert isinstance(pixel, tuple)
    assert pixel[3] == 0


def test_a_palette_png_keeps_its_transparency() -> None:
    image = Image.new("P", (4, 4), 0)
    image.putpalette([255, 0, 0, 0, 0, 255])

    pixel = opened(clean_logo(raster(image, transparency=0))).getpixel((1, 1))

    assert pixel == (255, 0, 0, 0)


@pytest.mark.parametrize("mode", ["1", "L", "LA", "I;16"])
def test_grey_png_files_are_accepted(mode: str) -> None:
    assert opened(clean_logo(raster(Image.new(mode, (4, 4))))).size == (4, 4)


def test_a_cmyk_jpeg_becomes_rgb() -> None:
    assert opened(clean_logo(raster(Image.new("CMYK", (4, 4)), "JPEG"))).mode == "RGB"


def test_metadata_goes_away() -> None:
    text = PngImagePlugin.PngInfo()
    text.add_text("Author", "secret-author")
    exif = Image.Exif()
    exif[0x010E] = "secret-exif"
    image = Image.new("RGB", (4, 4))

    for data in (
        raster(image, pnginfo=text, icc_profile=b"secret-profile", exif=exif),
        raster(image, "JPEG", comment=b"secret-comment", icc_profile=b"secret-profile", exif=exif),
        raster(image, "WEBP", icc_profile=b"secret-profile", exif=exif),
    ):
        assert b"secret" not in clean_logo(data).data
        assert set(opened(clean_logo(data)).info) <= {"jfif", "jfif_version", "jfif_unit",
            "jfif_density", "loop", "background", "timestamp", "duration"}  # fmt: skip


def test_a_turned_photo_stays_upright() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # The camera was turned by 90 degrees.

    assert opened(clean_logo(raster(Image.new("RGB", (30, 20)), "JPEG", exif=exif))).size == (
        20,
        30,
    )


@pytest.mark.parametrize("kind", ["PNG", "WEBP"])
def test_an_animated_image_keeps_only_its_first_frame(kind: str) -> None:
    frames = [Image.new("RGB", (4, 4), color) for color in ("#ff0000", "#0000ff")]
    data = raster(frames[0], kind, save_all=True, append_images=frames[1:], lossless=True)
    assert getattr(Image.open(io.BytesIO(data)), "n_frames", 1) == 2

    image = opened(clean_logo(data))

    assert getattr(image, "n_frames", 1) == 1
    pixel = image.convert("RGB").getpixel((1, 1))
    assert isinstance(pixel, tuple)
    assert pixel[0] > 200


@pytest.mark.parametrize("kind", ["PNG", "JPEG", "WEBP"])
@pytest.mark.parametrize("size", [(4097, 1), (1, 4097)])
def test_a_side_over_4096_pixels_is_rejected(kind: str, size: tuple[int, int]) -> None:
    assert_rejected(raster(Image.new("RGB", size), kind))


def test_a_side_of_4096_pixels_is_accepted() -> None:
    assert opened(clean_logo(raster(Image.new("RGB", (4096, 1))))).size == (4096, 1)


def big_png(width: int, height: int) -> bytes:
    def chunk(name: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    # The pixel data is not valid. A decode would find that, so the size check must be first.
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", b"x") + chunk(b"IEND", b"")
    )


@pytest.mark.parametrize("side", [5_000, 12_000, 60_000])
def test_a_large_image_is_rejected_before_the_decode(
    side: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_decode(*args: object) -> None:
        pytest.fail("the image was decoded")

    monkeypatch.setattr("PIL.ImageFile.ImageFile.load", no_decode)
    assert_rejected(big_png(side, side), "4096 pixels")


def test_a_broken_raster_file_is_rejected() -> None:
    assert_rejected(raster(Image.new("RGB", (100, 100), "red"))[:60])
    assert_rejected(b"\x89PNG\r\n\x1a\n<html><script>alert(1)</script></html>")
    assert_rejected(b"RIFF\x00\x00\x00\x00WAVE" + bytes(50))


def test_random_changes_give_an_image_or_a_clean_refusal() -> None:
    generator = random.Random(6)  # noqa: S311 - the test must repeat
    image = Image.effect_noise((32, 32), 50).convert("RGB")
    for source in (*(raster(image, kind) for kind in ("PNG", "JPEG", "WEBP")), nested_uses()):
        for _ in range(150):
            data = bytearray(source)
            for _ in range(generator.randint(1, 8)):
                data[generator.randrange(len(data))] = generator.randrange(256)
            try:
                clean_logo(bytes(data))
            except ApiError as error:
                assert error.code == "invalid_image"


# Contrast


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("#000000", "#ffffff", 21),
        ("#ffffff", "#000000", 21),
        ("#ff8d6b", "#ff8d6b", 1),
        ("#767676", "#ffffff", 4.54),
        ("#777777", "#FFFFFF", 4.48),
    ],
)
def test_contrast(a: str, b: str, expected: float) -> None:
    assert contrast(a, b) == pytest.approx(expected, abs=0.005)
