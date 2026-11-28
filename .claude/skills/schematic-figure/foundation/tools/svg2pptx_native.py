"""Convert the SVG of a figure into a PowerPoint deck of NATIVE objects.

Every <text> becomes one text box with live text. Rectangles, ellipses and lines become preset shapes. Polygons and
paths become freeform shapes (custGeom). SVG groups become PowerPoint groups. Fills, strokes, dashes, opacity,
linear and radial gradients and drop shadows become PowerPoint formats. Any person in any app can click a label,
retype it, move a shape or recolour it.

python tools/svg2pptx_native.py out.pptx fig.svg [fig2.svg ...]
python tools/svg2pptx_native.py --theme-color currentColor=tx1 out.pptx icon.svg   (that paint follows the theme)
python tools/svg2pptx.py --native out.pptx fig.svg fig.png [fig2.svg fig2.png ...]    (same result, PNG not read)

The figure is fitted inside the 16:9 slide (338.7 x 190.5 mm), centred and never stretched. A 16:9 figure fills it.
One SVG user unit is one point, as the engine draws. The converter reads the SVG elements that the engine writes:
g, rect, circle, ellipse, line, polyline, polygon, path, text, tspan, textPath, image, use, symbol, nested svg,
switch, markers, a <style> sheet with simple selectors, and the defs for gradients, filters, patterns and clip paths.
Clip paths are applied by cutting the geometry; markers are drawn from their own geometry. An unknown element is
skipped and counted. It never fails the conversion.

What PowerPoint cannot hold is dropped or approximated, and the script prints a count for each kind: warn lists
what is visibly lost (masks, glow and other filters, clips on text, CSS rules it cannot match, blend modes, ...),
approx what is drawn close but not exact (patterns as a solid colour, group opacity pushed down to each child,
elliptical radial gradients, text on a curved path as straight text along the chord, ...).
"""
import base64
import colorsys
import copy
import io
import math
import os
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import unquote
from xml.sax.saxutils import escape, quoteattr

from lxml import etree

HERE = Path(__file__).resolve().parent
SVGNS = 'http://www.w3.org/2000/svg'
XLINK = 'http://www.w3.org/1999/xlink'
NS_DECL = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
           'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
           'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
SLIDE_W_MM, SLIDE_H_MM = 338.7, 190.5
EMU_MM = 36000
EMU_PT = 12700
MAX_GROUP_DEPTH = 3          # a deeper group is flattened into its parent
# Text calibration, measured in PowerPoint for Mac: with 100 % line spacing the first baseline lies 0.9766 sizes
# below the box top, and a change of the spacing by p moves it by 0.3825 sizes per unit of p.
BASE_ASC = 0.9766
ASC_PER_P = 0.3825
SINGLE_LINE = 1.2            # PowerPoint's single line pitch, in font sizes
TEXT_NUDGE_EMU = 4400        # small text sat about 0.35 pt too high in PowerPoint, measured on the demos
SCRIPT_AUTO = 0.66          # PowerPoint draws a run with a baseline shift at this fraction of its sz (to measure)

BOLD = ('bold', 'bolder', '600', '700', '800', '900')
# properties that are not inherited but are read from the element's attributes: a style attribute or a <style> rule
# that sets them is copied onto the attribute first (see apply_css)
NOT_INHERITED = ('opacity', 'display', 'visibility', 'clip-path', 'mask', 'filter', 'vector-effect',
                 'mix-blend-mode', 'stop-color', 'stop-opacity', 'overflow', 'image-rendering')
INHERITED = ('fill', 'fill-opacity', 'stroke', 'stroke-opacity', 'stroke-width', 'stroke-linecap', 'stroke-linejoin',
             'stroke-dasharray', 'stroke-miterlimit', 'fill-rule', 'font-family', 'font-size', 'font-weight',
             'font-style', 'text-anchor', 'paint-order', 'letter-spacing', 'marker-start', 'marker-mid', 'marker-end',
             'text-decoration', 'dominant-baseline', 'font-variant', 'color', 'clip-rule', 'writing-mode',
             'stroke-dashoffset')
SCHEMES = ('bg1', 'tx1', 'bg2', 'tx2', 'accent1', 'accent2', 'accent3', 'accent4', 'accent5', 'accent6', 'hlink',
           'folHlink', 'dk1', 'lt1', 'dk2', 'lt2')
MARKED = ('path', 'line', 'polyline', 'polygon')     # the elements that draw markers (as browsers do)
SKIP_TAGS = {'defs', 'clipPath', 'mask', 'marker', 'symbol', 'pattern', 'style', 'title', 'desc', 'metadata',
             'linearGradient', 'radialGradient', 'filter', 'script'}

# The CSS colour keywords (CSS Color 4: the 147 SVG/X11 names and rebeccapurple)
NAMED = dict(kv.split(':') for kv in """
aliceblue:F0F8FF antiquewhite:FAEBD7 aqua:00FFFF aquamarine:7FFFD4 azure:F0FFFF beige:F5F5DC bisque:FFE4C4
black:000000 blanchedalmond:FFEBCD blue:0000FF blueviolet:8A2BE2 brown:A52A2A burlywood:DEB887 cadetblue:5F9EA0
chartreuse:7FFF00 chocolate:D2691E coral:FF7F50 cornflowerblue:6495ED cornsilk:FFF8DC crimson:DC143C cyan:00FFFF
darkblue:00008B darkcyan:008B8B darkgoldenrod:B8860B darkgray:A9A9A9 darkgreen:006400 darkgrey:A9A9A9
darkkhaki:BDB76B darkmagenta:8B008B darkolivegreen:556B2F darkorange:FF8C00 darkorchid:9932CC darkred:8B0000
darksalmon:E9967A darkseagreen:8FBC8F darkslateblue:483D8B darkslategray:2F4F4F darkslategrey:2F4F4F
darkturquoise:00CED1 darkviolet:9400D3 deeppink:FF1493 deepskyblue:00BFFF dimgray:696969 dimgrey:696969
dodgerblue:1E90FF firebrick:B22222 floralwhite:FFFAF0 forestgreen:228B22 fuchsia:FF00FF gainsboro:DCDCDC
ghostwhite:F8F8FF gold:FFD700 goldenrod:DAA520 gray:808080 grey:808080 green:008000 greenyellow:ADFF2F
honeydew:F0FFF0 hotpink:FF69B4 indianred:CD5C5C indigo:4B0082 ivory:FFFFF0 khaki:F0E68C lavender:E6E6FA
lavenderblush:FFF0F5 lawngreen:7CFC00 lemonchiffon:FFFACD lightblue:ADD8E6 lightcoral:F08080 lightcyan:E0FFFF
lightgoldenrodyellow:FAFAD2 lightgray:D3D3D3 lightgreen:90EE90 lightgrey:D3D3D3 lightpink:FFB6C1
lightsalmon:FFA07A lightseagreen:20B2AA lightskyblue:87CEFA lightslategray:778899 lightslategrey:778899
lightsteelblue:B0C4DE lightyellow:FFFFE0 lime:00FF00 limegreen:32CD32 linen:FAF0E6 magenta:FF00FF maroon:800000
mediumaquamarine:66CDAA mediumblue:0000CD mediumorchid:BA55D3 mediumpurple:9370DB mediumseagreen:3CB371
mediumslateblue:7B68EE mediumspringgreen:00FA9A mediumturquoise:48D1CC mediumvioletred:C71585
midnightblue:191970 mintcream:F5FFFA mistyrose:FFE4E1 moccasin:FFE4B5 navajowhite:FFDEAD navy:000080
oldlace:FDF5E6 olive:808000 olivedrab:6B8E23 orange:FFA500 orangered:FF4500 orchid:DA70D6 palegoldenrod:EEE8AA
palegreen:98FB98 paleturquoise:AFEEEE palevioletred:DB7093 papayawhip:FFEFD5 peachpuff:FFDAB9 peru:CD853F
pink:FFC0CB plum:DDA0DD powderblue:B0E0E6 purple:800080 rebeccapurple:663399 red:FF0000 rosybrown:BC8F8F
royalblue:4169E1 saddlebrown:8B4513 salmon:FA8072 sandybrown:F4A460 seagreen:2E8B57 seashell:FFF5EE
sienna:A0522D silver:C0C0C0 skyblue:87CEEB slateblue:6A5ACD slategray:708090 slategrey:708090 snow:FFFAFA
springgreen:00FF7F steelblue:4682B4 tan:D2B48C teal:008080 thistle:D8BFD8 tomato:FF6347 turquoise:40E0D0
violet:EE82EE wheat:F5DEB3 white:FFFFFF whitesmoke:F5F5F5 yellow:FFFF00 yellowgreen:9ACD32
""".split())
# CSS system colours, as browsers draw them on a light page
SYSTEM = {'canvas': 'FFFFFF', 'canvastext': '000000', 'linktext': '0000EE', 'visitedtext': '551A8B',
          'activetext': 'FF0000', 'buttonface': 'F0F0F0', 'buttontext': '000000', 'buttonborder': '767676',
          'field': 'FFFFFF', 'fieldtext': '000000', 'highlight': '3399FF', 'highlighttext': 'FFFFFF',
          'selecteditem': '3399FF', 'selecteditemtext': 'FFFFFF', 'mark': 'FFFF00', 'marktext': '000000',
          'graytext': '808080', 'accentcolor': '0075FF', 'accentcolortext': 'FFFFFF', 'window': 'FFFFFF',
          'windowtext': '000000', 'windowframe': '646464', 'buttonshadow': 'A0A0A0', 'threeddarkshadow': '696969',
          'buttonhighlight': 'FFFFFF', 'menu': 'F0F0F0', 'menutext': '000000', 'infobackground': 'FFFFE1',
          'infotext': '000000', 'scrollbar': 'C8C8C8', 'background': '6363CE', 'captiontext': '000000'}
# Paints parse_color could not read, counted by the converter (never drawn as black)
UNKNOWN_PAINT = Counter()


# ---- small helpers ---------------------------------------------------------------------------------------------
def local(tag):
    return etree.QName(tag).localname if isinstance(tag, str) else ''


def num(v, default=0.0):
    """Parse a number with an optional unit (px, pt, mm, %). A percent returns the fraction."""
    if v is None:
        return default
    v = str(v).strip()
    m = re.match(r'^([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(%|px|pt|mm|cm|in|em)?$', v)
    if not m:
        return default
    x = float(m.group(1))
    u = m.group(2)
    if u == '%':
        return x / 100.0
    return x * {'mm': 72 / 25.4, 'cm': 72 / 2.54, 'in': 72.0}.get(u, 1.0)


def mat_mul(m, n):
    """Return m x n: apply n first, then m. A matrix is (a, b, c, d, e, f) as in SVG."""
    return (m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1],
            m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
            m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5])


def mat_apply(m, x, y):
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def parse_transform(s):
    m = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    if not s:
        return m
    for name, args in re.findall(r'(\w+)\s*\(([^)]*)\)', s):
        a = [float(x) for x in re.findall(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?', args)]
        if name == 'translate':
            t = (1, 0, 0, 1, a[0], a[1] if len(a) > 1 else 0.0)
        elif name == 'scale':
            t = (a[0], 0, 0, a[1] if len(a) > 1 else a[0], 0, 0)
        elif name == 'rotate':
            c, sn = math.cos(math.radians(a[0])), math.sin(math.radians(a[0]))
            t = (c, sn, -sn, c, 0, 0)
            if len(a) >= 3:
                t = mat_mul(mat_mul((1, 0, 0, 1, a[1], a[2]), t), (1, 0, 0, 1, -a[1], -a[2]))
        elif name == 'matrix' and len(a) == 6:
            t = tuple(a)
        elif name == 'skewX':
            t = (1, 0, math.tan(math.radians(a[0])), 1, 0, 0)
        elif name == 'skewY':
            t = (1, math.tan(math.radians(a[0])), 0, 1, 0, 0)
        else:
            continue
        m = mat_mul(m, t)
    return m


def decompose(m):
    """Return (sx, sy, rot, shear_ok, flip). rot in radians, clockwise on screen."""
    sx = math.hypot(m[0], m[1])
    sy = math.hypot(m[2], m[3])
    det = m[0] * m[3] - m[1] * m[2]
    rot = math.atan2(m[1], m[0])
    dot = (m[0] * m[2] + m[1] * m[3]) / (sx * sy) if sx and sy else 0.0
    return sx, sy, rot, abs(dot) < 1e-4, det < 0


def parse_color(v):
    """Return (RRGGBB, alpha) or None for none/transparent. alpha in 0..1. A value it cannot read is None too, and is
    counted in UNKNOWN_PAINT (the converter reports it in warn)."""
    if v is None:
        return None
    v = v.strip()
    low = v.lower()
    if not v or low in ('none', 'transparent'):
        return None
    if v.startswith('scheme:'):
        return v, 1.0       # a theme colour chosen by the caller (see Converter.theme)
    if low.startswith('url('):
        return None         # a paint server, read by the caller
    if v.startswith('#'):
        h = v[1:]
        if re.match(r'^[0-9a-fA-F]+$', h) and len(h) in (3, 4, 6, 8):
            if len(h) in (3, 4):
                h = ''.join(c * 2 for c in h)
            return h[:6].upper(), (int(h[6:], 16) / 255.0 if len(h) == 8 else 1.0)
        UNKNOWN_PAINT[v] += 1
        return None
    m = re.match(r'^(rgba?|hsla?)\(([^)]*)\)$', low)
    if m:
        parts = [q for q in re.split(r'[\s,/]+', m.group(2).strip()) if q]
        try:
            if len(parts) < 3:
                raise ValueError(v)
            a = 1.0
            if len(parts) > 3:
                a = float(parts[3][:-1]) / 100.0 if parts[3].endswith('%') else float(parts[3])
            if m.group(1).startswith('rgb'):
                rgb = [float(q[:-1]) * 2.55 if q.endswith('%') else float(q) for q in parts[:3]]
            else:
                hue = (parse_angle(parts[0]) if parts[0][-1].isalpha() else math.radians(float(parts[0])))
                h_ = (math.degrees(hue) % 360.0) / 360.0
                s_ = float(parts[1].rstrip('%')) / 100.0
                l_ = float(parts[2].rstrip('%')) / 100.0
                rgb = [c * 255 for c in colorsys.hls_to_rgb(h_, l_, s_)]
            return '%02X%02X%02X' % tuple(max(0, min(255, int(round(c)))) for c in rgb), max(0.0, min(1.0, a))
        except (ValueError, TypeError, IndexError):
            UNKNOWN_PAINT[v] += 1
            return None
    c = NAMED.get(low) or SYSTEM.get(low)
    if c:
        return c, 1.0
    UNKNOWN_PAINT[v] += 1
    return None


def style_prop(el, name):
    """The value of the property name in the style attribute of el, or None."""
    for part in (el.get('style') or '').split(';'):
        if ':' in part:
            k, v = part.split(':', 1)
            if k.strip() == name:
                return v.strip()
    return None


def apply_css(root, warn):
    """Apply the <style> sheets of the SVG and the style attributes to the elements, in place. Rules with simple
    selectors (tag, *, :root, .class, #id and their compounds, in comma lists) set their properties as attributes, in
    order of specificity, so they beat presentation attributes as in CSS; inline style still wins (style_of reads it
    last), and its non-inherited properties are copied onto the attributes too. The font shorthand is expanded.
    Custom properties (--name) are inherited and var() is replaced by their value. Vendor properties (-webkit-...) do
    not change an SVG drawing and are ignored. Any other rule, and a var() with no value, is counted in warn."""
    rules = []
    for sheet in root.iter('{%s}style' % SVGNS):
        css = re.sub(r'/\*.*?\*/', '', sheet.text or '', flags=re.S)
        css = re.sub(r'@[^{;]*;', '', css)
        while True:
            m = re.search(r'@[^{]*\{', css)
            if not m:
                break
            depth, i = 1, m.end()
            while i < len(css) and depth:
                depth += {'{': 1, '}': -1}.get(css[i], 0)
                i += 1
            if not css[m.start():].startswith('@font-face'):
                warn['CSS @-rule dropped (%s)' % m.group(0).split()[0]] += 1
            css = css[:m.start()] + css[i:]
        for sels, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css):
            decl = declarations(body)
            for sel in sels.split(','):
                sel = sel.strip()
                if sel == ':root':
                    rules.append(((0, 1, 0), len(rules), ':root', [], [], decl))
                    continue
                m = re.match(r'^([a-zA-Z][\w-]*|\*)?((?:[.#][\w-]+)*)$', sel)
                if not sel or not m:
                    warn['CSS rule with an unsupported selector dropped'] += 1
                    continue
                ids = re.findall(r'#([\w-]+)', m.group(2))
                classes = re.findall(r'\.([\w-]+)', m.group(2))
                tag = m.group(1) if m.group(1) not in (None, '*') else None
                rules.append(((len(ids), len(classes), 1 if tag else 0), len(rules), tag, ids, classes, decl))
    rules.sort(key=lambda r: (r[0], r[1]))
    custom = {}

    def put(el, k, v, inline):
        if k.startswith('--'):
            custom.setdefault(el, {})[k] = v
        elif k == 'font':
            parts = parse_font(v)
            if parts is None:
                warn['CSS font shorthand not understood'] += 1
            for kk, vv in (parts or {}).items():
                el.set(kk, vv)
        elif k.startswith('-') or not re.match(r'^[A-Za-z_][\w.-]*$', k):
            return
        elif not inline or k in NOT_INHERITED:
            el.set(k, v)

    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        if rules:
            cls = set((el.get('class') or '').split())
            for _, _, tag, ids, classes, decl in rules:
                if tag == ':root':
                    if el is not root:
                        continue
                elif not ((tag is None or local(el.tag) == tag) and all(el.get('id') == i for i in ids)
                          and all(c in cls for c in classes)):
                    continue
                for k, v in decl:
                    put(el, k, v, False)
        for k, v in declarations(el.get('style') or ''):
            put(el, k, v, True)
    # var(): replace with the custom property inherited from the element or its ancestors
    stack = [(root, {})]
    while stack:
        el, env = stack.pop()
        if el in custom:
            env = dict(env, **custom[el])
        for k, v in list(el.attrib.items()):
            if 'var(' not in v:
                continue
            if k == 'style':
                kept = []
                for kk, vv in declarations(v):
                    r = resolve_var(vv, env)
                    if r is None:
                        warn['CSS var() with no value dropped (%s)' % kk] += 1
                    else:
                        kept.append('%s: %s' % (kk, r))
                el.set('style', '; '.join(kept))
                continue
            r = resolve_var(v, env)
            if r is None:
                warn['CSS var() with no value dropped (%s)' % k] += 1
                del el.attrib[k]
            else:
                el.set(k, r)
        stack.extend((c, env) for c in el if isinstance(c.tag, str))


def declarations(body):
    """The (property, value) pairs of a CSS declaration block, !important ignored."""
    out = []
    for part in body.split(';'):
        if ':' in part:
            k, v = part.split(':', 1)
            if k.strip():
                out.append((k.strip(), v.replace('!important', '').strip()))
    return out


def resolve_var(v, env):
    """v with every var(--name[, fallback]) replaced from env, or None when one has neither a value nor a fallback."""
    for _ in range(16):
        m = re.search(r'var\(\s*(--[\w-]+)\s*(?:,\s*([^()]*))?\)', v)
        if not m:
            return v
        val = env.get(m.group(1), m.group(2))
        if val is None:
            return None
        v = v[:m.start()] + val.strip() + v[m.end():]
    return None


def parse_font(v):
    """The longhand properties of a CSS font shorthand, or None when it is not one this reads."""
    m = re.match(r'^\s*((?:(?:normal|italic|oblique|small-caps|bold|bolder|lighter|[1-9]00)\s+)*)'
                 r'([\d.]+(?:px|pt|mm|cm|in)?)(?:\s*/\s*\S+)?\s+(\S.*)$', v)
    if not m:
        return None
    words = m.group(1).split()
    out = {'font-size': m.group(2), 'font-family': m.group(3).strip(), 'font-style': 'normal',
           'font-weight': 'normal'}
    for w in words:
        if w in ('italic', 'oblique'):
            out['font-style'] = w
        elif w == 'small-caps':
            out['font-variant'] = w
        elif w != 'normal':
            out['font-weight'] = w
    return out


def url_id(v):
    m = re.match(r'\s*url\(\s*[\'"]?#([^)\'"]+)[\'"]?\s*\)', v or '')
    return m.group(1) if m else None


def frag(href):
    """The fragment of a local reference (#id) as written, or None. Converter.defs resolves it: the exact id first,
    then its percent-decoded form (Illustrator writes non-ASCII layer names as #%E5%90%8D... in references while the
    id attribute holds the text itself)."""
    if not href or not href.startswith('#'):
        return None
    return href[1:] or None


class Ids(dict):
    """Elements by id. get() tries the reference as written, then percent-decoded as UTF-8."""
    def get(self, key, default=None):
        if key is None:
            return default
        if key in self:
            return self[key]
        if '%' in key:
            return dict.get(self, unquote(key, encoding='utf-8', errors='replace'), default)
        return default


# ---- font metrics (width only; the line pitch of PowerPoint does not depend on the font) -----------------------
_FONT_FILES = {
    ('arial', False, False): ['/System/Library/Fonts/Supplemental/Arial.ttf', 'C:/Windows/Fonts/arial.ttf', '/usr/share/fonts/truetype/msttcorefonts/Arial.ttf', '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'],
    ('arial', True, False): ['/System/Library/Fonts/Supplemental/Arial Bold.ttf', 'C:/Windows/Fonts/arialbd.ttf', '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf'],
    ('arial', False, True): ['/System/Library/Fonts/Supplemental/Arial Italic.ttf', 'C:/Windows/Fonts/ariali.ttf', '/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf'],
    ('arial', True, True): ['/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf', 'C:/Windows/Fonts/arialbi.ttf', '/usr/share/fonts/truetype/liberation/LiberationSans-BoldItalic.ttf'],
    ('cambria', False, False): ['/Applications/Microsoft PowerPoint.app/Contents/Resources/DFonts/Cambria.ttc', 'C:/Windows/Fonts/cambria.ttc'],
    ('cambria', True, False): ['/Applications/Microsoft PowerPoint.app/Contents/Resources/DFonts/Cambriab.ttf', 'C:/Windows/Fonts/cambriab.ttf'],
    ('cambria', False, True): ['/Applications/Microsoft PowerPoint.app/Contents/Resources/DFonts/Cambriai.ttf', 'C:/Windows/Fonts/cambriai.ttf'],
    ('cambria', True, True): ['/Applications/Microsoft PowerPoint.app/Contents/Resources/DFonts/Cambriaz.ttf', 'C:/Windows/Fonts/cambriaz.ttf'],
    ('times new roman', False, False): ['/System/Library/Fonts/Supplemental/Times New Roman.ttf', 'C:/Windows/Fonts/times.ttf'],
    ('times new roman', True, False): ['/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf'],
    ('times new roman', False, True): ['/System/Library/Fonts/Supplemental/Times New Roman Italic.ttf'],
    ('times new roman', True, True): ['/System/Library/Fonts/Supplemental/Times New Roman Bold Italic.ttf'],
    ('latin modern roman', False, False): [str(HERE.parent / 'fonts' / 'lmroman10-regular.otf')],
    ('latin modern roman', True, False): [str(HERE.parent / 'fonts' / 'lmroman10-bold.otf')],
    ('latin modern roman', False, True): [str(HERE.parent / 'fonts' / 'lmroman10-italic.otf')],
    ('latin modern roman', True, True): [str(HERE.parent / 'fonts' / 'lmroman10-italic.otf')],
}
_font_cache = {}


def _load_font(name, bold, italic):
    key = (name.lower(), bold, italic)
    if key in _font_cache:
        return _font_cache[key]
    f = None
    try:
        from PIL import ImageFont
        for path in _FONT_FILES.get(key, []):
            if os.path.exists(path):
                f = ImageFont.truetype(path, 1000)
                break
    except Exception:
        f = None
    _font_cache[key] = f
    return f


def text_width(s, family, size, bold, italic):
    """Width of s in user units. Falls back to a mean glyph width when the font file is missing."""
    f = _load_font(family, bold, italic)
    if f is not None:
        try:
            return f.getlength(s) * size / 1000.0
        except Exception:
            pass
    serif = family.lower() in ('cambria', 'times new roman', 'latin modern roman')
    return len(s) * size * (0.5 if serif else 0.55) * (1.05 if bold else 1.0)


def font_metrics(name, bold, italic):
    """(ascent, descent, x-height) of a font as fractions of its size; Arial's when the font file is missing."""
    f = _load_font(name, bold, italic)
    if f is not None:
        try:
            a, d = f.getmetrics()
            top = f.getbbox('x')[1]
            return a / 1000.0, d / 1000.0, (a - top) / 1000.0
        except Exception:
            pass
    return 0.905, 0.212, 0.519


def first_family(v):
    if not v:
        return 'Arial'
    first = v.split(',')[0].strip().strip('\'"')
    generic = {'sans-serif': 'Arial', 'serif': 'Times New Roman', 'monospace': 'Courier New'}
    return generic.get(first.lower(), first)


# ---- path parsing ----------------------------------------------------------------------------------------------
_NUM = re.compile(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?')


def parse_path(d, arc_joins=None):
    """Return subpaths as a list of segments in absolute user coordinates.
    A segment is ('M', (x, y)), ('L', (x, y)), ('C', (x1, y1), (x2, y2), (x, y)) or ('Z',).
    arc_joins, a set, receives the index of every segment that ends inside an arc command (an arc is cut into several
    cubics, and the points between them are not vertices of the path: no marker is drawn there)."""
    segs = []
    i, n = 0, len(d)
    cx = cy = sx = sy = 0.0
    last_c = None      # last cubic control point
    last_q = None      # last quadratic control point
    cmd = None
    arity = {'M': 2, 'L': 2, 'H': 1, 'V': 1, 'C': 6, 'S': 4, 'Q': 4, 'T': 2, 'A': 7, 'Z': 0}

    def skip():
        nonlocal i
        while i < n and d[i] in ' \t\r\n,':
            i += 1

    def read_num():
        nonlocal i
        skip()
        m = _NUM.match(d, i)
        if not m:
            raise ValueError('number expected at %d' % i)
        i = m.end()
        return float(m.group(0))

    def read_flag():
        nonlocal i
        skip()
        if i < n and d[i] in '01':
            i += 1
            return int(d[i - 1])
        raise ValueError('flag expected')

    first = True
    while True:
        skip()
        if i >= n:
            break
        ch = d[i]
        if ch.isalpha():
            cmd = ch
            i += 1
            if cmd in 'Zz':
                if segs:
                    segs.append(('Z',))
                cx, cy = sx, sy
                last_c = last_q = None
                continue
        elif cmd is None:
            raise ValueError('path data must start with a command')
        elif cmd in 'Zz':
            raise ValueError('number after Z')
        up = cmd.upper()
        rel = cmd.islower()
        if up == 'M':
            x, y = read_num(), read_num()
            if rel:
                x += cx
                y += cy
            segs.append(('M', (x, y)))
            cx, cy, sx, sy = x, y, x, y
            cmd = 'l' if rel else 'L'
            last_c = last_q = None
        elif up == 'L':
            x, y = read_num(), read_num()
            if rel:
                x += cx
                y += cy
            segs.append(('L', (x, y)))
            cx, cy = x, y
            last_c = last_q = None
        elif up == 'H':
            x = read_num() + (cx if rel else 0)
            segs.append(('L', (x, cy)))
            cx = x
            last_c = last_q = None
        elif up == 'V':
            y = read_num() + (cy if rel else 0)
            segs.append(('L', (cx, y)))
            cy = y
            last_c = last_q = None
        elif up == 'C':
            v = [read_num() for _ in range(6)]
            if rel:
                v = [v[0] + cx, v[1] + cy, v[2] + cx, v[3] + cy, v[4] + cx, v[5] + cy]
            segs.append(('C', (v[0], v[1]), (v[2], v[3]), (v[4], v[5])))
            last_c = (v[2], v[3])
            cx, cy = v[4], v[5]
            last_q = None
        elif up == 'S':
            v = [read_num() for _ in range(4)]
            if rel:
                v = [v[0] + cx, v[1] + cy, v[2] + cx, v[3] + cy]
            c1 = (2 * cx - last_c[0], 2 * cy - last_c[1]) if last_c else (cx, cy)
            segs.append(('C', c1, (v[0], v[1]), (v[2], v[3])))
            last_c = (v[0], v[1])
            cx, cy = v[2], v[3]
            last_q = None
        elif up == 'Q':
            v = [read_num() for _ in range(4)]
            if rel:
                v = [v[0] + cx, v[1] + cy, v[2] + cx, v[3] + cy]
            segs.append(quad_to_cubic((cx, cy), (v[0], v[1]), (v[2], v[3])))
            last_q = (v[0], v[1])
            cx, cy = v[2], v[3]
            last_c = None
        elif up == 'T':
            x, y = read_num(), read_num()
            if rel:
                x += cx
                y += cy
            q = (2 * cx - last_q[0], 2 * cy - last_q[1]) if last_q else (cx, cy)
            segs.append(quad_to_cubic((cx, cy), q, (x, y)))
            last_q = q
            cx, cy = x, y
            last_c = None
        elif up == 'A':
            rx, ry, rot = read_num(), read_num(), read_num()
            fa, fs = read_flag(), read_flag()
            x, y = read_num(), read_num()
            if rel:
                x += cx
                y += cy
            pieces = arc_to_cubics((cx, cy), rx, ry, rot, fa, fs, (x, y))
            if arc_joins is not None:
                arc_joins.update(range(len(segs), len(segs) + len(pieces) - 1))
            segs.extend(pieces)
            cx, cy = x, y
            last_c = last_q = None
        else:
            raise ValueError('unknown command ' + cmd)
        first = False
    return segs


def quad_to_cubic(p0, q, p1):
    return ('C', (p0[0] + 2.0 / 3 * (q[0] - p0[0]), p0[1] + 2.0 / 3 * (q[1] - p0[1])),
            (p1[0] + 2.0 / 3 * (q[0] - p1[0]), p1[1] + 2.0 / 3 * (q[1] - p1[1])), p1)


def arc_to_cubics(p0, rx, ry, phi_deg, fa, fs, p1):
    """Convert an SVG endpoint arc to cubic Bezier segments (at most 90 degrees each)."""
    x1, y1 = p0
    x2, y2 = p1
    if (x1, y1) == (x2, y2):
        return []
    rx, ry = abs(rx), abs(ry)
    if rx == 0 or ry == 0:
        return [('L', p1)]
    phi = math.radians(phi_deg)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    x1p, y1p = cp * dx + sp * dy, -sp * dx + cp * dy
    lam = x1p ** 2 / rx ** 2 + y1p ** 2 / ry ** 2
    if lam > 1:
        s = math.sqrt(lam)
        rx, ry = rx * s, ry * s
    num_ = rx ** 2 * ry ** 2 - rx ** 2 * y1p ** 2 - ry ** 2 * x1p ** 2
    den = rx ** 2 * y1p ** 2 + ry ** 2 * x1p ** 2
    co = math.sqrt(max(0.0, num_ / den)) if den else 0.0
    if fa == fs:
        co = -co
    cxp, cyp = co * rx * y1p / ry, -co * ry * x1p / rx
    cx = cp * cxp - sp * cyp + (x1 + x2) / 2
    cy = sp * cxp + cp * cyp + (y1 + y2) / 2

    def ang(ux, uy, vx, vy):
        a = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        return a

    th1 = ang(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dth = ang((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if not fs and dth > 0:
        dth -= 2 * math.pi
    elif fs and dth < 0:
        dth += 2 * math.pi
    nseg = max(1, int(math.ceil(abs(dth) / (math.pi / 2) - 1e-9)))
    delta = dth / nseg
    t = 4.0 / 3 * math.tan(delta / 4)
    out = []
    a = th1
    for k in range(nseg):
        b = a + delta
        ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)

        def pt(ex, ey):
            return (cx + cp * rx * ex - sp * ry * ey, cy + sp * rx * ex + cp * ry * ey)

        c1 = pt(ca - t * sa, sa + t * ca)
        c2 = pt(cb + t * sb, sb - t * cb)
        end = p1 if k == nseg - 1 else pt(cb, sb)
        out.append(('C', c1, c2, end))
        a = b
    return out


def points_to_segs(pts, close):
    nums = [float(v) for v in _NUM.findall(pts or '')]
    xy = list(zip(nums[0::2], nums[1::2]))
    if not xy:
        return []
    segs = [('M', xy[0])] + [('L', p) for p in xy[1:]]
    if close:
        segs.append(('Z',))
    return segs


def segs_bbox(segs):
    """Bounding box (x0, y0, x1, y1) of the drawn curve, by sampling each cubic."""
    xs, ys = [], []
    cur = None
    for s in segs:
        if s[0] in 'ML':
            xs.append(s[1][0])
            ys.append(s[1][1])
            cur = s[1]
        elif s[0] == 'C':
            p0 = cur
            for k in range(1, 9):
                t = k / 8.0
                u = 1 - t
                xs.append(u ** 3 * p0[0] + 3 * u * u * t * s[1][0] + 3 * u * t * t * s[2][0] + t ** 3 * s[3][0])
                ys.append(u ** 3 * p0[1] + 3 * u * u * t * s[1][1] + 3 * u * t * t * s[2][1] + t ** 3 * s[3][1])
            cur = s[3]
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


# ---- regions and polygon booleans (PowerPoint has no clip path, so the geometry itself is cut) -------------------
# A region is ('rings', rings, rule): closed polygons (lists of points) filled with the fill rule 'nonzero' or
# 'evenodd'; or ('and', [regions]), ('or', [regions]) or ('not', region). The boolean below works for any such expression: it splits
# every edge where it meets another, keeps the pieces that have the region on one side only, and links them into
# rings. Its rings never cross and are oriented with the region on their left, so they fill the region exactly under
# either fill rule, holes and touching pieces included. Plain Python, floats, tolerances relative to the extent.
FLAT_TOL = 200               # EMU (0.016 pt): the largest gap between a curve and the lines that replace it


def flatten(segs, tol=FLAT_TOL):
    """Subpaths of a segment list as (points, closed). A cubic is cut into enough lines that none is more than tol
    from the curve (Wang's bound)."""
    subs = []
    pts, cur, start = [], None, None
    for s in segs:
        if s[0] == 'M':
            if len(pts) > 1:
                subs.append((pts, False))
            pts, cur, start = [s[1]], s[1], s[1]
        elif s[0] == 'L':
            pts.append(s[1])
            cur = s[1]
        elif s[0] == 'C':
            p0, p1, p2, p3 = cur, s[1], s[2], s[3]
            dd = max(math.hypot(p0[0] - 2 * p1[0] + p2[0], p0[1] - 2 * p1[1] + p2[1]),
                     math.hypot(p1[0] - 2 * p2[0] + p3[0], p1[1] - 2 * p2[1] + p3[1]))
            n = max(1, min(256, int(math.ceil(math.sqrt(0.75 * dd / tol))))) if tol > 0 else 12
            for k in range(1, n + 1):
                t = k / float(n)
                u = 1 - t
                pts.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                            u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
            cur = p3
        elif s[0] == 'Z':
            if len(pts) > 1:
                subs.append((pts, True))
            pts, cur = [], start
            if start is not None:
                pts = [start]
    if len(pts) > 1:
        subs.append((pts, False))
    return subs


def ring_region(rings, rule='nonzero'):
    """A region from closed polygons. Repeated end points and rings with fewer than 3 points are dropped."""
    out = []
    for r in rings:
        r = [p for i, p in enumerate(r) if i == 0 or p != r[i - 1]]
        if len(r) > 1 and r[0] == r[-1]:
            r = r[:-1]
        if len(r) >= 3:
            out.append(r)
    boxes = [(min(p[0] for p in r), min(p[1] for p in r), max(p[0] for p in r), max(p[1] for p in r)) for r in out]
    # The edges sorted into horizontal bands, so that a point test reads only the edges at its height.
    edges = [(r[i], r[(i + 1) % len(r)]) for r in out for i in range(len(r))]
    if edges:
        ylo, yhi = min(b[1] for b in boxes), max(b[3] for b in boxes)
        nb = max(1, min(4096, int(math.sqrt(len(edges)))))
        bh = (yhi - ylo) / nb or 1.0
        bands = [[] for _ in range(nb)]
        for a, b in edges:
            if a[1] == b[1]:
                continue                # a horizontal edge never crosses the ray
            lo, hi = min(a[1], b[1]), max(a[1], b[1])
            for k in range(max(0, int((lo - ylo) / bh)), min(nb - 1, int((hi - ylo) / bh)) + 1):
                bands[k].append((a, b))
        index = (ylo, bh, bands)
    else:
        index = (0.0, 1.0, [[]])
    return ('rings', out, 'evenodd' if rule == 'evenodd' else 'nonzero', boxes, index)


def region_rings(reg):
    if reg[0] == 'rings':
        return list(reg[1])
    if reg[0] == 'not':
        return region_rings(reg[1])
    return [r for sub in reg[1] for r in region_rings(sub)]


def region_has(reg, p):
    """True when the point p is inside the region (a point on an edge may count either way)."""
    if reg[0] == 'and':
        return all(region_has(r, p) for r in reg[1])
    if reg[0] == 'or':
        return any(region_has(r, p) for r in reg[1])
    if reg[0] == 'not':
        return not region_has(reg[1], p)
    x, y = p
    w = 0
    ylo, bh, bands = reg[4]
    k = int((y - ylo) / bh) if bh else 0
    if 0 <= k < len(bands) or k == len(bands):
        for a, b in bands[min(k, len(bands) - 1)]:
            if a[1] <= y < b[1]:
                if (b[0] - a[0]) * (y - a[1]) - (x - a[0]) * (b[1] - a[1]) > 0:
                    w += 1
            elif b[1] <= y < a[1]:
                if (b[0] - a[0]) * (y - a[1]) - (x - a[0]) * (b[1] - a[1]) < 0:
                    w -= 1
    return (w % 2 == 1) if reg[2] == 'evenodd' else w != 0


def _edges(rings):
    return [(r[i], r[(i + 1) % len(r)]) for r in rings for i in range(len(r))]


def _extent(rings):
    xs = [p[0] for r in rings for p in r]
    ys = [p[1] for r in rings for p in r]
    return max(max(xs) - min(xs), max(ys) - min(ys), 1e-9) if xs else 1.0


def _cross_points(e, f, tol):
    """Where the segments e and f meet: a list of (t on e, u on f, point). Collinear overlaps give their ends."""
    (p, p2), (q, q2) = e, f
    rx, ry = p2[0] - p[0], p2[1] - p[1]
    sx, sy = q2[0] - q[0], q2[1] - q[1]
    lr, ls = math.hypot(rx, ry), math.hypot(sx, sy)
    if lr == 0 or ls == 0:
        return []
    qpx, qpy = q[0] - p[0], q[1] - p[1]
    den = rx * sy - ry * sx
    if abs(den) <= 1e-12 * lr * ls:
        if abs(qpx * ry - qpy * rx) / lr > tol:
            return []
        out = []
        for pt in (q, q2):
            t = ((pt[0] - p[0]) * rx + (pt[1] - p[1]) * ry) / (lr * lr)
            if -tol / lr <= t <= 1 + tol / lr:
                out.append((min(1.0, max(0.0, t)), None, pt))
        for pt in (p, p2):
            u = ((pt[0] - q[0]) * sx + (pt[1] - q[1]) * sy) / (ls * ls)
            if -tol / ls <= u <= 1 + tol / ls:
                out.append((None, min(1.0, max(0.0, u)), pt))
        return out
    t = (qpx * sy - qpy * sx) / den
    u = (qpx * ry - qpy * rx) / den
    if t < -tol / lr or t > 1 + tol / lr or u < -tol / ls or u > 1 + tol / ls:
        return []
    t, u = min(1.0, max(0.0, t)), min(1.0, max(0.0, u))
    return [(t, u, (p[0] + t * rx, p[1] + t * ry))]


def _sweep_pairs(edges, other=None, pad=0.0):
    """Pairs of indices (i, j) of edges whose boxes overlap (within one list, or i in edges and j in other)."""
    def box(e):
        return (min(e[0][0], e[1][0]) - pad, min(e[0][1], e[1][1]) - pad,
                max(e[0][0], e[1][0]) + pad, max(e[0][1], e[1][1]) + pad)
    items = [(box(e), 0, i) for i, e in enumerate(edges)]
    if other is not None:
        items += [(box(e), 1, j) for j, e in enumerate(other)]
    items.sort(key=lambda it: it[0][0])
    active = []
    for b, side, i in items:
        active = [a for a in active if a[0][2] >= b[0]]
        for a in active:
            if a[0][1] <= b[3] and b[1] <= a[0][3] and (other is None or a[1] != side):
                yield (a[2], i) if (other is None or a[1] == 0) else (i, a[2])
        active.append((b, side, i))


def snap_region(reg, g):
    """reg with every point rounded to a grid of step g."""
    if reg[0] == 'rings':
        return ring_region([[(round(x / g) * g, round(y / g) * g) for x, y in r] for r in reg[1]], reg[2])
    if reg[0] == 'not':
        return ('not', snap_region(reg[1], g))
    return (reg[0], [snap_region(r, g) for r in reg[1]])


def boolean_rings(reg):
    """The rings that bound the region reg, and whether every ring closed (False: do not trust the result).
    Edges closer than the side test's offset (two nearly coincident edges from different shapes) can leave a ring
    open; then every point is snapped to a grid of a millionth, a hundred-thousandth, then a ten-thousandth of the
    extent (0.07 pt on a full-slide figure, under a fifth of a pixel: edges that should coincide then do) and the
    boolean runs again."""
    rings = region_rings(reg)
    if not rings:
        return [], True
    out, ok = _boolean_rings(reg, rings)
    for g in (1e-6, 1e-5, 1e-4):
        if ok:
            break
        snapped = snap_region(reg, _extent(rings) * g)
        out, ok = _boolean_rings(snapped, region_rings(snapped))
    return out, ok


def _boolean_rings(reg, rings):
    ext = _extent(rings)
    tol, delta = ext * 1e-9, ext * 1e-7
    grid, verts = {}, []

    def vid(p):
        cx, cy = int(math.floor(p[0] / tol)), int(math.floor(p[1] / tol))
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for k in grid.get((cx + i, cy + j), ()):
                    v = verts[k]
                    if abs(v[0] - p[0]) <= tol and abs(v[1] - p[1]) <= tol:
                        return k
        verts.append(p)
        grid.setdefault((cx, cy), []).append(len(verts) - 1)
        return len(verts) - 1

    edges = [e for e in _edges(rings) if abs(e[0][0] - e[1][0]) + abs(e[0][1] - e[1][1]) > tol]
    splits = [[(0.0, vid(a)), (1.0, vid(b))] for a, b in edges]
    for i, j in _sweep_pairs(edges, pad=tol):
        for t, u, pt in _cross_points(edges[i], edges[j], tol):
            v = vid(pt)
            if t is not None:
                splits[i].append((t, v))
            if u is not None:
                splits[j].append((u, v))
    bound = set()
    for sp in splits:
        sp.sort()
        ids = [v for _, v in sp]
        for a, b in zip(ids, ids[1:]):
            if a == b:
                continue
            (ax, ay), (bx, by) = verts[a], verts[b]
            ln = math.hypot(bx - ax, by - ay)
            if ln == 0:
                continue
            mx, my, nx, ny = (ax + bx) / 2, (ay + by) / 2, -(by - ay) / ln * delta, (bx - ax) / ln * delta
            left, right = region_has(reg, (mx + nx, my + ny)), region_has(reg, (mx - nx, my - ny))
            if left != right:
                bound.add((a, b) if left else (b, a))
    nxt = {}
    for a, b in bound:
        nxt.setdefault(a, []).append(b)
    out, ok = [], True
    for a0 in list(nxt):
        while nxt.get(a0):
            ring, cur = [a0], nxt[a0].pop()
            while cur != a0:
                ring.append(cur)
                if not nxt.get(cur):
                    ok = False
                    break
                cur = nxt[cur].pop()
            pts = _simplify([verts[k] for k in ring], tol)
            if len(pts) >= 3:
                out.append(pts)
    return out, ok


def _simplify(pts, tol):
    """Drop the points that lie on the straight line between their neighbours."""
    changed = True
    while changed and len(pts) > 3:
        changed = False
        out = []
        n = len(pts)
        for i in range(n):
            a, b, c = out[-1] if out else pts[i - 1], pts[i], pts[(i + 1) % n]
            ab = math.hypot(c[0] - a[0], c[1] - a[1])
            cr = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            dot = (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1])
            if ab > 0 and abs(cr) / ab <= tol and dot >= 0:
                changed = True
                continue
            out.append(b)
        pts = out
    return pts


def clip_lines(lines, reg):
    """Cut polylines (lists of points) with a region. Returns the pieces inside it; a piece that runs along the edge
    of the region is kept, as SVG keeps the half of its stroke that is inside."""
    rings = region_rings(reg)
    cedges = _edges(rings)
    ext = _extent(rings + [p for p in lines if p])
    tol, delta = ext * 1e-9, ext * 1e-7
    pieces = []
    for pts in lines:
        segs = list(zip(pts, pts[1:]))
        cuts = [[0.0, 1.0] for _ in segs]
        for i, j in _sweep_pairs(segs, cedges, pad=tol):
            for t, u, pt in _cross_points(segs[i], cedges[j], tol):
                if t is not None:
                    cuts[i].append(t)
        cur = []
        for (p, q), ts in zip(segs, cuts):
            ts = sorted(set(ts))
            dx, dy = q[0] - p[0], q[1] - p[1]
            ln = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / ln * delta, dx / ln * delta
            for t0, t1 in zip(ts, ts[1:]):
                a = (p[0] + t0 * dx, p[1] + t0 * dy)
                b = (p[0] + t1 * dx, p[1] + t1 * dy)
                m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                keep = (region_has(reg, m) or region_has(reg, (m[0] + nx, m[1] + ny))
                        or region_has(reg, (m[0] - nx, m[1] - ny)))
                if keep:
                    if cur and abs(cur[-1][0] - a[0]) <= tol and abs(cur[-1][1] - a[1]) <= tol:
                        cur.append(b)
                    else:
                        if len(cur) > 1:
                            pieces.append(cur)
                        cur = [a, b]
                elif len(cur) > 1:
                    pieces.append(cur)
                    cur = []
                else:
                    cur = []
        if len(cur) > 1:
            pieces.append(cur)
    return pieces


def region_covers(reg, rings, rule, lines):
    """True when the region reg holds the whole of the area rings (with its fill rule) and the polylines lines: then
    a clip with that region changes nothing."""
    crings = region_rings(reg)
    allr = crings + rings + [p for p in lines if p]
    ext = _extent(allr)
    tol, delta = ext * 1e-9, ext * 1e-7

    def has(p):
        # inside, or on the edge: a point exactly on the boundary may test either way, so its neighbours are tried,
        # diagonals included (a corner shared with the region has only a diagonal neighbour inside)
        return any(region_has(reg, (p[0] + dx * delta, p[1] + dy * delta)) for dx, dy in (
            (0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)))
    sedges = _edges(rings) + [e for p in lines for e in zip(p, p[1:])]
    for a, b in sedges:
        if not (has(a) and has(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))):
            return False
    if sedges and not has(sedges[-1][1]):
        return False
    cedges = _edges(crings)
    for i, j in _sweep_pairs(sedges, cedges, pad=tol):
        for t, u, _ in _cross_points(sedges[i], cedges[j], tol):
            if t is not None and u is not None and 1e-9 < t < 1 - 1e-9 and 1e-9 < u < 1 - 1e-9:
                return False
    if rings:
        sub = ring_region(rings, rule)
        for r in crings:
            for p in r:
                if all(region_has(sub, (p[0] + dx, p[1] + dy)) for dx, dy in ((delta, 0), (-delta, 0), (0, delta),
                                                                                (0, -delta))):
                    return False
    return True


# The polygon boolean costs about n^1.5 in its points, more with many crossings: 20,000 points of overlapping
# circles take 2.8 s on a 2025 laptop, the slowest object measured; a Bioicons worm of six clipped, stroked paths
# (about 100,000 points in all) takes 4 s. An object over BOOL_OBJECT_POINTS, or one that would take a figure past
# BOOL_FIGURE_POINTS, is not cut or rebuilt, and that is counted.
BOOL_OBJECT_POINTS = 20000
BOOL_FIGURE_POINTS = 100000

# PowerPoint blends the colours between two gradient stops in linear light (scRGB); SVG blends in sRGB unless the
# gradient says color-interpolation="linearRGB". Between two stops of different colours PowerPoint is therefore
# lighter in the middle (teal to yellow: sand instead of olive). Stops are added between them, at the sRGB colours,
# until PowerPoint's blend between neighbours stays within BLEND_TOL levels of SVG's.
BLEND_TOL = 2.0              # levels of 255, per channel
BLEND_PAIR_CAP = 32          # parts one pair of stops may be cut into
BLEND_TOTAL_CAP = 100        # stops in one gradient (the cap the stop code uses elsewhere)


def srgb_to_linear(v):
    v /= 255.0
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def linear_to_srgb(v):
    v = max(0.0, min(1.0, v))
    return 255.0 * (v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055)


def mix_rgb(c0, c1, f, linear=False):
    """RRGGBB at f between c0 and c1, in sRGB, or in linear light."""
    out = []
    for i in (0, 2, 4):
        a, b = int(c0[i:i + 2], 16), int(c1[i:i + 2], 16)
        v = linear_to_srgb(srgb_to_linear(a) * (1 - f) + srgb_to_linear(b) * f) if linear else a * (1 - f) + b * f
        out.append(max(0, min(255, int(round(v)))))
    return '%02X%02X%02X' % tuple(out)


def blend_error(c0, c1, n):
    """The worst per-channel difference (levels) between SVG's sRGB ramp from c0 to c1 and PowerPoint's linear-light
    blend between the n + 1 stops written along it at the sRGB colours."""
    if c0.startswith('scheme:') or c1.startswith('scheme:'):
        return 0.0
    worst = 0.0
    ws = [mix_rgb(c0, c1, k / float(n)) for k in range(n + 1)]
    for k in range(n):
        for u in (0.25, 0.5, 0.75):
            f = (k + u) / n
            for i in (0, 2, 4):
                want = int(c0[i:i + 2], 16) * (1 - f) + int(c1[i:i + 2], 16) * f
                a, b = int(ws[k][i:i + 2], 16), int(ws[k + 1][i:i + 2], 16)
                got = linear_to_srgb(srgb_to_linear(a) * (1 - u) + srgb_to_linear(b) * u)
                worst = max(worst, abs(got - want))
    return worst


BLEND_VISIBLE = 8.0           # levels of 255: a residual above this after the stop budget is counted


def srgb_stops(stops):
    """stops (pos, RRGGBB, alpha) with stops added between neighbours of different colours, so that PowerPoint's
    linear-light blend follows SVG's sRGB one within BLEND_TOL. The stop budget (BLEND_TOTAL_CAP stops, BLEND_PAIR_CAP
    parts per pair) goes, one part at a time, to the pair whose blend is worst. Alpha is blended linearly by both and
    needs nothing: the added stops take the alpha SVG has there. Returns (stops, how many added, the worst residual
    in levels)."""
    pairs = list(zip(stops, stops[1:]))
    need = [1] * len(pairs)
    err = [blend_error(a[1], b[1], 1) if b[0] > a[0] and a[1] != b[1] else 0.0 for a, b in pairs]
    budget = BLEND_TOTAL_CAP - len(stops)
    while budget > 0:
        i = max(range(len(pairs)), key=lambda j: err[j]) if pairs else None
        if i is None or err[i] <= BLEND_TOL or need[i] >= BLEND_PAIR_CAP:
            # the worst pair is good enough or cannot take more: give the others their turn
            open_ = [j for j in range(len(pairs)) if err[j] > BLEND_TOL and need[j] < BLEND_PAIR_CAP]
            if not open_:
                break
            i = max(open_, key=lambda j: err[j])
        need[i] += 1
        err[i] = blend_error(pairs[i][0][1], pairs[i][1][1], need[i])
        budget -= 1
    out = [stops[0]] if stops else []
    for ((p0, c0, a0), (p1, c1, a1)), n in zip(pairs, need):
        for k in range(1, n):
            f = k / float(n)
            out.append((p0 + (p1 - p0) * f, mix_rgb(c0, c1, f), a0 + (a1 - a0) * f))
        out.append((p1, c1, a1))
    return out, len(out) - len(stops), max(err or [0.0])


def thin_stops(stops, tol=1.0 / 255):
    """Drop the stops (pos, RRGGBB, alpha) whose colour lies on the straight line between the stops kept on either
    side, within tol per channel: a sampled gradient (one stop per few per cent) needs few of them."""
    def chans(st):
        return [int(st[1][i:i + 2], 16) / 255.0 for i in (0, 2, 4)] + [st[2]]
    out = [stops[0]]
    i = 1
    while i < len(stops) - 1:
        j = i + 1
        # extend the run from the last kept stop as long as every stop inside stays on the line to stops[j]
        while j < len(stops):
            a, b = out[-1], stops[j]
            ok = b[0] > a[0]
            ca, cb = chans(a), chans(b)
            for m in stops[i:j]:
                f = (m[0] - a[0]) / (b[0] - a[0]) if b[0] > a[0] else 0.0
                if any(abs(x + (y - x) * f - z) > tol for x, y, z in zip(ca, cb, chans(m))):
                    ok = False
                    break
            if not ok:
                break
            j += 1
        out.append(stops[j - 1])
        i = j
    if out[-1] is not stops[-1]:
        out.append(stops[-1])
    return out


def ring_area(r):
    return 0.5 * sum(r[i][0] * r[(i + 1) % len(r)][1] - r[(i + 1) % len(r)][0] * r[i][1] for i in range(len(r)))


def rings_may_differ(rings, limit=BOOL_OBJECT_POINTS):
    """False when the nonzero and evenodd rules surely fill the same area: one ring that does not cross itself, or
    rings whose boxes do not overlap. None when the rings have more than limit points and are not examined."""
    if not rings:
        return False
    if sum(len(r) for r in rings) > limit:
        return None
    boxes = [(min(p[0] for p in r), min(p[1] for p in r), max(p[0] for p in r), max(p[1] for p in r)) for r in rings]
    for i in range(len(boxes)):
        for j in range(i):
            a, b = boxes[i], boxes[j]
            if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                return True
    for r in rings:
        edges = _edges(r and [r])
        n = len(edges)
        for i, j in _sweep_pairs(edges):
            if abs(i - j) in (0, 1, n - 1):
                continue
            for t, u, _ in _cross_points(edges[i], edges[j], 0.0):
                if t is not None and u is not None:
                    return True
    return False


def stroke_region(subs, hw, cap='butt', join='miter', miterlimit=4.0, tol=FLAT_TOL):
    """The area a stroke of half-width hw covers along the polylines subs [(points, closed)], as one region: a
    quadrilateral per segment, a join at each vertex (miter within the limit, else bevel; or round), a cap at each
    open end (butt, square or round). The pieces are wound the same way, so the nonzero rule gives their union."""
    rings = []

    def add(r):
        if len(r) >= 3:
            rings.append(r if ring_area(r) > 0 else r[::-1])

    def disc(c):
        n = max(12, min(256, int(math.ceil(math.pi / math.acos(max(-1.0, 1 - tol / hw)))))) if hw > tol else 12
        add([(c[0] + hw * math.cos(2 * math.pi * k / n), c[1] + hw * math.sin(2 * math.pi * k / n)) for k in range(n)])

    for pts, closed in subs:
        pts = [p for i, p in enumerate(pts) if i == 0 or p != pts[i - 1]]
        if closed and len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]
        if len(pts) == 1:
            if cap == 'round':
                disc(pts[0])
            elif cap == 'square':
                x, y = pts[0]
                add([(x - hw, y - hw), (x + hw, y - hw), (x + hw, y + hw), (x - hw, y + hw)])
            continue
        segs = list(zip(pts, pts[1:])) + ([(pts[-1], pts[0])] if closed else [])
        dirs = []
        for a, b in segs:
            ln = math.hypot(b[0] - a[0], b[1] - a[1])
            dirs.append(((b[0] - a[0]) / ln, (b[1] - a[1]) / ln))
        n = len(segs)

        def smooth(i):
            # the vertex between segment i and i + 1 turns so little (a flattened curve) that both segments end on
            # its miter line: they then share that edge exactly, and no join piece is needed
            if not closed and i >= n - 1:
                return None
            d1, d2 = dirs[i], dirs[(i + 1) % n]
            c = d1[0] * d2[0] + d1[1] * d2[1]
            if c < math.cos(math.radians(20)):
                return None
            bx, by = -(d1[1] + d2[1]), d1[0] + d2[0]
            k = hw / max(1e-12, (bx * -d1[1] + by * d1[0]))        # the miter: hw / cos(half the turn)
            return bx * k, by * k
        miters = [smooth(i) for i in range(n)]
        for i, ((a, b), (dx, dy)) in enumerate(zip(segs, dirs)):
            nx, ny = -dy * hw, dx * hw
            ex0 = hw if (not closed and cap == 'square' and i == 0) else 0.0
            ex1 = hw if (not closed and cap == 'square' and i == n - 1) else 0.0
            a0 = (a[0] - dx * ex0, a[1] - dy * ex0)
            b1 = (b[0] + dx * ex1, b[1] + dy * ex1)
            ms = miters[i - 1] if (i > 0 or closed) else None
            me = miters[i]
            la, ra = ((a0[0] + ms[0], a0[1] + ms[1]), (a0[0] - ms[0], a0[1] - ms[1])) if ms else (
                (a0[0] + nx, a0[1] + ny), (a0[0] - nx, a0[1] - ny))
            lb, rb = ((b1[0] + me[0], b1[1] + me[1]), (b1[0] - me[0], b1[1] - me[1])) if me else (
                (b1[0] + nx, b1[1] + ny), (b1[0] - nx, b1[1] - ny))
            add([la, lb, rb, ra])
        for i in range(n if closed else n - 1):
            if miters[i]:
                continue
            d1, d2 = dirs[i], dirs[(i + 1) % n]
            v = segs[i][1]
            cr = d1[0] * d2[1] - d1[1] * d2[0]
            if abs(cr) < 1e-12 and d1[0] * d2[0] + d1[1] * d2[1] > 0:
                continue                    # straight on: the quads meet
            if join == 'round':
                disc(v)
                continue
            # the outer side of the turn
            sgn = -1.0 if cr > 0 else 1.0
            o1 = (-d1[1] * hw * sgn, d1[0] * hw * sgn)
            o2 = (-d2[1] * hw * sgn, d2[0] * hw * sgn)
            p1, p2 = (v[0] + o1[0], v[1] + o1[1]), (v[0] + o2[0], v[1] + o2[1])
            cosang = max(-1.0, min(1.0, d1[0] * d2[0] + d1[1] * d2[1]))
            half = math.acos(cosang) / 2.0          # half the turn; the miter ratio is 1 / cos(half)
            if join in ('miter', 'miter-clip', 'arcs') and math.cos(half) > 1e-12 and 1.0 / math.cos(half) <= miterlimit:
                den = d1[0] * d2[1] - d1[1] * d2[0]
                t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / den if abs(den) > 1e-12 else 0.0
                m = (p1[0] + d1[0] * t, p1[1] + d1[1] * t)
                add([v, p1, m, p2])
            else:
                add([v, p1, p2])
        if not closed and cap == 'round':
            disc(pts[0])
            disc(pts[-1])
    return ring_region(rings, 'nonzero')


def lines_near(lines, reg, dist):
    """True when a polyline comes closer than dist to an edge of the region (its stroke then reaches past the edge)."""
    def seg_dist(p, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        dd = dx * dx + dy * dy
        t = 0.0 if dd == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / dd))
        return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)
    sedges = [e for p in lines for e in zip(p, p[1:])]
    cedges = _edges(region_rings(reg))
    for i, j in _sweep_pairs(sedges, cedges, pad=dist / 2):
        e, f = sedges[i], cedges[j]
        if min(seg_dist(e[0], *f), seg_dist(e[1], *f), seg_dist(f[0], *e), seg_dist(f[1], *e)) < dist:
            return True
    return False


def rrect_segs(x, y, w, h, rx, ry):
    k = 0.5522847498
    return [('M', (x + rx, y)), ('L', (x + w - rx, y)),
            ('C', (x + w - rx + k * rx, y), (x + w, y + ry - k * ry), (x + w, y + ry)), ('L', (x + w, y + h - ry)),
            ('C', (x + w, y + h - ry + k * ry), (x + w - rx + k * rx, y + h), (x + w - rx, y + h)), ('L', (x + rx, y + h)),
            ('C', (x + rx - k * rx, y + h), (x, y + h - ry + k * ry), (x, y + h - ry)), ('L', (x, y + ry)),
            ('C', (x, y + ry - k * ry), (x + rx - k * rx, y), (x + rx, y)), ('Z',)]


def mat_inv(m):
    det = m[0] * m[3] - m[1] * m[2]
    if abs(det) < 1e-12:
        return None
    a, b, c, d = m[3] / det, -m[1] / det, -m[2] / det, m[0] / det
    return (a, b, c, d, -(a * m[4] + c * m[5]), -(b * m[4] + d * m[5]))


def viewbox_matrix(vb, w, h, par=None):
    """The matrix that maps the viewBox vb (a string) onto a w x h viewport, with preserveAspectRatio par as in SVG.
    The identity when there is no viewBox, None when the viewBox has no area (the content is then not drawn)."""
    vals = [float(v) for v in _NUM.findall(vb or '')]
    if len(vals) != 4:
        return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    vx, vy, vw, vh = vals
    if vw <= 0 or vh <= 0:
        return None
    sx, sy = w / vw, h / vh
    words = (par or '').split()
    if words and words[0] == 'defer':
        words = words[1:]
    align = words[0] if words else 'xMidYMid'
    if align == 'none':
        return (sx, 0.0, 0.0, sy, -vx * sx, -vy * sy)
    s = max(sx, sy) if 'slice' in words[1:] else min(sx, sy)
    tx, ty = -vx * s, -vy * s
    fx = 0.5 if 'xMid' in align else 1.0 if 'xMax' in align else 0.0
    fy = 0.5 if 'YMid' in align else 1.0 if 'YMax' in align else 0.0
    return (s, 0.0, 0.0, s, tx + fx * (w - vw * s), ty + fy * (h - vh * s))


def parse_angle(v):
    """An SVG angle (deg, rad, grad, turn; a bare number is degrees) in radians. None when it is not an angle."""
    m = re.match(r'^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(deg|rad|grad|turn)?\s*$', v or '')
    if not m:
        return None
    x = float(m.group(1))
    return {'rad': x, 'grad': x * math.pi / 200, 'turn': x * 2 * math.pi}.get(m.group(2), math.radians(x))


def _dir(*vs):
    """The first of the vectors vs that has a length, or None."""
    for v in vs:
        if abs(v[0]) + abs(v[1]) > 1e-9:
            return v
    return None


def marker_vertices(segs, arc_joins=()):
    """The vertices of a path as [point, incoming direction, outgoing direction], in the order of the path. A direction
    is a vector or None (the start of an open subpath has no incoming one). A curve's direction is its tangent: the
    first control point that differs from the end point. A zero-length segment takes the direction of the segment
    before it in its subpath. A closed subpath joins its closing segment to its first segment, at both ends."""
    verts, subs = [], []
    cur = start = None
    prev = None              # direction of the last segment with a length, in this subpath
    cont = False             # the last segment ended inside an arc
    for i, s in enumerate(segs):
        if s[0] == 'M':
            if verts and subs and subs[-1][1] is None:
                subs[-1][1] = len(verts) - 1
            verts.append([s[1], None, None])
            cur = start = s[1]
            prev, cont = None, False
            subs.append([len(verts) - 1, None, False])
            continue
        if cur is None:
            continue
        if s[0] == 'Z':
            p1 = start
            d0 = d1 = _dir((p1[0] - cur[0], p1[1] - cur[1]))
        elif s[0] == 'L':
            p1 = s[1]
            d0 = d1 = _dir((p1[0] - cur[0], p1[1] - cur[1]))
        else:
            c1, c2, p1 = s[1], s[2], s[3]
            d0 = _dir((c1[0] - cur[0], c1[1] - cur[1]), (c2[0] - cur[0], c2[1] - cur[1]),
                      (p1[0] - cur[0], p1[1] - cur[1]))
            d1 = _dir((p1[0] - c2[0], p1[1] - c2[1]), (p1[0] - c1[0], p1[1] - c1[1]),
                      (p1[0] - cur[0], p1[1] - cur[1]))
        d0, d1 = d0 or prev, d1 or prev
        if not cont and verts[-1][2] is None:
            verts[-1][2] = d0
        if d1 is not None:
            prev = d1
        cont = i in arc_joins
        if not cont:
            verts.append([p1, d1, None])
        cur = p1
        if s[0] == 'Z':
            subs[-1][1], subs[-1][2] = len(verts) - 1, True
            subs.append([len(verts) - 1, None, False])
            start = p1
    if subs and subs[-1][1] is None:
        subs[-1][1] = len(verts) - 1
    for a, b, closed in subs:
        if closed and a != b:
            if verts[a][1] is None:
                verts[a][1] = verts[b][1]
            verts[b][2] = verts[b][2] or verts[a][2]
    return verts


def vertex_angle(din, dout):
    """The angle (radians) of a marker with orient="auto": the bisector of the directions in and out of the vertex."""
    if din is None and dout is None:
        return 0.0
    if din is None or dout is None:
        d = din or dout
        return math.atan2(d[1], d[0])
    a, b = math.atan2(din[1], din[0]), math.atan2(dout[1], dout[0])
    return a + ((b - a + math.pi) % (2 * math.pi) - math.pi) / 2


def rename(xml, name):
    """Give the first object in xml (the outermost one) the name name."""
    return re.sub(r'name=("[^"]*"|\'[^\']*\')', lambda m: 'name=' + quoteattr(name), xml, count=1)


# ---- the converter ---------------------------------------------------------------------------------------------
class Converter:
    def __init__(self, root, slide_part, slide_w, slide_h, theme_colors=None):
        self.root = root
        # theme_colors maps a colour (any SVG colour, or currentColor) to a theme colour name (tx1, accent1, ...):
        # that paint is written as the theme colour, so the shape follows the deck's theme.
        self.theme = theme_map(theme_colors)
        self.slide_part = slide_part
        self.defs = Ids()
        for el in root.iter():
            if isinstance(el.tag, str) and el.get('id'):
                self.defs.setdefault(el.get('id'), el)
        self.next_id = 2
        self.stats = Counter()
        self.warn = Counter()
        self.approx = Counter()
        apply_css(root, self.warn)
        UNKNOWN_PAINT.clear()
        self.bool_points = 0
        self._shadow = None
        self.base_style = {'fill': '#000000', '_opacity': 1.0, 'font-family': 'Arial', 'font-size': '12'}
        self._in_marker = set()
        vb = [float(v) for v in _NUM.findall(root.get('viewBox') or '')]
        if len(vb) == 4:
            vx, vy, vw, vh = vb
        else:
            vx = vy = 0.0
            vw, vh = num(root.get('width'), 100.0), num(root.get('height'), 100.0)
        # SVG draws nothing for a viewBox or a size with no area
        self.empty = not (vw > 0 and vh > 0 and math.isfinite(vw) and math.isfinite(vh))
        if self.empty:
            vw = vh = 1.0
        self.vb = (vx, vy, vw, vh)
        # Fit the figure inside the slide, centred, never stretched. A 16:9 figure fills the slide.
        self.fit = fit_box(vw, vh, slide_w, slide_h)
        fx, fy, fw, fh = self.fit
        self.k = fw / vw
        self.m0 = (self.k, 0.0, 0.0, fh / vh, fx - vx * self.k, fy - vy * fh / vh)
        self.viewport = None
        # The drawing is cut at the outermost viewport: the viewBox, or with an absolute width and height the
        # area they show (larger than the viewBox with meet, smaller with slice). overflow on the root is
        # ignored: an SVG shown as an image (resvg, a browser's <img>, PowerPoint's own SVG picture, the picture
        # path of this tool) is always cut at its viewport, so a figure is never drawn past its box.
        ux0, uy0, ux1, uy1 = vx, vy, vx + vw, vy + vh
        w, h = root.get('width'), root.get('height')
        if len(vb) == 4 and w and h and not w.strip().endswith('%') and not h.strip().endswith('%'):
            vm = viewbox_matrix(root.get('viewBox'), num(w), num(h), root.get('preserveAspectRatio'))
            vi = mat_inv(vm) if vm else None
            if vi and num(w) > 0 and num(h) > 0:
                (ax, ay), (bx, by) = mat_apply(vi, 0, 0), mat_apply(vi, num(w), num(h))
                ux0, uy0, ux1, uy1 = min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)
        (ex0, ey0), (ex1, ey1) = mat_apply(self.m0, ux0, uy0), mat_apply(self.m0, ux1, uy1)
        self.viewport = (min(ex0, ex1), min(ey0, ey1), max(ex0, ex1), max(ey0, ey1))

    # -- ids and names
    def new_id(self):
        self.next_id += 1
        return self.next_id

    def name_of(self, el, fallback):
        """The name an object gets in PowerPoint's selection pane (and so in its animation list): what the SVG calls
        the element. A label meant for people (data-name, Inkscape's label, aria-label, <title>) comes before the id."""
        for a in ('data-name', '{http://www.inkscape.org/namespaces/inkscape}label', 'aria-label'):
            v = el.get(a)
            if v and v.strip():
                return v.strip()
        for ch in el:
            if isinstance(ch.tag, str) and local(ch.tag) == 'title' and (ch.text or '').strip():
                return ' '.join(ch.text.split())[:80]
        for a in ('id', 'data-part', 'data-panel', 'data-role'):
            v = el.get(a)
            if v:
                return v
        return fallback

    # -- style
    def style_of(self, el, parent):
        st = dict(parent)
        for a in INHERITED:
            v = el.get(a)
            if v is not None and v.strip() != 'inherit':
                st[a] = v.strip()
        css = el.get('style')
        if css:
            for part in css.split(';'):
                if ':' in part:
                    k, v = part.split(':', 1)
                    k = k.strip()
                    if k in INHERITED and v.strip() != 'inherit':
                        st[k] = v.strip()
                    elif k == 'marker':
                        st['marker-start'] = st['marker-mid'] = st['marker-end'] = v.strip()
        for k in ('fill', 'stroke'):
            own = style_prop(el, k) or el.get(k)
            if own is not None:
                st['_cc_' + k] = own.strip().lower() == 'currentcolor'
            if st.get('_cc_' + k):
                # currentColor takes the color property of the element that is painted (black by default)
                st[k] = self.current_color(st)
            if st.get(k) in ('context-fill', 'context-stroke'):
                # the paint of the element that uses the marker; outside a marker it is none
                ctx = st.get('_ctx')
                st[k] = ctx[0 if st[k] == 'context-fill' else 1] if ctx else 'none'
        st['_opacity'] = parent.get('_opacity', 1.0) * num(el.get('opacity'), 1.0)
        st['_nss'] = el.get('vector-effect') == 'non-scaling-stroke'
        vis = el.get('visibility')
        if vis in ('visible', 'hidden', 'collapse'):
            st['_visibility'] = vis      # inherited; a child may set visible again
        if el.get('mix-blend-mode') not in (None, 'normal'):
            self.warn['mix-blend-mode %s dropped' % el.get('mix-blend-mode')] += 1
        for a in ('filter', 'clip-path', 'mask'):
            v = el.get(a)
            if v and v != 'none':
                st['_' + a] = v
        return st

    def current_color(self, st, color=None):
        """The value of currentColor for an element with style st: its color property, or a theme colour."""
        if 'currentcolor' in self.theme:
            return 'scheme:' + self.theme['currentcolor']
        c = color or st.get('color') or 'black'
        return 'black' if c.strip().lower() == 'currentcolor' else c

    # -- fills and strokes
    def solid_xml(self, rgb, alpha):
        scheme = rgb[7:] if rgb.startswith('scheme:') else self.theme.get(rgb)
        if scheme:
            self.stats['paints written as theme colours'] += 1
            if alpha < 0.999:
                return '<a:schemeClr val="%s"><a:alpha val="%d"/></a:schemeClr>' % (scheme, round(alpha * 100000))
            return '<a:schemeClr val="%s"/>' % scheme
        if alpha < 0.999:
            return '<a:srgbClr val="%s"><a:alpha val="%d"/></a:srgbClr>' % (rgb, round(alpha * 100000))
        return '<a:srgbClr val="%s"/>' % rgb

    def stops_of(self, g):
        seen = set()
        while g is not None and id(g) not in seen:
            seen.add(id(g))
            stops = [s for s in g if local(s.tag) == 'stop']
            if stops:
                out = []
                for s in stops:
                    css = {}
                    if s.get('style'):
                        for part in s.get('style').split(';'):
                            if ':' in part:
                                k, v = part.split(':', 1)
                                css[k.strip()] = v.strip()
                    sc = css.get('stop-color', s.get('stop-color', '#000000'))
                    if sc.strip().lower() == 'currentcolor':
                        sc = next((a.get('color') for a in [s] + list(s.iterancestors()) if a.get('color')), 'black')
                    col = parse_color(sc) or ('000000', 1.0)
                    if col[0].startswith('scheme:'):
                        col = ('000000', col[1])
                    o = num(css.get('offset', s.get('offset')), 0.0)
                    op = num(css.get('stop-opacity', s.get('stop-opacity')), 1.0)
                    o = max(0.0, min(1.0, o), out[-1][0] if out else 0.0)     # SVG: never before the stop before
                    out.append((o, col[0], col[1] * op))
                return out
            href = g.get('{%s}href' % XLINK) or g.get('href')
            g = self.defs.get(frag(href))
        return []

    def color_at(self, stops, t, linear=False):
        """The colour (RRGGBB, alpha) of a gradient at t: sRGB interpolation, as SVG's default
        color-interpolation, or linear light (linear=True, color-interpolation=linearRGB)."""
        if t <= stops[0][0]:
            return stops[0][1], stops[0][2]
        if t >= stops[-1][0]:
            return stops[-1][1], stops[-1][2]
        for (o0, c0, a0), (o1, c1, a1) in zip(stops, stops[1:]):
            if o0 <= t <= o1:
                f = 0.0 if o1 == o0 else (t - o0) / (o1 - o0)
                return mix_rgb(c0, c1, f, linear), a0 * (1 - f) + a1 * f
        return stops[-1][1], stops[-1][2]

    def grad_attr(self, g, name):
        """An attribute of a gradient, or of the gradients it refers to with href (SVG inherits them)."""
        seen = set()
        while g is not None and id(g) not in seen:
            seen.add(id(g))
            if g.get(name) is not None:
                return g.get(name)
            href = g.get('{%s}href' % XLINK) or g.get('href')
            g = self.defs.get(frag(href))
        return None

    def spread_stops(self, stops, t0, t1, spread, alpha_mul, linear=False):
        """PowerPoint stops (gs elements) for the part t0..t1 of the gradient line, with spreadMethod spread. Each
        stop of the SVG gradient that falls inside lands where SVG puts it; the ends get the colour that SVG has there.
        None when reflect or repeat would need more stops than is reasonable."""
        span = t1 - t0
        if spread in ('reflect', 'repeat') and span > 40:
            return None

        def at(t):
            if spread == 'repeat':
                t -= math.floor(t)
            elif spread == 'reflect':
                t = t % 2.0
                t = t if t <= 1.0 else 2.0 - t
            return self.color_at(stops, t, linear)
        marks = {t0, t1}
        if spread in ('reflect', 'repeat'):
            for k in range(int(math.floor(t0)) - 1, int(math.ceil(t1)) + 1):
                for o, _, _ in stops:
                    marks.add(k + (1.0 - o if spread == 'reflect' and k % 2 else o))
                marks.add(float(k))
        else:
            marks.update(o for o, _, _ in stops)
        eps = 1e-9 * max(1.0, abs(t0), abs(t1))
        out = []
        for m in sorted(x for x in marks if t0 <= x <= t1):
            pos = (m - t0) / span
            if spread == 'pad':
                # a hard stop (two stops at one offset) gives two PowerPoint stops at one position
                same = [x for x in stops if abs(x[0] - m) <= eps]
                sides = [(same[0][1], same[0][2]), (same[-1][1], same[-1][2])] if len(same) > 1 else [at(m)]
            else:
                # the colour just before and just after the mark: a jump where a repeat starts again
                sides = [at(m - eps) if m > t0 else at(m), at(m + eps) if m < t1 else at(m)]
            for c, a in sides:
                item = (pos, c, a)
                if not out or out[-1] != item:
                    out.append(item)
        if len(out) > 100:
            out = thin_stops(out)
        if len(out) > 100:
            if spread != 'pad':
                return None
            # more colour changes than PowerPoint is given: sample the gradient at 100 even positions
            self.approx['gradient with more than 100 stops: sampled at 100'] += 1
            out = [(k / 99.0,) + at(t0 + span * k / 99.0) for k in range(100)]
        if not linear:
            out, added, residual = srgb_stops(out)
            if added:
                self.stats['gradients given in-between stops for sRGB blending'] += 1
            if residual > BLEND_VISIBLE:
                self.approx['gradient blend: stop limit reached, colours between stops off by more than 8 levels'] += 1
        return ''.join('<a:gs pos="%d">%s</a:gs>' % (round(pos * 100000), self.solid_xml(c, a * alpha_mul))
                       for pos, c, a in out)

    def grad_xml(self, gid, alpha_mul, geo):
        """Return a <a:gradFill> for the gradient gid, or None. geo describes the shape box in slide EMU.
        The gradient's own space (gradientUnits, gradientTransform, href) is mapped onto the shape's unrotated box.
        A linear gradient becomes PowerPoint's angle (the direction in which the colour changes, in the box) and stops
        placed where SVG puts the colours along it; PowerPoint spans the box corners, so end stops are added."""
        g = self.defs.get(gid)
        if g is None:
            self.warn['gradient: unknown id'] += 1
            return None
        kind = local(g.tag)
        if kind == 'pattern':
            self.approx['pattern fill: solid fallback'] += 1
            for ch in g:
                if local(ch.tag) in ('rect', 'path', 'circle'):
                    c = parse_color(ch.get('fill'))
                    if c:
                        return '<a:solidFill>%s</a:solidFill>' % self.solid_xml(c[0], c[1] * alpha_mul)
            return None
        if kind not in ('linearGradient', 'radialGradient'):
            self.warn['fill: unsupported paint server %s' % kind] += 1
            return None
        stops = self.stops_of(g)
        if not stops:
            return None
        if len(stops) == 1:
            return '<a:solidFill>%s</a:solidFill>' % self.solid_xml(stops[0][1], stops[0][2] * alpha_mul)
        units = self.grad_attr(g, 'gradientUnits') or 'objectBoundingBox'
        # color-interpolation is not read: no mainstream renderer honours it on gradients (resvg, LibreOffice and the
        # browsers draw sRGB, as does the SVG picture path and every preview), so every gradient is blended as sRGB
        linear = False
        spread = self.grad_attr(g, 'spreadMethod') or 'pad'
        spread = spread if spread in ('reflect', 'repeat') else 'pad'
        gt = self.grad_attr(g, 'gradientTransform')
        ux0, uy0, uw, uh = geo['ubox']
        if units == 'objectBoundingBox' and (uw <= 0 or uh <= 0):
            return None                 # SVG does not paint a bounding-box gradient on a shape with no area
        # gradient space -> user space -> slide -> the shape's unrotated box, measured from its corner
        A = parse_transform(gt)
        if units == 'objectBoundingBox':
            A = mat_mul((uw, 0.0, 0.0, uh, ux0, uy0), A)
        bx, by, bw, bh, rot = geo['x'], geo['y'], geo['w'], geo['h'], geo['rot']
        cr, sr = math.cos(-rot), math.sin(-rot)
        to_box = mat_mul((cr, sr, -sr, cr, bw / 2.0, bh / 2.0), (1.0, 0.0, 0.0, 1.0, -(bx + bw / 2.0), -(by + bh / 2.0)))
        A = mat_mul(mat_mul(to_box, geo['M']), A)
        Ai = mat_inv(A)
        if Ai is None:
            c = stops[-1]
            return '<a:solidFill>%s</a:solidFill>' % self.solid_xml(c[1], c[2] * alpha_mul)
        if gt:
            self.stats['gradient transforms applied'] += 1

        def getn(name, default):
            return num(self.grad_attr(g, name), default)

        if kind == 'linearGradient':
            x1, y1, x2, y2 = getn('x1', 0.0), getn('y1', 0.0), getn('x2', 1.0), getn('y2', 0.0)
            dx, dy = x2 - x1, y2 - y1
            dd = dx * dx + dy * dy
            if dd < 1e-18:
                c = stops[-1]
                return '<a:solidFill>%s</a:solidFill>' % self.solid_xml(c[1], c[2] * alpha_mul)
            # t(q) = ((A^-1 q - p1) . d) / |d|^2 on the box; its gradient n is the direction PowerPoint needs
            nx, ny = (Ai[0] * dx + Ai[1] * dy) / dd, (Ai[2] * dx + Ai[3] * dy) / dd
            ts = []
            for qx, qy in ((0, 0), (bw, 0), (0, bh), (bw, bh)):
                px, py = mat_apply(Ai, qx, qy)
                ts.append(((px - x1) * dx + (py - y1) * dy) / dd)
            tmin, tmax = min(ts), max(ts)
            if tmax - tmin < 1e-9 or math.hypot(nx, ny) == 0:
                c = self.color_at(stops, min(1.0, max(0.0, tmin)))
                return '<a:solidFill>%s</a:solidFill>' % self.solid_xml(c[0], c[1] * alpha_mul)
            gs = self.spread_stops(stops, tmin, tmax, spread, alpha_mul, linear)
            if gs is None:
                self.warn['gradient spreadMethod %s with too many repeats: drawn as pad' % spread] += 1
                gs = self.spread_stops(stops, tmin, tmax, 'pad', alpha_mul, linear)
            angle = math.degrees(math.atan2(ny, nx)) % 360.0
            return ('<a:gradFill rotWithShape="1"><a:gsLst>%s</a:gsLst><a:lin ang="%d" scaled="0"/></a:gradFill>'
                    % (gs, round(angle * 60000) % 21600000))
        # radial. PowerPoint's circle path grows from the focus (fillToRect) and reaches 100 % at the box corner
        # farthest from it, in box fractions (so it stretches with the box, like SVG's bounding-box units).
        cx, cy, r = getn('cx', 0.5), getn('cy', 0.5), getn('r', 0.5)
        fx, fy = getn('fx', cx), getn('fy', cy)
        if r <= 0:
            c = stops[-1]
            return '<a:solidFill>%s</a:solidFill>' % self.solid_xml(c[1], c[2] * alpha_mul)
        N = mat_mul((1.0 / bw if bw else 1.0, 0.0, 0.0, 1.0 / bh if bh else 1.0, 0.0, 0.0), A)
        C = mat_apply(N, cx, cy)
        F = mat_apply(N, fx, fy)
        # the circle of radius r becomes an ellipse in box fractions: its semi-axes are the singular values of r * N
        a, b, c_, d = N[0] * r, N[1] * r, N[2] * r, N[3] * r
        p_ = (a * a + b * b + c_ * c_ + d * d) / 2.0
        q_ = math.sqrt(max(0.0, p_ * p_ - (a * d - b * c_) ** 2))
        s1, s2 = math.sqrt(p_ + q_), math.sqrt(max(0.0, p_ - q_))
        rho = math.sqrt(s1 * s2)
        if rho <= 0:
            c = stops[-1]
            return '<a:solidFill>%s</a:solidFill>' % self.solid_xml(c[1], c[2] * alpha_mul)
        if s1 > 1.02 * s2:
            self.approx['radial gradient: elliptical, drawn as a circle of the same area'] += 1
        if math.hypot(F[0] - C[0], F[1] - C[1]) > 0.02 * rho:
            self.approx['radial gradient: focal point away from the centre, drawn from the focus'] += 1
        if num(self.grad_attr(g, 'fr'), 0.0) > 0:
            self.approx['radial gradient: focal radius ignored'] += 1
        P = (min(1.0, max(0.0, F[0])), min(1.0, max(0.0, F[1])))
        if P != F:
            self.approx['radial gradient: centre outside the shape, moved to its edge'] += 1
        R = max(math.hypot(P[0] - x, P[1] - y) for x, y in ((0, 0), (1, 0), (0, 1), (1, 1)))
        gs = self.spread_stops(stops, 0.0, R / rho, spread, alpha_mul, linear)
        if gs is None:
            self.warn['gradient spreadMethod %s with too many repeats: drawn as pad' % spread] += 1
            gs = self.spread_stops(stops, 0.0, R / rho, 'pad', alpha_mul, linear)
        l, t = round(P[0] * 100000), round(P[1] * 100000)
        return ('<a:gradFill rotWithShape="1"><a:gsLst>%s</a:gsLst><a:path path="circle"><a:fillToRect l="%d" t="%d" '
                'r="%d" b="%d"/></a:path></a:gradFill>' % (gs, l, t, 100000 - l, 100000 - t))

    def fill_xml(self, st, geo, closed=True):
        v = st.get('fill', '#000000')
        am = st['_opacity'] * num(st.get('fill-opacity'), 1.0)
        gid = url_id(v)
        if gid:
            x = self.grad_xml(gid, am, geo)
            return x or '<a:noFill/>'
        c = parse_color(v)
        if c is None:
            return '<a:noFill/>'
        return '<a:solidFill>%s</a:solidFill>' % self.solid_xml(c[0], c[1] * am)

    def line_xml(self, st, scale, geo, ends=''):
        if st.get('_nss'):
            scale = self.k          # vector-effect non-scaling-stroke: the width is in the figure's own units
        v = st.get('stroke', 'none')
        sw = num(st.get('stroke-width'), 1.0) * scale
        gid = url_id(v)
        c = None if gid else parse_color(v)
        if (c is None and not gid) or sw <= 0:
            return '<a:ln><a:noFill/></a:ln>'
        am = st['_opacity'] * num(st.get('stroke-opacity'), 1.0)
        if gid:
            fill = self.grad_xml(gid, am, geo) or '<a:noFill/>'
        else:
            fill = '<a:solidFill>%s</a:solidFill>' % self.solid_xml(c[0], c[1] * am)
        cap = {'round': 'rnd', 'square': 'sq'}.get(st.get('stroke-linecap', 'butt'), 'flat')
        join = st.get('stroke-linejoin', 'miter')
        jx = {'round': '<a:round/>', 'bevel': '<a:bevel/>'}.get(join, '<a:miter lim="%d"/>' % round(num(st.get('stroke-miterlimit'), 4.0) * 100000))
        dash = ''
        da = st.get('stroke-dasharray')
        if da and da != 'none' and abs(num(st.get('stroke-dashoffset'), 0.0)) > 1e-9:
            self.approx['stroke-dashoffset ignored (dashes start at the line start)'] += 1
        if da and da != 'none':
            vals = [float(x) for x in _NUM.findall(da)]
            if vals and sum(vals) > 0:
                if len(vals) % 2:
                    vals = vals * 2
                sw_u = sw / scale if scale else 1.0
                ds = []
                for i in range(0, len(vals), 2):
                    d_ = vals[i] / sw_u * 100000
                    g_ = vals[i + 1] / sw_u * 100000
                    if d_ < 100000:
                        # PowerPoint draws a dash shorter than one line width as a solid line. Use a flat-capped
                        # dash of one line width and keep the period.
                        g_ = max(1000, d_ + g_ - 100000)
                        d_ = 100000
                        cap = 'flat'
                        self.approx['dash shorter than the line width: one width long, flat ends'] += 1
                    ds.append('<a:ds d="%d" sp="%d"/>' % (max(1, round(d_)), max(1, round(g_))))
                dash = '<a:custDash>%s</a:custDash>' % ''.join(ds)
        return '<a:ln w="%d" cap="%s">%s%s%s%s</a:ln>' % (max(1, round(sw)), cap, fill, dash, jx, ends)

    def effect_xml(self, st, scale):
        f = st.get('_filter')
        if not f:
            return ''
        fid = url_id(f)
        flt = self.defs.get(fid) if fid else None
        if flt is None:
            self.warn['filter: unknown id'] += 1
            return ''
        kids = [local(c.tag) for c in flt]
        if 'feDropShadow' in kids:
            ds = [c for c in flt if local(c.tag) == 'feDropShadow'][0]
            dx, dy = num(ds.get('dx'), 2.0) * scale, num(ds.get('dy'), 2.0) * scale
            sd = num(ds.get('stdDeviation'), 2.0) * scale
            col = parse_color(ds.get('flood-color', '#000000')) or ('000000', 1.0)
            op = num(ds.get('flood-opacity'), 1.0) * col[1] * st['_opacity']
            self.stats['drop shadows -> outer shadow'] += 1
            self._shadow = (dx, dy, 2 * sd)
            rest = [k for k in kids if k != 'feDropShadow']
            if rest:
                self.warn['filter primitive dropped (%s)' % '+'.join(rest)] += 1
            return ('<a:effectLst><a:outerShdw blurRad="%d" dist="%d" dir="%d" algn="ctr" rotWithShape="0">%s</a:outerShdw></a:effectLst>'
                    % (round(sd * 2), round(math.hypot(dx, dy)), round((math.degrees(math.atan2(dy, dx)) % 360) * 60000) % 21600000,
                       self.solid_xml(col[0], op)))
        if kids == ['feGaussianBlur']:
            sd = num(flt[0].get('stdDeviation'), 1.0) * scale
            self.approx['blur filter -> soft edge'] += 1
            return '<a:effectLst><a:softEdge rad="%d"/></a:effectLst>' % max(1, round(sd * 1.5))
        if 'feMerge' in kids:
            self.warn['glow filter (blur + merge) dropped'] += 1
        else:
            self.warn['filter dropped (%s)' % '+'.join(kids)] += 1
        return ''

    # -- shape emitters. Each returns (xml, bbox) with bbox in slide EMU, or None.
    def shape_header(self, el, name, tag='sp', txbox=False):
        sid = self.new_id()
        if tag == 'cxnSp':
            return sid, '<p:cxnSp><p:nvCxnSpPr><p:cNvPr id="%d" name=%s/><p:cNvCxnSpPr/><p:nvPr/></p:nvCxnSpPr>' % (sid, quoteattr(name))
        return sid, '<p:sp><p:nvSpPr><p:cNvPr id="%d" name=%s/><p:cNvSpPr%s/><p:nvPr/></p:nvSpPr>' % (sid, quoteattr(name), ' txBox="1"' if txbox else '')

    def stroke_scale(self, st, M):
        """Count a stroke under a non-uniform scale: PowerPoint has one width per line, SVG's varies with the
        direction."""
        if st.get('_nss') or st.get('stroke', 'none') == 'none' or num(st.get('stroke-width'), 1.0) <= 0:
            return
        sx, sy = math.hypot(M[0], M[1]), math.hypot(M[2], M[3])
        if abs(sx - sy) > 0.02 * max(sx, sy):
            self.approx['stroke under a non-uniform scale: one width used'] += 1

    def emit_box_shape(self, el, st, M, ubox, prst, adj=None, name=''):
        """Rect, round rect or ellipse as a preset shape. ubox = (x, y, w, h) in user units."""
        x, y, w, h = ubox
        sx, sy, rot, shear_ok, flip = decompose(M)
        if not shear_ok or flip:
            return None
        cx_, cy_ = mat_apply(M, x + w / 2.0, y + h / 2.0)
        W, H = w * sx, h * sy
        geo = dict(x=cx_ - W / 2, y=cy_ - H / 2, w=W, h=H, rot=rot, ubox=ubox, M=M)
        scale = math.sqrt(abs(M[0] * M[3] - M[1] * M[2]))
        self.stroke_scale(st, M)
        sid, head = self.shape_header(el, name or self.name_of(el, prst))
        rot_attr = ' rot="%d"' % round((math.degrees(rot) % 360) * 60000) if abs(rot) > 1e-9 else ''
        av = '<a:avLst/>' if adj is None else '<a:avLst><a:gd name="adj" fmla="val %d"/></a:avLst>' % adj
        xml = (head + '<p:spPr><a:xfrm%s><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm><a:prstGeom prst="%s">%s</a:prstGeom>%s%s%s</p:spPr></p:sp>'
               % (rot_attr, round(geo['x']), round(geo['y']), max(1, round(W)), max(1, round(H)), prst, av,
                  self.fill_xml(st, geo), self.line_xml(st, scale, geo), self.effect_xml(st, scale)))
        self.stats['shapes'] += 1
        self.shadow_check(rot_bbox(geo['x'], geo['y'], W, H, rot))
        return xml, rot_bbox(geo['x'], geo['y'], W, H, rot)

    def shadow_check(self, bbox):
        """Count a shadow (just written by effect_xml) that reaches past the viewport, where SVG cuts it."""
        sh, self._shadow = self._shadow, None
        if not sh or not self.viewport or not bbox:
            return
        dx, dy, blur = sh
        x0, y0, x1, y1 = self.viewport
        if (bbox[0] + dx - blur < x0 or bbox[1] + dy - blur < y0 or bbox[2] + dx + blur > x1
                or bbox[3] + dy + blur > y1):
            self.approx['shadow reaching past the edge of the figure kept'] += 1

    def emit_line(self, el, st, M):
        x1, y1, x2, y2 = (num(el.get(a)) for a in ('x1', 'y1', 'x2', 'y2'))
        return self.emit_segments(el, st, M, [('M', (x1, y1)), ('L', (x2, y2))], force_line=True)

    def emit_segments(self, el, st, M, segs, force_line=False, ubox_ref=None):
        """Lines as connectors. Anything else as a freeform (custGeom)."""
        if not segs:
            return None
        scale = math.sqrt(abs(M[0] * M[3] - M[1] * M[2]))
        self.stroke_scale(st, M)
        # transform segments to slide EMU
        tsegs = []
        for s in segs:
            if s[0] == 'Z':
                tsegs.append(s)
            else:
                tsegs.append((s[0],) + tuple(mat_apply(M, p[0], p[1]) for p in s[1:]))
        bb = segs_bbox(tsegs)
        if bb is None:
            return None
        x0, y0, x1, y1 = bb
        ub = segs_bbox(segs)
        ubox = ubox_ref or (ub[0], ub[1], ub[2] - ub[0], ub[3] - ub[1])
        geo = dict(x=x0, y=y0, w=x1 - x0, h=y1 - y0, rot=0.0, ubox=ubox, M=M)
        name = self.name_of(el, local(el.tag))
        eff = self.effect_xml(st, scale)
        simple_line = (len(tsegs) == 2 and tsegs[0][0] == 'M' and tsegs[1][0] == 'L')
        if simple_line:
            (sx_, sy_), (ex_, ey_) = tsegs[0][1], tsegs[1][1]
            sid, head = self.shape_header(el, name, 'cxnSp')
            flip = (' flipH="1"' if ex_ < sx_ else '') + (' flipV="1"' if ey_ < sy_ else '')
            xml = (head + '<p:spPr><a:xfrm%s><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm><a:prstGeom prst="line"><a:avLst/></a:prstGeom>%s%s</p:spPr></p:cxnSp>'
                   % (flip, round(x0), round(y0), round(x1 - x0), round(y1 - y0),
                      self.line_xml(st, scale, geo), eff))
            self.stats['shapes'] += 1
            self.shadow_check((x0, y0, x1, y1))
            return xml, (x0, y0, x1, y1)
        if not any(s[0] in 'LC' for s in tsegs):
            self._shadow = None
            return None                 # only moves: nothing to draw (a path of moveTo alone is not written)
        W, H = max(1.0, x1 - x0), max(1.0, y1 - y0)
        parts = []
        closed_all = True
        for s in tsegs:
            if s[0] == 'M':
                parts.append('<a:moveTo><a:pt x="%d" y="%d"/></a:moveTo>' % (round(s[1][0] - x0), round(s[1][1] - y0)))
            elif s[0] == 'L':
                parts.append('<a:lnTo><a:pt x="%d" y="%d"/></a:lnTo>' % (round(s[1][0] - x0), round(s[1][1] - y0)))
            elif s[0] == 'C':
                parts.append('<a:cubicBezTo>%s</a:cubicBezTo>' % ''.join('<a:pt x="%d" y="%d"/>' % (round(p[0] - x0), round(p[1] - y0)) for p in s[1:]))
            else:
                parts.append('<a:close/>')
        closed = tsegs[-1][0] == 'Z'
        # An open path with a fill is closed by the fill itself in SVG and PowerPoint alike.
        fill = self.fill_xml(st, geo)
        sid, head = self.shape_header(el, name)
        xml = (head + '<p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
               '<a:custGeom><a:avLst/><a:gdLst/><a:ahLst/><a:cxnLst/><a:rect l="0" t="0" r="r" b="b"/>'
               '<a:pathLst><a:path w="%d" h="%d">%s</a:path></a:pathLst></a:custGeom>%s%s%s</p:spPr></p:sp>'
               % (round(x0), round(y0), round(W), round(H), round(W), round(H), ''.join(parts), fill,
                  self.line_xml(st, scale, geo), eff))
        self.stats['shapes'] += 1
        self.shadow_check((x0, y0, x1, y1))
        return xml, (x0, y0, x1, y1)

    # -- markers. PowerPoint's own line ends (headEnd, tailEnd) come in a few fixed shapes, sized in steps of the line
    # width and placed by their own rules, so they match an SVG marker only by chance: the marker's geometry is drawn.
    def with_markers(self, el, tag, st, M, item):
        """Draw the markers of a path, line, polyline or polygon. Returns item, or a group of item and its markers."""
        if tag not in MARKED:
            return item
        keys = [k for k in ('marker-start', 'marker-mid', 'marker-end') if st.get(k) and st.get(k) != 'none']
        if not keys:
            return item
        joins = set()
        try:
            if tag == 'path':
                segs = parse_path(el.get('d', ''), joins)
            else:
                segs = self.shape_segs(el, tag)
        except ValueError:
            return item
        verts = marker_vertices(segs, joins)
        if not verts:
            return item
        drawn = []
        for key in keys:
            mid = url_id(st[key])
            mk = self.defs.get(mid) if mid else None
            if mk is None or local(mk.tag) != 'marker':
                self.warn['marker: unknown id'] += 1
                continue
            if key == 'marker-start':
                at = verts[:1]
            elif key == 'marker-end':
                at = verts[-1:]
            else:
                at = verts[1:-1]
            for v in at:
                drawn.extend(self.draw_marker(mk, st, M, v, key, v is verts[0]))
        if not drawn:
            return item
        if item is None:
            return drawn[0] if len(drawn) == 1 else self.wrap_group(drawn, self.name_of(el, 'Arrow'))
        return self.wrap_group([item] + drawn, self.name_of(el, 'Arrow'))

    def draw_marker(self, mk, st, M, vert, key, is_start):
        """One instance of the marker mk at the vertex vert of an element with style st and matrix M."""
        if id(mk) in self._in_marker:
            self.warn['marker: drawn inside itself, skipped'] += 1
            return []
        pt, din, dout = vert
        orient = (mk.get('orient') or '0').strip()
        if orient in ('auto', 'auto-start-reverse'):
            ang = vertex_angle(din, dout)
            if orient == 'auto-start-reverse' and is_start:
                ang += math.pi
        else:
            ang = parse_angle(orient) or 0.0
        k = 1.0 if mk.get('markerUnits') == 'userSpaceOnUse' else num(st.get('stroke-width'), 1.0)
        mw, mh = num(mk.get('markerWidth'), 3.0), num(mk.get('markerHeight'), 3.0)
        vbm = viewbox_matrix(mk.get('viewBox'), mw, mh, mk.get('preserveAspectRatio'))
        if mw <= 0 or mh <= 0 or k <= 0 or vbm is None:
            return []                   # SVG draws nothing for these
        vb = [float(v) for v in _NUM.findall(mk.get('viewBox') or '')]
        vx, vy, vw, vh = vb if len(vb) == 4 else (0.0, 0.0, mw, mh)
        ref = []
        for v, lo, size in ((mk.get('refX'), vx, vw), (mk.get('refY'), vy, vh)):
            words = {'left': 0.0, 'top': 0.0, 'center': 0.5, 'right': 1.0, 'bottom': 1.0}
            ref.append(lo + words[v.strip()] * size if v and v.strip() in words else num(v, 0.0))
        rx, ry = mat_apply(vbm, ref[0], ref[1])
        c, s = math.cos(ang), math.sin(ang)
        # vertex <- rotation <- marker units <- reference point moved to the origin; then the viewBox inside the viewport
        Mv = mat_mul(mat_mul(mat_mul(M, (c, s, -s, c, pt[0], pt[1])), (k, 0.0, 0.0, k, 0.0, 0.0)),
                     (1.0, 0.0, 0.0, 1.0, -rx, -ry))
        sm = dict(self.base_style)
        sm['_ctx'] = (st.get('fill', '#000000'), st.get('stroke', 'none'))
        for a in reversed(list(mk.iterancestors())):
            sm = self.style_of(a, sm)
        sm = self.style_of(mk, sm)
        sm['_opacity'] = st['_opacity']
        for a in ('_filter', '_mask', '_clips'):
            if st.get(a):
                sm[a] = st[a]
        sm.pop('_clip-path', None)
        overflow = mk.get('overflow') or style_prop(mk, 'overflow') or 'hidden'
        if overflow not in ('visible', 'auto'):
            # the marker is cut at its viewport, as in SVG
            box = [mat_apply(Mv, x, y) for x, y in ((0, 0), (mw, 0), (mw, mh), (0, mh))]
            sm['_clips'] = list(sm.get('_clips', [])) + [ring_region([box])]
        self._in_marker.add(id(mk))
        try:
            items = self.walk(mk, mat_mul(Mv, vbm), sm, MAX_GROUP_DEPTH)
        finally:
            self._in_marker.discard(id(mk))
        if not items:
            return []
        self.stats['markers drawn'] += 1
        name = {'marker-start': 'Marker start', 'marker-end': 'Marker end'}.get(key, 'Marker mid')
        if len(items) == 1:
            return [(rename(items[0][0], name), items[0][1])]
        return [self.wrap_group(items, name)]

    def emit_image(self, el, st, M):
        href = el.get('{%s}href' % XLINK) or el.get('href') or ''
        m = re.match(r'data:image/(png|jpeg|jpg|gif);base64,(.*)', href, re.S)
        if not m:
            self.warn['image: not a raster data URI, dropped'] += 1
            return None
        x, y, w, h = (num(el.get(a)) for a in ('x', 'y', 'width', 'height'))
        sx, sy, rot, shear_ok, flip = decompose(M)
        if not shear_ok:
            self.warn['image: sheared or mirrored, dropped'] += 1
            return None
        data = base64.b64decode(m.group(2))
        src = ''
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(data))
            iw, ih = im.size
        except Exception:
            im, iw, ih = None, 0, 0
        par = (el.get('preserveAspectRatio') or 'xMidYMid meet').split()
        if iw and ih and w > 0 and h > 0 and par and par[0] != 'none':
            # the picture keeps its own shape inside x, y, w, h: letterboxed (meet) or cut to the box (slice)
            vbm = viewbox_matrix('0 0 %d %d' % (iw, ih), w, h, ' '.join(par))
            fx, fy, fw, fh = x + vbm[4], y + vbm[5], iw * vbm[0], ih * vbm[3]
            if 'slice' in par[1:]:
                src = '<a:srcRect l="%d" t="%d" r="%d" b="%d"/>' % tuple(round(v * 100000) for v in (
                    (x - fx) / fw, (y - fy) / fh, (fx + fw - x - w) / fw, (fy + fh - y - h) / fh))
            else:
                x, y, w, h = fx, fy, fw, fh
        rendering = el.get('image-rendering') or style_prop(el, 'image-rendering') or ''
        if im is not None and rendering in ('pixelated', 'crisp-edges', 'optimizeSpeed') and 0 < max(iw, ih) < 1000:
            # PowerPoint smooths a scaled picture; scale it up by whole pixels first so its cells stay sharp
            k = int(math.ceil(1000.0 / max(iw, ih)))
            buf = io.BytesIO()
            im.resize((iw * k, ih * k), Image.NEAREST).save(buf, 'PNG')
            data = buf.getvalue()
        cx_, cy_ = mat_apply(M, x + w / 2.0, y + h / 2.0)
        W, H = w * sx, h * sy
        if flip:
            # a mirror: PowerPoint flips the picture in its box, then turns it by rot
            self.stats['pictures mirrored (flipV)'] += 1
        geom = '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        if st.get('_clips'):
            how = self.box_clip(st, rot_corners(cx_ - W / 2, cy_ - H / 2, W, H, rot))
            if how == 'outside':
                return None
            if how is None:
                self.warn['clip-path dropped (geometry could not be cut)'] += 1
            elif how != 'inside':
                # a picture can have any outline: the clip becomes its geometry, in the picture's unrotated frame
                c, s_ = math.cos(-rot), math.sin(-rot)
                parts = []
                for r in how:
                    q = [(c * (px - cx_) - s_ * (py - cy_) + W / 2, s_ * (px - cx_) + c * (py - cy_) + H / 2)
                         for px, py in r]
                    if flip:
                        q = [(a, H - b) for a, b in q]
                    parts.append('<a:moveTo><a:pt x="%d" y="%d"/></a:moveTo>' % (round(q[0][0]), round(q[0][1]))
                                 + ''.join('<a:lnTo><a:pt x="%d" y="%d"/></a:lnTo>' % (round(a), round(b))
                                           for a, b in q[1:]) + '<a:close/>')
                geom = ('<a:custGeom><a:avLst/><a:gdLst/><a:ahLst/><a:cxnLst/><a:rect l="0" t="0" r="r" b="b"/>'
                        '<a:pathLst><a:path w="%d" h="%d">%s</a:path></a:pathLst></a:custGeom>'
                        % (max(1, round(W)), max(1, round(H)), ''.join(parts)))
                self.stats['pictures cut to their clip'] += 1
                if st.get('_viewport'):
                    self.clip_count(st, 'cut')
        _, rid = self.slide_part.get_or_add_image_part(io.BytesIO(data))
        sid = self.new_id()
        rot_attr = ' rot="%d"' % round((math.degrees(rot) % 360) * 60000) if abs(rot) > 1e-9 else ''
        rot_attr += ' flipV="1"' if flip else ''
        xml = ('<p:pic><p:nvPicPr><p:cNvPr id="%d" name=%s/><p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>'
               '<p:blipFill><a:blip r:embed="%s"/>%s<a:stretch><a:fillRect/></a:stretch></p:blipFill>'
               '<p:spPr><a:xfrm%s><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>%s</p:spPr></p:pic>'
               % (sid, quoteattr(self.name_of(el, 'image')), rid, src, rot_attr, round(cx_ - W / 2), round(cy_ - H / 2), round(W), round(H),
                  geom))
        self.stats['pictures'] += 1
        return xml, rot_bbox(cx_ - W / 2, cy_ - H / 2, W, H, rot)

    # -- text
    def coord(self, node, name, default=None):
        """The first value of a text position attribute (x, y, dx, dy may list one value per glyph)."""
        v = node.get(name)
        if v is None:
            return default
        vals = re.split(r'[\s,]+', v.strip())
        if len(vals) > 1:
            self.approx['text: per-glyph %s list, first value used' % name] += 1
        return num(vals[0], default if default is not None else 0.0)

    def run_style(self, node, rs):
        """The run style rs changed by the attributes and style properties of a tspan (or of the text itself)."""
        rs = dict(rs)
        props = dict(node.attrib)
        for part in (node.get('style') or '').split(';'):
            if ':' in part:
                k, v = part.split(':', 1)
                props[k.strip()] = v.strip()
        if props.get('font-size'):
            rs['size'] = num(props['font-size'], rs['size'])
        if props.get('font-weight'):
            rs['bold'] = props['font-weight'] in BOLD
        if props.get('font-style'):
            rs['italic'] = props['font-style'] in ('italic', 'oblique')
        if props.get('font-family'):
            rs['family'] = first_family(props['font-family'])
        if props.get('color'):
            rs['color'] = props['color']
        if props.get('fill') and props['fill'].strip() != 'inherit':
            rs['fill'] = props['fill']
            if props['fill'].strip().lower() == 'currentcolor':
                rs['fill'] = self.current_color({}, rs.get('color'))
        if props.get('letter-spacing'):
            rs['spc'] = num(props['letter-spacing'], 0.0)
        if props.get('text-decoration'):
            rs['underline'] = 'underline' in props['text-decoration']
            rs['strike'] = 'line-through' in props['text-decoration']
            if 'overline' in props['text-decoration']:
                self.approx['text: overline dropped'] += 1
        if props.get('font-variant'):
            rs['caps'] = 'small-caps' in props['font-variant']
        bs = props.get('baseline-shift')
        if bs and bs != 'baseline' and node.tag != 'text' and local(node.tag) != 'text':
            # raised by super, lowered by sub (fractions of the size, as browsers do), or by a length
            rs['shift'] = rs.get('shift', 0.0) + {'super': -0.33 * rs['size'], 'sub': 0.2 * rs['size']}.get(
                bs, -num(bs, 0.0) * (rs['size'] if bs.strip().endswith('%') else 1.0))
        if props.get('rotate'):
            self.warn['text: per-glyph rotate dropped'] += 1
        if props.get('textLength'):
            self.approx['text: textLength ignored (natural width used)'] += 1
        return rs

    def collect_lines(self, el, st):
        """Split a <text> into lines of runs. Each run keeps its own size, weight, style, family, colour and baseline
        offset. A dx at the start of a line moves the line; a dx inside a line becomes extra spacing after the
        character before it (PowerPoint adds spc after every character of a run), so the next run starts where SVG
        puts it. Returns (lines, size, y of the text element)."""
        size0 = num(st.get('font-size'), 12.0)
        preserve = (el.get('{http://www.w3.org/XML/1998/namespace}space') == 'preserve'
                    or 'white-space: pre' in (el.get('style') or ''))
        x0, y0 = self.coord(el, 'x', 0.0), self.coord(el, 'y', 0.0)
        x0 += self.coord(el, 'dx', 0.0)
        lines = []
        state = {'y': self.coord(el, 'dy', 0.0), 'line': None, 'x': x0, 'dx': 0.0}

        def newline(x):
            ln = {'x': x, 'runs': [], 'base': None}
            lines.append(ln)
            state['line'] = ln
            return ln

        base_rs = {'size': size0, 'bold': st.get('font-weight', 'normal') in BOLD,
                   'italic': st.get('font-style') in ('italic', 'oblique'), 'fill': st.get('fill', '#000000'),
                   'underline': 'underline' in st.get('text-decoration', ''),
                   'strike': 'line-through' in st.get('text-decoration', ''),
                   'spc': num(st.get('letter-spacing'), 0.0), 'family': first_family(st.get('font-family')),
                   'shift': 0.0, 'caps': False}

        def add(s, rs):
            ln = state['line'] or newline(state['x'])
            s = s.replace('​', '')
            if not preserve:
                s = re.sub(r'[ \t\r\n]+', ' ', s)       # XML white space only: a no-break space is a glyph
                if not ln['runs'] or all(r['text'] == '' for r in ln['runs']):
                    s = s.lstrip(' ')
            if state['dx'] and s:
                prev = [r for r in ln['runs'] if r['text']]
                if not prev:
                    ln['x'] += state['dx']
                else:
                    r = prev[-1]
                    last = dict(r, text=r['text'][-1], extra=r.get('extra', 0.0) + state['dx'])
                    r['text'] = r['text'][:-1]
                    at = next(i for i, q in enumerate(ln['runs']) if q is r)
                    ln['runs'].insert(at + 1, last)
                state['dx'] = 0.0
            ln['runs'].append(dict(rs, text=s, y=state['y'] + rs.get('shift', 0.0)))

        def same_line(node, cur):
            # A tspan placed by x (and y) that continues the line: on its baseline or a script shift from it, and
            # not before its end. matplotlib writes mathtext this way, one tspan per glyph.
            if node.get('x') is None:
                return False
            big = max([r['size'] for r in cur['runs'] if r['text'].strip()] or [size0])
            y = self.coord(node, 'y') - y0 if node.get('y') is not None else state['y']
            if abs(y - state['y']) > 0.7 * big:
                return False
            if not preserve:
                # white space before a glyph placed by x is not seen: the next glyph's x overrides its advance
                for r in reversed(cur['runs']):
                    r['text'] = r['text'].rstrip(' ')
                    if r['text']:
                        break
            end = cur['x'] + sum(text_width(r['text'], r['family'], r['size'], r['bold'], r['italic'])
                                 + r['spc'] * len(r['text']) + r.get('extra', 0.0) for r in cur['runs'] if r['text'])
            gap = self.coord(node, 'x') - end + state['dx']
            if gap < -0.3 * big or gap > 2.0 * big:
                return False
            state['dx'], state['y'] = gap, y
            self.stats['text runs joined on one line'] += 1
            return True

        def walk(node, rs):
            if node is not el:
                cur = state['line']
                joined = cur is not None and any(r['text'] for r in cur['runs']) and same_line(node, cur)
                if not joined and (node.get('x') is not None or node.get('y') is not None):
                    if cur is not None and any(r['text'] for r in cur['runs']):
                        newline(self.coord(node, 'x', state['x']))
                    elif cur is None:
                        newline(self.coord(node, 'x', state['x']))
                    else:
                        cur['x'] = self.coord(node, 'x', cur['x'])
                    if node.get('y') is not None:
                        state['y'] = self.coord(node, 'y') - y0
                    state['dx'] = 0.0
                if node.get('dy') is not None:
                    state['y'] += self.coord(node, 'dy')
                if node.get('dx') is not None:
                    state['dx'] += self.coord(node, 'dx')
                rs = self.run_style(node, rs)
            if node.text:
                add(node.text, rs)
            kids = list(node)
            if node is el and kids and not (el.text or '').strip() and all(
                    local(k.tag) == 'tspan' and k.get('x') is not None and k.get('y') is not None and not len(k)
                    and not (k.tail or '').strip() and len(re.split(r'[\s,]+', k.get('x').strip())) == 1
                    for k in kids):
                # glyphs placed one by one (matplotlib's mathtext writes them grouped by font, not in reading
                # order): read them left to right, so that a line holds them in order
                kids.sort(key=lambda k: (round(self.coord(k, 'y') / max(1e-9, 0.7 * size0)), self.coord(k, 'x')))
            for ch in kids:
                if local(ch.tag) in ('tspan', 'textPath'):
                    walk(ch, rs)
                if ch.tail:
                    add(ch.tail, rs)
            if node is not el and not (node.text or len(node)):
                add('', rs)

        newline(x0)
        walk(el, self.run_style(el, base_rs))
        # drop an empty first line and lines with no content at all
        lines = [ln for ln in lines if any(r['text'] for r in ln['runs'])]
        for ln in lines:
            # the baseline of a line is that of its first run in the line's largest size (not a script)
            big = max(r['size'] for r in ln['runs'] if r['text'].strip() or r['text'])
            ln['base'] = next(r['y'] for r in ln['runs'] if r['text'] and r['size'] >= 0.95 * big)
            # strip trailing space of the line
            if not preserve and ln['runs']:
                ln['runs'][-1]['text'] = ln['runs'][-1]['text'].rstrip(' ')
        return lines, size0, y0

    def emit_text(self, el, st, M):
        tp = None
        for ch in el:
            if local(ch.tag) == 'textPath':
                tp = ch
        if tp is not None:
            M, st = self.textpath_frame(el, tp, st, M)
        lines, size0, y_text = self.collect_lines(el, st)
        if not lines:
            return None
        if st.get('_filter'):
            self.warn['filter on text dropped'] += 1
        sx, sy, rot, shear_ok, flip = decompose(M)
        if not shear_ok or flip:
            self.approx['sheared or mirrored text drawn unsheared'] += 1
        s = math.sqrt(abs(M[0] * M[3] - M[1] * M[2]))        # EMU per user unit
        family = first_family(st.get('font-family'))
        anchor = st.get('text-anchor', 'start')
        y0 = y_text if tp is None else 0.0
        if tp is not None:
            for ln in lines:
                ln['x'] = 0.0
        ax = lines[0]['x']
        base0 = y0 + lines[0]['base'] + self.baseline_offset(st, family, lines[0]['runs'][0])
        if len(lines) > 1 and abs(lines[-1]['base'] - lines[0]['base']) < 1e-6:
            self.approx['text: chunks on one baseline at different x drawn as lines'] += 1
        # line pitch from the baselines of the lines
        if len(lines) > 1:
            pitch = (lines[-1]['base'] - lines[0]['base']) / (len(lines) - 1)
        else:
            pitch = SINGLE_LINE * size0
        lsize = [max(r['size'] for r in ln['runs'] if r['text']) for ln in lines]
        p = pitch / (SINGLE_LINE * lsize[0])
        asc = (BASE_ASC + ASC_PER_P * (p - 1.0)) * lsize[0]
        top = base0 - asc + TEXT_NUDGE_EMU / s
        widths = []
        for ln in lines:
            w = sum(text_width(r['text'], r['family'], r['size'], r['bold'], r['italic'])
                    + (r['spc'] * len(r['text']) + r.get('extra', 0.0) if r['text'] else 0.0) for r in ln['runs'])
            widths.append(w)
        # A line whose x differs from the first line's is moved by a paragraph margin: PowerPoint keeps the margin
        # when the text is edited, and the box keeps its anchor point.
        xs = [ln['x'] for ln in lines]
        if anchor == 'middle':
            marg = [(2 * (x - ax), 0.0) if x >= ax else (0.0, 2 * (ax - x)) for x in xs]
        elif anchor == 'end':
            ax = max(xs)
            marg = [(0.0, ax - x) for x in xs]
        else:
            ax = min(xs)
            marg = [(x - ax, 0.0) for x in xs]
        Wb = max(w + l_ + r_ for w, (l_, r_) in zip(widths, marg)) + 0.4 * size0
        Hb = pitch * (len(lines) - 1) + SINGLE_LINE * lsize[-1] if len(lines) > 1 else SINGLE_LINE * lsize[0]
        if anchor == 'middle':
            cxl = ax
        elif anchor == 'end':
            cxl = ax - Wb / 2.0
        else:
            cxl = ax + Wb / 2.0
        cyl = top + Hb / 2.0
        csx, csy = mat_apply(M, cxl, cyl)
        W, H = Wb * s, Hb * s
        algn = {'middle': 'ctr', 'end': 'r'}.get(anchor, 'l')
        halo = st.get('paint-order', '').startswith('stroke')
        outline = self.text_outline(st, s)
        if halo and outline:
            # SVG paints the stroke first and the fill over it. PowerPoint draws a text outline over the fill, so
            # the halo is a copy of the text with the outline only, behind the text with the fill only.
            self.stats['text halos (outline copy behind)'] += 1
            back = self.text_paras(lines, st, s, algn, marg, lsize, p, outline, False)
            front = self.text_paras(lines, st, s, algn, marg, lsize, p, '', True)
        else:
            back, front = None, self.text_paras(lines, st, s, algn, marg, lsize, p, outline, True)
        if st.get('_clips'):
            corners = rot_corners(csx - W / 2, csy - H / 2, W, H, rot)
            if st.get('_viewport'):
                # against the figure's edge, the ink counts, not the box (which has room around the glyphs)
                mw = max(widths)
                ix0 = {'middle': ax - mw / 2.0, 'end': ax - mw}.get(anchor, ax)
                iy0 = base0 - 0.75 * lsize[0]
                iy1 = base0 + (pitch * (len(lines) - 1) if len(lines) > 1 else 0.0) + 0.21 * lsize[-1]
                corners = [mat_apply(M, x_, y_) for x_, y_ in ((ix0, iy0), (ix0 + mw, iy0), (ix0 + mw, iy1),
                                                                (ix0, iy1))]
            how = self.box_clip(st, corners)
            if how == 'outside':
                return None
            if how != 'inside':
                if st.get('_viewport'):
                    self.approx['text crossing the edge of the figure drawn whole'] += 1
                else:
                    self.warn['clip-path dropped (text partly clipped, drawn whole)'] += 1
        content = ' / '.join(''.join(r['text'] for r in ln['runs']) for ln in lines)
        name = self.name_of(el, None) or 'Text: ' + content[:40]
        boxes = [self.text_box(name + ' (halo)' if back else name, back, csx, csy, W, H, rot)] if back else []
        boxes.append(self.text_box(name, front, csx, csy, W, H, rot))
        self.stats['text boxes'] += 1
        if len(boxes) == 1:
            return boxes[0]
        return self.wrap_group(boxes, name)

    def baseline_offset(self, st, family, run):
        """How far below y the alphabetic baseline lies for the text's dominant-baseline (user units), from the
        font's ascent, descent and x-height as browsers use them."""
        db = st.get('dominant-baseline', 'auto')
        if db in ('auto', 'alphabetic', 'use-script', 'no-change', 'reset-size', ''):
            return 0.0
        asc, desc, xh = font_metrics(family, run['bold'], run['italic'])
        size = run['size']
        k = {'middle': xh / 2, 'central': (asc - desc) / 2, 'hanging': 0.8 * asc, 'mathematical': asc / 2,
             'text-before-edge': asc, 'text-top': asc, 'text-after-edge': -desc, 'text-bottom': -desc,
             'ideographic': -desc}.get(db)
        if k is None:
            self.approx['text: dominant-baseline %s ignored' % db] += 1
            return 0.0
        self.stats['texts placed by dominant-baseline'] += 1
        return k * size

    def text_outline(self, st, s):
        """The <a:ln> of the text's stroke (an outline drawn over the glyphs), or ''."""
        v = st.get('stroke', 'none')
        c = parse_color(v)
        sw = num(st.get('stroke-width'), 1.0)
        if url_id(v):
            self.approx['text: gradient stroke drawn in solid colour'] += 1
            c = self.grad_mid(url_id(v))
        if c is None or sw <= 0:
            return ''
        a = c[1] * st['_opacity'] * num(st.get('stroke-opacity'), 1.0)
        join = {'round': '<a:round/>', 'bevel': '<a:bevel/>'}.get(st.get('stroke-linejoin'), '<a:miter lim="400000"/>')
        return '<a:ln w="%d"><a:solidFill>%s</a:solidFill>%s</a:ln>' % (max(1, round(sw * s)), self.solid_xml(c[0], a),
                                                                           join)

    def grad_mid(self, gid):
        """The colour half way along a gradient, for paint that PowerPoint text cannot take as a gradient."""
        g = self.defs.get(gid)
        stops = self.stops_of(g) if g is not None else []
        return self.color_at(stops, 0.5) if stops else None

    def text_paras(self, lines, st, s, algn, marg, lsize, p, outline, with_fill):
        """The <a:p> elements of a text box."""
        paras = []
        for li, ln in enumerate(lines):
            runs = []
            for r in ln['runs']:
                if not r['text']:
                    continue
                shift = r['y'] - ln['base']
                size_r = r['size']
                if abs(shift) > 1e-6:
                    size_r = size_r / SCRIPT_AUTO    # PowerPoint shrinks a raised or lowered run by itself
                sz = max(100, round(size_r * s / EMU_PT * 100))
                attrs = ' lang="en-US" sz="%d"' % sz
                if r['bold']:
                    attrs += ' b="1"'
                if r['italic']:
                    attrs += ' i="1"'
                if r['underline']:
                    attrs += ' u="sng"'
                if r.get('strike'):
                    attrs += ' strike="sngStrike"'
                if r.get('caps'):
                    attrs += ' cap="small"'
                if abs(shift) > 1e-6:
                    attrs += ' baseline="%d"' % round(-shift / ln_size(ln, r) * 100000)
                    self.stats['sub/superscript runs'] += 1
                spc = r['spc'] + r.get('extra', 0.0)
                if spc:
                    attrs += ' spc="%d"' % round(spc * s / EMU_PT * 100)
                fv = r['fill']
                c = parse_color(fv)
                if url_id(fv):
                    self.approx['text: gradient fill drawn in its middle colour'] += 1
                    c = self.grad_mid(url_id(fv))
                if c is None or not with_fill:
                    fill = '<a:noFill/>'
                else:
                    fill = '<a:solidFill>%s</a:solidFill>' % self.solid_xml(
                        c[0], c[1] * st['_opacity'] * num(st.get('fill-opacity'), 1.0))
                tf = '<a:latin typeface=%s/><a:cs typeface=%s/>' % (quoteattr(r['family']), quoteattr(r['family']))
                runs.append('<a:r><a:rPr%s dirty="0">%s%s%s</a:rPr><a:t>%s</a:t></a:r>'
                            % (attrs, outline, fill, tf, escape(r['text'])))
            lnspc = '<a:lnSpc><a:spcPct val="%d"/></a:lnSpc><a:spcBef><a:spcPts val="0"/></a:spcBef>' % (round(p * 100000) if len(lines) > 1 else 100000)
            end_sz = max(100, round(lsize[li] * s / EMU_PT * 100))
            ml, mr = marg[li]
            mar = (' marL="%d"' % round(ml * s) if ml > 1e-6 else '') + (' marR="%d"' % round(mr * s) if mr > 1e-6 else '')
            paras.append('<a:p><a:pPr%s algn="%s">%s</a:pPr>%s<a:endParaRPr lang="en-US" sz="%d" dirty="0"/></a:p>'
                         % (mar, algn, lnspc, ''.join(runs), end_sz))
        return ''.join(paras)

    def text_box(self, name, paras, csx, csy, W, H, rot):
        """A text box centred at (csx, csy): no wrap, no autofit, no insets, so it never reflows or shrinks."""
        sid = self.new_id()
        rot_attr = ' rot="%d"' % round((math.degrees(rot) % 360) * 60000) if abs(rot) > 1e-9 else ''
        xml = ('<p:sp><p:nvSpPr><p:cNvPr id="%d" name=%s/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
               '<p:spPr><a:xfrm%s><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>'
               '<p:txBody><a:bodyPr wrap="none" lIns="0" tIns="0" rIns="0" bIns="0" rtlCol="0" anchor="t"><a:noAutofit/></a:bodyPr><a:lstStyle/>%s</p:txBody></p:sp>'
               % (sid, quoteattr(name), rot_attr, round(csx - W / 2), round(csy - H / 2), max(1, round(W)), max(1, round(H)), paras))
        return xml, rot_bbox(csx - W / 2, csy - H / 2, W, H, rot)

    def textpath_frame(self, el, tp, st, M):
        """Straight text along the chord of the path (PowerPoint has no text on a path)."""
        self.approx['textPath -> straight text along the chord'] += 1
        href = tp.get('{%s}href' % XLINK) or tp.get('href') or ''
        pth = self.defs.get(frag(href))
        st = dict(st)
        if tp.get('text-anchor'):
            st['text-anchor'] = tp.get('text-anchor')
        if pth is None:
            return M, st
        segs = parse_path(pth.get('d', ''))
        pts = [s[-1] for s in segs if s[0] in 'MLC']
        if len(pts) < 2:
            return M, st
        (ax_, ay_), (bx_, by_) = pts[0], pts[-1]
        off = tp.get('startOffset', '0')
        f = num(off, 0.0) if off.strip().endswith('%') else 0.0
        px, py = ax_ + (bx_ - ax_) * f, ay_ + (by_ - ay_) * f
        ang = math.atan2(by_ - ay_, bx_ - ax_)
        c, sn = math.cos(ang), math.sin(ang)
        # local frame: origin at (px, py), x axis along the chord
        M2 = mat_mul(M, (c, sn, -sn, c, px, py))
        return M2, st

    # -- tree walk
    def walk(self, el, M, parent_st, depth):
        """Return a list of (xml, bbox) for the children of a container."""
        out = []
        for ch in el:
            if not isinstance(ch.tag, str):
                continue
            tag = local(ch.tag)
            if tag in SKIP_TAGS:
                continue
            if ch.get('display') == 'none' or ch.get('visibility') == 'hidden':
                continue
            st = self.style_of(ch, parent_st)
            Mc = mat_mul(M, parse_transform(ch.get('transform')))
            mid = url_id(ch.get('mask'))
            if mid and st.get('_mask'):
                reg = self.mask_region(mid, Mc, ch, tag)
                if reg is not None:
                    st = dict(st, _clips=list(st.get('_clips', [])) + [reg])
                    st.pop('_mask')
                    self.stats['masks applied as clips'] += 1
            cpid = url_id(ch.get('clip-path'))
            if cpid:
                reg = self.clip_region(cpid, Mc, ch, tag)
                st = dict(st)
                if reg is not None:
                    st['_clips'] = list(st.get('_clips', [])) + [reg]
            try:
                if tag == 'g' or tag == 'a':
                    out.extend(self.emit_group(ch, st, Mc, depth))
                elif tag == 'use':
                    out.extend(self.emit_use(ch, st, Mc, depth))
                elif tag == 'svg':
                    out.extend(self.emit_viewport(ch, st, Mc, depth))
                elif tag == 'switch':
                    # the first child with no condition is drawn (draw.io puts a foreignObject with
                    # requiredFeatures first and the SVG text after it)
                    pick = next((k for k in ch if isinstance(k.tag, str) and not any(
                        k.get(a) for a in ('requiredFeatures', 'requiredExtensions', 'systemLanguage'))), None)
                    if pick is not None:
                        holder = etree.Element('{%s}g' % SVGNS)
                        holder.append(copy.deepcopy(pick))
                        holder[0].tail = None
                        out.extend(self.walk(holder, Mc, st, depth))
                else:
                    r = self.with_markers(ch, tag, st, Mc, self.emit_leaf(ch, tag, st, Mc))
                    if r:
                        out.append(r)
            except Exception as e:      # never fail on one bad element
                self.warn['element failed: %s (%s)' % (tag, type(e).__name__)] += 1
                if os.environ.get('SVG2PPTX_DEBUG'):
                    raise
        return out

    def shape_segs(self, el, tag):
        """User-space segments of a basic shape or path, with rounded corners kept."""
        if tag == 'rect':
            x, y, w, h = (num(el.get(a)) for a in ('x', 'y', 'width', 'height'))
            rx, ry = el.get('rx'), el.get('ry')
            rxv = num(rx if rx is not None else ry)
            ryv = num(ry if ry is not None else rx)
            rxv, ryv = min(rxv, w / 2), min(ryv, h / 2)
            return rrect_segs(x, y, w, h, rxv, ryv) if rxv > 0 and ryv > 0 else rect_segs(x, y, w, h)
        if tag == 'circle':
            r = num(el.get('r'))
            return ellipse_segs(num(el.get('cx')), num(el.get('cy')), r, r)
        if tag == 'ellipse':
            return ellipse_segs(num(el.get('cx')), num(el.get('cy')), num(el.get('rx')), num(el.get('ry')))
        if tag == 'line':
            return [('M', (num(el.get('x1')), num(el.get('y1')))), ('L', (num(el.get('x2')), num(el.get('y2'))))]
        if tag in ('polyline', 'polygon'):
            return points_to_segs(el.get('points'), tag == 'polygon')
        if tag == 'path':
            return parse_path(el.get('d', ''))
        return []

    def clip_region(self, cpid, M, el, tag, seen=()):
        """The clip path cpid as a region in slide EMU, for the element el drawn with the matrix M. None (and a
        warning) when it cannot be built: then the element is drawn whole."""
        cp = self.defs.get(cpid)
        if cp is None or local(cp.tag) != 'clipPath' or cpid in seen:
            self.warn['clip-path dropped (unknown id)'] += 1
            return None
        seen = tuple(seen) + (cpid,)
        if cp.get('clipPathUnits') == 'objectBoundingBox':
            bb = self.user_bbox(el, tag)
            if bb is None or bb[2] <= bb[0] or bb[3] <= bb[1]:
                self.warn['clip-path dropped (objectBoundingBox of an element with no area)'] += 1
                return None
            M = mat_mul(M, (bb[2] - bb[0], 0.0, 0.0, bb[3] - bb[1], bb[0], bb[1]))
        Mcp = mat_mul(M, parse_transform(cp.get('transform')))
        rule0 = cp.get('clip-rule') or style_prop(cp, 'clip-rule') or 'nonzero'
        parts = []
        for k in cp:
            if not isinstance(k.tag, str):
                continue
            kt = local(k.tag)
            if k.get('display') == 'none' or style_prop(k, 'display') == 'none':
                continue
            if self.style_of(k, self.style_of(cp, dict(self.base_style))).get('_visibility') in ('hidden',
                                                                                                'collapse'):
                continue                    # an invisible child adds nothing to the clip
            Mk = mat_mul(Mcp, parse_transform(k.get('transform')))
            src = k
            if kt == 'use':
                href = k.get('{%s}href' % XLINK) or k.get('href') or ''
                src = self.defs.get(frag(href))
                if src is None:
                    continue
                Mk = mat_mul(mat_mul(Mk, (1, 0, 0, 1, num(k.get('x')), num(k.get('y')))),
                             parse_transform(src.get('transform')))
                kt = local(src.tag)
            if kt == 'text':
                self.warn['clip-path dropped (text in a clip path)'] += 1
                return None
            if kt not in ('rect', 'circle', 'ellipse', 'path', 'polygon', 'polyline'):
                continue                # SVG ignores anything else inside a clipPath
            try:
                segs = self.shape_segs(src, kt)
            except ValueError:
                continue
            rings = [[mat_apply(Mk, x, y) for x, y in pts] for pts, _ in flatten(segs, FLAT_TOL / max(
                1e-9, math.sqrt(abs(Mk[0] * Mk[3] - Mk[1] * Mk[2]))))]
            rule = k.get('clip-rule') or style_prop(k, 'clip-rule') or rule0
            part = ring_region(rings, rule)
            kid = url_id(k.get('clip-path'))
            if kid:
                sub = self.clip_region(kid, Mcp, k, kt, seen)
                if sub is None:
                    return None
                part = ('and', [part, sub])
            parts.append(part)
        reg = ('or', parts)
        cid = url_id(cp.get('clip-path'))
        if cid:
            sub = self.clip_region(cid, M, el, tag, seen)
            if sub is None:
                return None
            reg = ('and', [reg, sub])
        return reg

    def mask_region(self, mid, M, el, tag):
        """The mask mid as a region in slide EMU, when it is a clip in disguise: its content is shapes painted with
        full coverage or none (luminance masks: opaque white or black; mask-type alpha: any opaque paint), so the
        mask is the area those shapes cover, white adding and black taking away in painting order, cut to the mask's
        own rectangle. None for anything else (grey, gradients that vary, opacity, strokes, images, text)."""
        mk = self.defs.get(mid)
        if mk is None or local(mk.tag) != 'mask':
            return None
        alpha = (mk.get('mask-type') or style_prop(mk, 'mask-type')) == 'alpha'
        bb = None
        if mk.get('maskUnits') != 'userSpaceOnUse' or mk.get('maskContentUnits') == 'objectBoundingBox':
            bb = self.user_bbox(el, tag)
            if bb is None or bb[2] <= bb[0] or bb[3] <= bb[1]:
                return None
        if mk.get('maskUnits') == 'userSpaceOnUse':
            vx, vy, vw, vh = self.vb

            def length(v, size, origin, default):
                if v is None:
                    return default
                return origin + num(v) * size if v.strip().endswith('%') else num(v)
            x, y = length(mk.get('x'), vw, vx, vx - 0.1 * vw), length(mk.get('y'), vh, vy, vy - 0.1 * vh)
            w, h = length(mk.get('width'), vw, 0.0, 1.2 * vw), length(mk.get('height'), vh, 0.0, 1.2 * vh)
        else:
            bw, bh = bb[2] - bb[0], bb[3] - bb[1]
            x, y = bb[0] + num(mk.get('x'), -0.1) * bw, bb[1] + num(mk.get('y'), -0.1) * bh
            w, h = num(mk.get('width'), 1.2) * bw, num(mk.get('height'), 1.2) * bh
        if w <= 0 or h <= 0:
            return None
        box = ring_region([[mat_apply(M, x, y), mat_apply(M, x + w, y), mat_apply(M, x + w, y + h),
                            mat_apply(M, x, y + h)]])
        Mc = M if mk.get('maskContentUnits') != 'objectBoundingBox' else mat_mul(
            M, (bb[2] - bb[0], 0.0, 0.0, bb[3] - bb[1], bb[0], bb[1]))
        sm = dict(self.base_style)
        for a in reversed(list(mk.iterancestors())):
            sm = self.style_of(a, sm)
        sm = self.style_of(mk, sm)
        sm['_opacity'] = 1.0
        reg = ('or', [])
        reg = self.mask_paint(mk, Mc, sm, alpha, reg, 0)
        if reg is None:
            return None
        return ('and', [box, reg])

    def mask_paint(self, node, M, st, alpha, reg, depth):
        """Paint the children of node into the region reg (see mask_region). None when one is not exact."""
        if depth > 8:
            return None
        for k in node:
            if not isinstance(k.tag, str):
                continue
            kt = local(k.tag)
            if kt in ('title', 'desc', 'metadata') or k.get('display') == 'none':
                continue
            hidden = self.style_of(k, st).get('_visibility') in ('hidden', 'collapse')
            if k.get('clip-path') or k.get('mask') or k.get('filter'):
                return None
            sk = self.style_of(k, st)
            Mk = mat_mul(M, parse_transform(k.get('transform')))
            if kt == 'use':
                tgt = self.defs.get(frag(k.get('{%s}href' % XLINK) or k.get('href')))
                if tgt is None:
                    continue
                holder = etree.Element('{%s}g' % SVGNS)
                cp = copy.deepcopy(tgt)
                cp.tail = None
                holder.append(cp)
                reg = self.mask_paint(holder, mat_mul(Mk, (1, 0, 0, 1, num(k.get('x')), num(k.get('y')))), sk,
                                      alpha, reg, depth + 1)
            elif kt == 'g':
                if sk['_opacity'] < 0.999:
                    return None
                reg = self.mask_paint(k, Mk, sk, alpha, reg, depth + 1)
            elif kt in ('rect', 'circle', 'ellipse', 'path', 'polygon'):
                if hidden:
                    continue                # an invisible shape paints nothing into the mask
                if sk['_opacity'] < 0.999:
                    return None
                if sk.get('stroke', 'none') != 'none' and num(sk.get('stroke-width'), 1.0) > 0:
                    return None
                cov = self.coverage(sk.get('fill', '#000000'), num(sk.get('fill-opacity'), 1.0), alpha)
                if cov is None:
                    return None
                if cov == 'none':
                    continue
                try:
                    segs = self.shape_segs(k, kt)
                except ValueError:
                    return None
                sc = math.sqrt(abs(Mk[0] * Mk[3] - Mk[1] * Mk[2])) or 1.0
                rings = [[mat_apply(Mk, px, py) for px, py in pts] for pts, _ in flatten(segs, FLAT_TOL / sc)]
                shape = ring_region(rings, sk.get('fill-rule', 'nonzero'))
                reg = ('or', [reg, shape]) if cov == 1 else ('and', [reg, ('not', shape)])
            else:
                return None
            if reg is None:
                return None
        return reg

    def coverage(self, paint, opacity, alpha):
        """How much a paint lets through in a mask: 1, 0, 'none' (paints nothing) or None (anything between)."""
        if opacity < 0.999:
            return 'none' if opacity <= 0 else None
        gid = url_id(paint)
        if gid:
            g = self.defs.get(gid)
            stops = self.stops_of(g) if g is not None and local(g.tag).endswith('Gradient') else []
            if not stops:
                return None
            vals = {self.coverage('#' + c, a, alpha) for _, c, a in stops}
            return vals.pop() if len(vals) == 1 else None
        c = parse_color(paint)
        if c is None:
            return 'none'
        if c[1] < 0.999:
            return 'none' if c[1] <= 0 else None
        if alpha:
            return 1
        return {'FFFFFF': 1, '000000': 0}.get(c[0].upper())

    def user_bbox(self, el, tag, M=(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)):
        """Bounding box (x0, y0, x1, y1) of the geometry of el in its own user space (after M), or None."""
        if tag in ('g', 'a', 'use', 'svg', 'symbol'):
            kids = list(el)
            if tag == 'use':
                href = el.get('{%s}href' % XLINK) or el.get('href') or ''
                tgt = self.defs.get(frag(href))
                kids = [tgt] if tgt is not None else []
                M = mat_mul(M, (1, 0, 0, 1, num(el.get('x')), num(el.get('y'))))
            boxes = []
            for k in kids:
                if isinstance(k.tag, str) and local(k.tag) not in SKIP_TAGS:
                    b = self.user_bbox(k, local(k.tag), mat_mul(M, parse_transform(k.get('transform'))))
                    if b:
                        boxes.append(b)
            if not boxes:
                return None
            return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes),
                    max(b[3] for b in boxes))
        try:
            segs = self.shape_segs(el, tag)
        except ValueError:
            return None
        if not segs:
            return None
        return segs_bbox([s if s[0] == 'Z' else (s[0],) + tuple(mat_apply(M, *p) for p in s[1:]) for s in segs])

    def inside_viewport(self, el, tag, st, M):
        """True when the object surely lies inside the root viewport (its control points, widened by its stroke),
        so the viewport needs no work. Text and pictures are tested on their boxes later."""
        if tag in ('text', 'image'):
            return False
        try:
            segs = self.shape_segs(el, tag)
        except ValueError:
            return True
        pts = [mat_apply(M, *q) for sg in segs if sg[0] != 'Z' for q in sg[1:]]
        if not pts:
            return True
        pad = 0.0
        if st.get('stroke', 'none') != 'none':
            pad = num(st.get('stroke-width'), 1.0) * math.sqrt(abs(M[0] * M[3] - M[1] * M[2])) * max(
                1.0, num(st.get('stroke-miterlimit'), 4.0) if st.get('stroke-linejoin', 'miter') == 'miter' else 1.0)
        x0, y0, x1, y1 = self.viewport
        return (min(p[0] for p in pts) - pad >= x0 and max(p[0] for p in pts) + pad <= x1
                and min(p[1] for p in pts) - pad >= y0 and max(p[1] for p in pts) + pad <= y1)

    def clip_count(self, st, kind):
        """Count what a clip did: 'none' (no effect), 'hidden' (all outside) or 'cut'. The root viewport alone has
        its own keys."""
        if st.get('_viewport'):
            key = {'hidden': 'objects outside the viewport', 'cut': 'objects cut by the viewport'}.get(kind)
        else:
            key = {'none': 'clips with no effect', 'hidden': 'objects hidden by their clip',
                   'cut': 'shapes cut by a clip path'}[kind]
        if key:
            self.stats[key] += 1

    def clip_of(self, st):
        """The region that clips an element: the intersection of its own clip and its ancestors' clips."""
        return st['_clips'][0] if len(st['_clips']) == 1 else ('and', list(st['_clips']))

    def afford(self, n, charge=True):
        """True when the boolean may take n more points; charge takes them from the figure's budget. The cheap test
        of whether an object lies inside its clip is not charged, only the boolean that cuts it."""
        if n > BOOL_OBJECT_POINTS or (charge and self.bool_points + n > BOOL_FIGURE_POINTS):
            return False
        if charge:
            self.bool_points += n
        return True

    def too_large(self, st):
        """Count an object left uncut because cutting it would cost too much: a visible loss."""
        if st.get('_viewport'):
            self.warn['object too large to cut at the viewport, drawn whole'] += 1
        else:
            self.warn['clip-path dropped (object too large to cut)'] += 1

    def box_clip(self, st, corners):
        """How the clip of st meets the box corners (slide EMU): 'inside', 'outside' or the rings of the overlap."""
        reg = self.clip_of(st)
        n = 4 + sum(len(r) for r in region_rings(reg))
        if not self.afford(n, charge=False):
            self.too_large(st)
            return 'inside'
        if region_covers(reg, [corners], 'nonzero', []):
            self.clip_count(st, 'none')
            return 'inside'
        if _extent([corners]) > 1e6 * _extent(region_rings(reg)):
            return None                 # the boolean's tolerance, relative to the extent, would swallow the clip
        if not self.afford(n):
            self.too_large(st)
            return 'inside'
        rings, ok = boolean_rings(('and', [ring_region([corners]), reg]))
        if not rings and ok:
            self.clip_count(st, 'hidden')
            return 'outside'
        return rings if ok else None

    def emit_clipped(self, el, tag, st, M):
        """Cut the geometry of a leaf with its clip region. Returns False when the clip changes nothing (or cannot be
        applied: then the leaf is drawn whole and the clip counted as dropped)."""
        inv = mat_inv(M)
        try:
            segs = self.shape_segs(el, tag)
        except ValueError:
            return False
        if not segs or inv is None:
            return False
        reg = self.clip_of(st)
        scale = math.sqrt(abs(M[0] * M[3] - M[1] * M[2]))
        tsegs = [s if s[0] == 'Z' else (s[0],) + tuple(mat_apply(M, *p) for p in s[1:]) for s in segs]
        subs = flatten(tsegs)
        has_fill = parse_color(st.get('fill', '#000000')) is not None or url_id(st.get('fill', ''))
        sw = num(st.get('stroke-width'), 1.0)
        has_stroke = (parse_color(st.get('stroke', 'none')) is not None or url_id(st.get('stroke', ''))) and sw > 0
        rule = st.get('fill-rule', 'nonzero')
        rings = [pts for pts, _ in subs if len(pts) >= 3] if has_fill and tag != 'line' else []
        lines = [pts + [pts[0]] if closed else pts for pts, closed in subs] if has_stroke else []
        # a stroke's outline has about four points per point of its line, but they lie along it and cut cheaply
        n = sum(len(p_) for p_, _ in subs) * (2 if has_stroke else 1) + sum(len(r) for r in region_rings(reg))
        if not self.afford(n, charge=False):
            self.too_large(st)
            return False
        hw = sw * (self.k if st.get('_nss') else scale) / 2.0
        covers = region_covers(reg, rings, rule, lines)
        near = bool(lines) and lines_near(lines, reg, hw)
        if covers and not near:
            self.clip_count(st, 'none')
            return False
        da = st.get('stroke-dasharray')
        dashed = bool(da) and da != 'none' and sum(float(v) for v in _NUM.findall(da)) > 0
        if covers and dashed:
            self.approx['clip: dashed stroke reaching past the clip edge kept'] += 1
            return False
        if not self.afford(n):
            self.too_large(st)
            return False
        # the fill: unchanged (curves kept) when it lies inside the clip, else cut
        if covers:
            fill_rings, ok = None, True
        else:
            fill_rings, ok = boolean_rings(('and', [ring_region(rings, rule), reg])) if rings else ([], True)
        # the stroke: a dashed one is cut along its centre line; a solid one is cut exactly, as the area it covers
        pieces, stroke_rings = [], []
        if lines and dashed:
            pieces = clip_lines(lines, reg)
            self.approx['clip: dashed stroke cut along its centre line'] += 1
        elif lines:
            self.stroke_scale(st, M)            # the band has one width, as PowerPoint's line had
            join = st.get('stroke-linejoin', 'miter')
            band = stroke_region([(pts, closed) for pts, closed in subs], hw,
                                 st.get('stroke-linecap', 'butt'), join, num(st.get('stroke-miterlimit'), 4.0))
            stroke_rings, ok2 = boolean_rings(('and', [band, reg]))
            ok = ok and ok2
        if not ok:
            self.warn['clip-path dropped (geometry could not be cut)'] += 1
            return False
        if not fill_rings and fill_rings is not None and not pieces and not stroke_rings:
            self.clip_count(st, 'hidden')
            return None
        ub = segs_bbox(segs)
        ubox = (ub[0], ub[1], ub[2] - ub[0], ub[3] - ub[1])
        items = []

        def rings_segs(rs):
            out = []
            for r in rs:
                r = [mat_apply(inv, x, y) for x, y in r]
                out += [('M', r[0])] + [('L', q) for q in r[1:]] + [('Z',)]
            return out
        if fill_rings is None and rings:
            r = self.emit_segments(el, dict(st, stroke='none'), M, segs)
            if r:
                items.append(r)
        elif fill_rings:
            s2 = dict(st)
            s2['stroke'] = 'none'
            r = self.emit_segments(el, s2, M, rings_segs(fill_rings), ubox_ref=ubox)
            if r:
                items.append(r)
        if stroke_rings:
            # the stroke's paint becomes the fill of the area it covers
            s3 = dict(st, fill=st.get('stroke'), stroke='none')
            s3['fill-opacity'] = st.get('stroke-opacity', '1')
            s3['fill-rule'] = 'nonzero'
            r = self.emit_segments(el, s3, M, rings_segs(stroke_rings), ubox_ref=ubox)
            if r:
                items.append(r)
                self.stats['strokes cut exactly (drawn as shapes)'] += 1
        if pieces:
            ssegs = []
            for pc in pieces:
                pc = [mat_apply(inv, x, y) for x, y in pc]
                ssegs += [('M', pc[0])] + [('L', q) for q in pc[1:]]
            s2 = dict(st)
            s2['fill'] = 'none'
            r = self.emit_segments(el, s2, M, ssegs, ubox_ref=ubox)
            if r:
                items.append(r)
        self.clip_count(st, 'cut')
        if not items:
            return None
        if len(items) == 1:
            return items[0]
        return self.wrap_group(items, self.name_of(el, tag) + ' (clipped)')

    def emit_filled(self, el, st, M, segs):
        """A path, polygon or polyline. PowerPoint fills a freeform with several subpaths by even-odd alternation,
        whatever their winding (PowerPoint for Mac 16.115, as LibreOffice), so an evenodd path is drawn exactly as
        it is. A nonzero path whose subpaths overlap or that crosses itself can fill more than that: then the fill
        is rebuilt as rings that bound the SVG area (a freeform with no stroke), and the stroke is drawn from the
        original path above."""
        has_fill = parse_color(st.get('fill', '#000000')) is not None or url_id(st.get('fill', ''))
        if not has_fill or st.get('fill-rule', 'nonzero') == 'evenodd':
            return self.emit_segments(el, st, M, segs)
        tsegs = [s if s[0] == 'Z' else (s[0],) + tuple(mat_apply(M, *p) for p in s[1:]) for s in segs]
        rings = [pts for pts, _ in flatten(tsegs) if len(pts) >= 3]
        may = rings_may_differ(rings, limit=BOOL_OBJECT_POINTS)
        if may is None or (may and not self.afford(sum(len(r) for r in rings))):
            self.approx['fill-rule nonzero: path too large to check, overlaps drawn even-odd'] += 1
            may = False
        if not may:
            return self.emit_segments(el, st, M, segs)
        rule = 'nonzero'
        res = {}
        for r in ('nonzero', 'evenodd'):
            res[r] = boolean_rings(ring_region(rings, r))
        if not (res['nonzero'][1] and res['evenodd'][1]):
            self.approx['fill-rule nonzero: overlaps could not be checked, drawn even-odd'] += 1
            return self.emit_segments(el, st, M, segs)
        a_nz, a_eo = (sum(abs(ring_area(q)) for q in res[r][0]) for r in ('nonzero', 'evenodd'))
        if abs(a_nz - a_eo) <= 1e-6 * max(a_nz, 1.0):
            return self.emit_segments(el, st, M, segs)
        inv = mat_inv(M)
        if inv is None:
            return self.emit_segments(el, st, M, segs)
        fsegs = []
        for q in res[rule][0]:
            q = [mat_apply(inv, x, y) for x, y in q]
            fsegs += [('M', q[0])] + [('L', p) for p in q[1:]] + [('Z',)]
        ub = segs_bbox(segs)
        ubox = (ub[0], ub[1], ub[2] - ub[0], ub[3] - ub[1])
        self.stats['fills rebuilt for their fill-rule'] += 1
        items = [self.emit_segments(el, dict(st, stroke='none'), M, fsegs, ubox_ref=ubox)] if fsegs else []
        sw = num(st.get('stroke-width'), 1.0)
        if (parse_color(st.get('stroke', 'none')) is not None or url_id(st.get('stroke', ''))) and sw > 0:
            items.append(self.emit_segments(el, dict(st, fill='none'), M, segs))
        items = [i for i in items if i]
        if len(items) <= 1:
            return items[0] if items else None
        return self.wrap_group(items, self.name_of(el, local(el.tag)))

    def wrap_group(self, kids, name):
        x0 = min(k[1][0] for k in kids)
        y0 = min(k[1][1] for k in kids)
        x1 = max(k[1][2] for k in kids)
        y1 = max(k[1][3] for k in kids)
        gid = self.new_id()
        xml = ('<p:grpSp><p:nvGrpSpPr><p:cNvPr id="%d" name=%s/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
               '<p:grpSpPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/><a:chOff x="%d" y="%d"/><a:chExt cx="%d" cy="%d"/></a:xfrm></p:grpSpPr>%s</p:grpSp>'
               % (gid, quoteattr(name), round(x0), round(y0), max(1, round(x1 - x0)), max(1, round(y1 - y0)),
                  round(x0), round(y0), max(1, round(x1 - x0)), max(1, round(y1 - y0)), ''.join(k[0] for k in kids)))
        self.stats['groups'] += 1
        return (xml, (x0, y0, x1, y1))

    def emit_use(self, el, st, M, depth):
        href = el.get('{%s}href' % XLINK) or el.get('href') or ''
        tgt = self.defs.get(frag(href))
        if tgt is None:
            self.warn['use: unknown target'] += 1
            return []
        M = mat_mul(M, (1, 0, 0, 1, num(el.get('x')), num(el.get('y'))))
        if local(tgt.tag) in ('symbol', 'svg'):
            # a symbol (or svg) is a new viewport: the use's width and height (else the target's own, else 100 %)
            # with the target's viewBox and preserveAspectRatio
            return self.emit_viewport(tgt, st, M, depth, el.get('width'), el.get('height'), self.name_of(el, None))
        holder = etree.Element('{%s}g' % SVGNS)
        # deepcopy, not tostring + fromstring: tostring of an inner element can also write the elements after it
        copy_of_target = copy.deepcopy(tgt)
        copy_of_target.tail = None
        holder.append(copy_of_target)
        return self.walk(holder, M, st, depth)

    def emit_viewport(self, el, st, M, depth, width=None, height=None, name=None):
        """The children of a symbol or a nested svg, drawn in its viewport (x, y, width, height, viewBox)."""
        vb = [float(v) for v in _NUM.findall(el.get('viewBox') or '')]
        w = width if width is not None else el.get('width')
        h = height if height is not None else el.get('height')
        vw = num(w, 1.0) * (self.vb[2] if str(w).strip().endswith('%') else 1.0) if w is not None else (
            vb[2] if len(vb) == 4 else self.vb[2])
        vh = num(h, 1.0) * (self.vb[3] if str(h).strip().endswith('%') else 1.0) if h is not None else (
            vb[3] if len(vb) == 4 else self.vb[3])
        if vw <= 0 or vh <= 0:
            return []
        vbm = viewbox_matrix(el.get('viewBox'), vw, vh, el.get('preserveAspectRatio'))
        if vbm is None:
            return []
        if local(el.tag) == 'svg':
            M = mat_mul(M, (1, 0, 0, 1, num(el.get('x')), num(el.get('y'))))
        holder = etree.Element('{%s}g' % SVGNS)
        g = copy.deepcopy(el)
        g.tail = None
        g.tag = '{%s}g' % SVGNS
        for a in ('viewBox', 'preserveAspectRatio', 'x', 'y', 'width', 'height', 'transform'):
            g.attrib.pop(a, None)
        if name and not self.name_of(g, None):
            g.set('data-name', name)
        holder.append(g)
        self.stats['symbols and nested svg drawn'] += 1
        if (el.get('overflow') or style_prop(el, 'overflow') or 'hidden') not in ('visible', 'auto') and len(
                [k for k in el.iter() if isinstance(k.tag, str)]) > 1:
            box = [mat_apply(M, x, y) for x, y in ((0, 0), (vw, 0), (vw, vh), (0, vh))]
            st = dict(st, _clips=list(st.get('_clips', [])) + [ring_region([box])])
        return self.walk(holder, mat_mul(M, vbm), st, depth)

    def emit_group(self, el, st, M, depth):
        if el.get('clip-path') and url_id(el.get('clip-path')):
            self.stats['clip paths applied by cutting the geometry'] += 1
        if el.get('mask') and st.get('_mask'):
            self.warn['mask dropped'] += 1
        if el.get('opacity') and num(el.get('opacity'), 1.0) < 0.999:
            self.approx['group opacity pushed down to children'] += 1
        if el.get('filter') and el.get('filter') != 'none':
            self.approx['group filter applied to each child'] += 1
        kids = self.walk(el, M, st, depth + 1)
        if not kids:
            return []
        if len(kids) == 1 or depth >= MAX_GROUP_DEPTH:
            if depth >= MAX_GROUP_DEPTH:
                self.stats['groups flattened (deeper than %d)' % MAX_GROUP_DEPTH] += 1
            return kids
        x0 = min(k[1][0] for k in kids)
        y0 = min(k[1][1] for k in kids)
        x1 = max(k[1][2] for k in kids)
        y1 = max(k[1][3] for k in kids)
        gid = self.new_id()
        name = self.name_of(el, 'Group')
        xml = ('<p:grpSp><p:nvGrpSpPr><p:cNvPr id="%d" name=%s/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
               '<p:grpSpPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/><a:chOff x="%d" y="%d"/><a:chExt cx="%d" cy="%d"/></a:xfrm></p:grpSpPr>%s</p:grpSp>'
               % (gid, quoteattr(name), round(x0), round(y0), max(1, round(x1 - x0)), max(1, round(y1 - y0)),
                  round(x0), round(y0), max(1, round(x1 - x0)), max(1, round(y1 - y0)), ''.join(k[0] for k in kids)))
        self.stats['groups'] += 1
        return [(xml, (x0, y0, x1, y1))]

    def emit_leaf(self, el, tag, st, M):
        if st.get('_mask'):
            self.warn['mask dropped'] += 1
        if tag != 'text' and st.get('paint-order', '').startswith('stroke') and st.get('stroke', 'none') != 'none' \
                and st.get('fill', '#000000') != 'none':
            self.approx['paint-order stroke on a shape: stroke drawn over the fill'] += 1
        if tag == 'text' and st.get('writing-mode', 'horizontal-tb') not in ('horizontal-tb', 'lr', 'lr-tb', 'rl',
                                                                              'rl-tb'):
            self.warn['vertical writing-mode drawn horizontally'] += 1
        if el.get('clip-path') and url_id(el.get('clip-path')):
            self.stats['clip paths applied by cutting the geometry'] += 1
        if self.viewport and not self.inside_viewport(el, tag, st, M):
            x0, y0, x1, y1 = self.viewport
            st = dict(st, _clips=list(st.get('_clips', [])) + [ring_region([[(x0, y0), (x1, y0), (x1, y1),
                                                                               (x0, y1)]])],
                      _viewport=not st.get('_clips'))
        if st.get('_clips') and tag in ('rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon', 'path'):
            r = self.emit_clipped(el, tag, st, M)
            if r is not False:
                return r
        if tag == 'rect':
            x, y, w, h = (num(el.get(a)) for a in ('x', 'y', 'width', 'height'))
            if w <= 0 or h <= 0:
                return None
            rx, ry = el.get('rx'), el.get('ry')
            if rx is None and ry is None:
                return self.emit_box_shape(el, st, M, (x, y, w, h), 'rect') or self.emit_segments(el, st, M, rect_segs(x, y, w, h))
            rxv = num(rx if rx is not None else ry)
            ryv = num(ry if ry is not None else rx)
            rxv, ryv = min(rxv, w / 2), min(ryv, h / 2)
            if rxv <= 0 or ryv <= 0:
                return self.emit_box_shape(el, st, M, (x, y, w, h), 'rect') or self.emit_segments(el, st, M, rect_segs(x, y, w, h))
            if abs(rxv - ryv) > 0.02 * max(rxv, ryv):
                self.approx['rounded rect with elliptic corners: circular corners used'] += 1
            adj = round(min(50000, min(rxv, ryv) / min(w, h) * 100000))
            return self.emit_box_shape(el, st, M, (x, y, w, h), 'roundRect', adj) or self.emit_segments(el, st, M, rect_segs(x, y, w, h))
        if tag == 'circle':
            cx_, cy_, r = num(el.get('cx')), num(el.get('cy')), num(el.get('r'))
            if r <= 0:
                return None
            return (self.emit_box_shape(el, st, M, (cx_ - r, cy_ - r, 2 * r, 2 * r), 'ellipse')
                    or self.emit_segments(el, st, M, ellipse_segs(cx_, cy_, r, r)))
        if tag == 'ellipse':
            cx_, cy_, rx, ry = (num(el.get(a)) for a in ('cx', 'cy', 'rx', 'ry'))
            if rx <= 0 or ry <= 0:
                return None
            return (self.emit_box_shape(el, st, M, (cx_ - rx, cy_ - ry, 2 * rx, 2 * ry), 'ellipse')
                    or self.emit_segments(el, st, M, ellipse_segs(cx_, cy_, rx, ry)))
        if tag == 'line':
            return self.emit_line(el, st, M)
        if tag in ('polyline', 'polygon'):
            segs = points_to_segs(el.get('points'), tag == 'polygon')
            if len(segs) < 2:
                return None
            return self.emit_filled(el, st, M, segs)
        if tag == 'path':
            try:
                segs = parse_path(el.get('d', ''))
            except ValueError:
                self.warn['path: bad data dropped'] += 1
                return None
            if not segs:
                return None
            return self.emit_filled(el, st, M, segs)
        if tag == 'text':
            return self.emit_text(el, st, M)
        if tag == 'image':
            return self.emit_image(el, st, M)
        self.warn['unknown element <%s> skipped' % tag] += 1
        return None

    def convert(self):
        if self.empty:
            return []
        # The root <svg> carries presentation attributes too (icon sets put fill, stroke and their widths there)
        st = self.style_of(self.root, dict(self.base_style))
        st['_opacity'] = self.base_style['_opacity'] * num(self.root.get('opacity'), 1.0)
        return self.walk(self.root, self.m0, st, 0)


def ln_size(ln, run):
    """Font size that a PowerPoint baseline offset is a percentage of. Test: the size of the line's base text."""
    return max(r['size'] for r in ln['runs'] if r['text'])


def rect_segs(x, y, w, h):
    return [('M', (x, y)), ('L', (x + w, y)), ('L', (x + w, y + h)), ('L', (x, y + h)), ('Z',)]


def ellipse_segs(cx, cy, rx, ry):
    k = 0.5522847498
    return [('M', (cx + rx, cy)),
            ('C', (cx + rx, cy + k * ry), (cx + k * rx, cy + ry), (cx, cy + ry)),
            ('C', (cx - k * rx, cy + ry), (cx - rx, cy + k * ry), (cx - rx, cy)),
            ('C', (cx - rx, cy - k * ry), (cx - k * rx, cy - ry), (cx, cy - ry)),
            ('C', (cx + k * rx, cy - ry), (cx + rx, cy - k * ry), (cx + rx, cy)), ('Z',)]


def rot_corners(x, y, w, h, rot):
    """The corners of the box (x, y, w, h) turned by rot about its centre."""
    cx, cy = x + w / 2.0, y + h / 2.0
    c, s = math.cos(rot), math.sin(rot)
    return [(cx + c * px - s * py, cy + s * px + c * py) for px, py in ((-w / 2, -h / 2), (w / 2, -h / 2),
                                                                        (w / 2, h / 2), (-w / 2, h / 2))]


def rot_bbox(x, y, w, h, rot):
    if abs(rot) < 1e-9:
        return (x, y, x + w, y + h)
    cx, cy = x + w / 2.0, y + h / 2.0
    c, s = math.cos(rot), math.sin(rot)
    xs, ys = [], []
    for px, py in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)):
        xs.append(cx + c * px - s * py)
        ys.append(cy + s * px + c * py)
    return (min(xs), min(ys), max(xs), max(ys))


def fit_box(fig_w, fig_h, slide_w, slide_h):
    """Position (x, y, w, h in EMU) of a figure of shape fig_w : fig_h on the slide. The same rule as svg2pptx.py:
    a 16:9 figure fills the slide, any other figure is fitted inside it and centred, never stretched."""
    k = min(slide_w / fig_w, slide_h / fig_h)
    if abs(fig_w / fig_h - 16 / 9) < 0.01:
        w, h = slide_w, slide_h
    else:
        w, h = round(fig_w * k), round(fig_h * k)
    return ((slide_w - w) // 2, (slide_h - h) // 2, w, h)


def theme_map(theme_colors):
    """{RRGGBB or 'currentcolor': theme colour name} from the caller's {colour: name}. Raises ValueError."""
    out = {}
    for k, v in (theme_colors or {}).items():
        if v not in SCHEMES:
            raise ValueError('unknown theme colour %r (one of %s)' % (v, ', '.join(SCHEMES)))
        if k.strip().lower() == 'currentcolor':
            out['currentcolor'] = v
        else:
            c = parse_color(k)
            if c is None:
                raise ValueError('not a colour: %r' % k)
            out[c[0]] = v
    UNKNOWN_PAINT.clear()
    return out


# The ranges DrawingML allows (ECMA-376 simple types), kept within 32-bit integers, which is what PowerPoint reads.
# (element, attribute): (lowest, highest). A value outside its range, or not an integer, makes PowerPoint refuse
# or repair the file.
I32 = 2147483647
RANGES = {('off', 'x'): (-I32, I32), ('off', 'y'): (-I32, I32), ('chOff', 'x'): (-I32, I32),
          ('chOff', 'y'): (-I32, I32), ('pt', 'x'): (-I32, I32), ('pt', 'y'): (-I32, I32),
          ('ext', 'cx'): (0, I32), ('ext', 'cy'): (0, I32), ('chExt', 'cx'): (0, I32), ('chExt', 'cy'): (0, I32),
          ('path', 'w'): (0, I32), ('path', 'h'): (0, I32), ('ln', 'w'): (0, 20116800), ('xfrm', 'rot'): (-I32, I32),
          ('lin', 'ang'): (0, 21599999), ('outerShdw', 'dir'): (0, 21599999), ('outerShdw', 'blurRad'): (0, I32),
          ('outerShdw', 'dist'): (0, I32), ('softEdge', 'rad'): (0, I32), ('gs', 'pos'): (0, 100000),
          ('alpha', 'val'): (0, 100000), ('rPr', 'sz'): (100, 400000), ('endParaRPr', 'sz'): (100, 400000),
          ('rPr', 'spc'): (-400000, 400000), ('rPr', 'baseline'): (-I32, I32), ('pPr', 'marL'): (0, 51206400),
          ('pPr', 'marR'): (0, 51206400), ('spcPct', 'val'): (0, 13200000), ('miter', 'lim'): (0, I32),
          ('ds', 'd'): (0, I32), ('ds', 'sp'): (0, I32),
          ('fillToRect', 'l'): (-I32, I32), ('fillToRect', 't'): (-I32, I32), ('fillToRect', 'r'): (-I32, I32),
          ('fillToRect', 'b'): (-I32, I32), ('srcRect', 'l'): (-I32, I32), ('srcRect', 't'): (-I32, I32),
          ('srcRect', 'r'): (-I32, I32), ('srcRect', 'b'): (-I32, I32)}
OBJECTS = ('sp', 'cxnSp', 'pic', 'grpSp')


def drop_out_of_range(el):
    """Remove from el every object (shape, connector, picture, group) that holds a number outside its DrawingML
    range. Returns (el or None when el itself goes, how many objects went)."""
    bad = []
    for e in el.iter():
        if not isinstance(e.tag, str):
            continue
        name = etree.QName(e).localname
        for att, v in e.attrib.items():
            lim = RANGES.get((name, att))
            if lim is None:
                continue
            try:
                n = int(v)
            except ValueError:
                n = None
            if n is None or not lim[0] <= n <= lim[1]:
                o = e
                while o is not None and etree.QName(o).localname not in OBJECTS:
                    o = o.getparent()
                if o is not None and o not in bad:
                    bad.append(o)
                break
    gone = 0
    for o in bad:
        if o is el:
            return None, gone + 1
        if any(a in bad for a in o.iterancestors()) or o.getparent() is None:
            continue
        o.getparent().remove(o)
        gone += 1
    return el, gone


def build_slide(prs, svg_path, report=True, theme_colors=None):
    """Add one slide with the native objects of svg_path. Returns (stats, warnings, approximations).
    theme_colors: optional {colour or 'currentColor': theme colour name}, see Converter."""
    from pptx.oxml import parse_xml
    theme_map(theme_colors)             # a wrong theme name is the caller's error: raise it here, not below
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    stats, warn, approx = Counter(), Counter(), Counter()
    items = []
    # The conversion never fails: whatever goes wrong in one figure is counted and the slide keeps what was made.
    # SVG2PPTX_DEBUG=1 raises instead, so tests see the error.
    try:
        root = etree.parse(str(svg_path)).getroot()
        conv = Converter(root, slide.part, prs.slide_width, prs.slide_height, theme_colors)
        stats, warn, approx = conv.stats, conv.warn, conv.approx
        items = conv.convert()
    except Exception as e:
        if os.environ.get('SVG2PPTX_DEBUG'):
            raise
        warn['conversion failed (%s): figure not drawn' % type(e).__name__] += 1
    for v, n in UNKNOWN_PAINT.items():
        warn['paint: unknown colour %s' % v] += n
    tree = slide.shapes._spTree
    for xml, _ in items:
        try:
            el = parse_xml('<p:wrap %s>%s</p:wrap>' % (NS_DECL, xml))[0]
        except Exception:
            if os.environ.get('SVG2PPTX_DEBUG'):
                raise
            warn['object with unreadable XML dropped'] += 1
            continue
        el, gone = drop_out_of_range(el)
        if gone:
            warn['shape outside the drawable range dropped'] += gone
        if el is not None:
            tree.append(el)
    # white page background
    cSld = slide._element.find('{http://schemas.openxmlformats.org/presentationml/2006/main}cSld')
    bg = parse_xml('<p:bg %s><p:bgPr><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>' % NS_DECL)
    cSld.insert(0, bg)
    return stats, warn, approx


def convert(out, svgs, quiet=False, theme_colors=None):
    from pptx import Presentation
    from pptx.util import Mm
    prs = Presentation()
    prs.slide_width, prs.slide_height = Mm(SLIDE_W_MM), Mm(SLIDE_H_MM)
    allres = []
    for i, svg in enumerate(svgs, 1):
        stats, warn, approx = build_slide(prs, svg, theme_colors=theme_colors)
        allres.append((stats, warn, approx))
        if not quiet:
            print('slide %d (%s): %s' % (i, Path(svg).name, ', '.join('%d %s' % (v, k) for k, v in stats.items())))
            for k, v in warn.items():
                print('  WARNING dropped: %s x%d' % (k, v))
            for k, v in approx.items():
                print('  note approximated: %s x%d' % (k, v))
    prs.save(out)
    if not quiet:
        print('wrote', out, len(svgs), 'slides (native objects)')
    return allres


def main(out, svgs, theme_colors=None):
    return convert(out, svgs, theme_colors=theme_colors)


if __name__ == '__main__':
    args = sys.argv[1:]
    theme = {}
    while '--theme-color' in args:
        i = args.index('--theme-color')
        if i + 1 >= len(args) or '=' not in args[i + 1]:
            sys.exit('--theme-color takes COLOUR=THEME, e.g. currentColor=tx1 or #1f77b4=accent1')
        k, v = args[i + 1].rsplit('=', 1)
        theme[k] = v
        del args[i:i + 2]
    if len(args) < 2:
        sys.exit(__doc__)
    main(args[0], args[1:], theme)
