"""Logo v6 (the owner's new logo, Dec 27, 2026): every size is made from the owner's own picture, ops/logo/owner-dec27.png (500 px).
The robots and the arrow are the picture's own pixels, cut out and never redrawn. The name is the same Poppins Bold lettering as vectors
(from ops/logo/v5-stacked.svg), placed exactly where the picture has it, so it stays sharp at any size.

  python3 ops/logo_v6.py     (from the repo root; needs Pillow and ops/logo_render.js) writes brand/, the app icons, favicon.ico,
                             social/brand/ and ops/src/splash-logo.html (the opening animation's artwork)
"""
import base64, io, os, re, subprocess, tempfile
from PIL import Image, ImageChops, ImageDraw, ImageFilter

SRC = 'ops/logo/owner-dec27.png'
GREEN, INK = '#42e91b', '#111111'
BOX = (105, 82, 395, 306)                       # the emblem in the picture, with 2 px of air
EW, EH = BOX[2] - BOX[0], BOX[3] - BOX[1]
WORD = (85, 340, 329, 29)                       # the name's ink in the picture: x, y, width, height
pic = Image.open(SRC).convert('RGB')


def cut_out():
    """The emblem with the black around it made transparent. Only black joined to the outside goes: the eyes and smiles stay."""
    im = pic.crop(BOX); r, g, b = im.split(); lum = ImageChops.lighter(ImageChops.lighter(r, g), b)
    solid = lum.point(lambda v: 255 if v > 70 else 0)
    ImageDraw.floodfill(solid, (0, 0), 128)
    outside = solid.point(lambda v: 255 if v == 128 else 0)
    near = outside.filter(ImageFilter.MaxFilter(3)); full = lum.filter(ImageFilter.MaxFilter(5))
    out = Image.new('RGBA', im.size)
    for y in range(EH):
        for x in range(EW):
            c = im.getpixel((x, y))
            if not near.getpixel((x, y)): out.putpixel((x, y), c + (255,)); continue
            m = lum.getpixel((x, y)); a = min(1, m / max(full.getpixel((x, y)), 1)) if m > 12 and full.getpixel((x, y)) > 70 else 0
            if a: out.putpixel((x, y), tuple(min(255, round(v / a)) for v in c) + (round(a * 255),))   # the edge was blended with black
    return out


def split(em):
    """The arrow and the robots as two layers (they never touch in the picture)."""
    solid = em.getchannel('A').point(lambda v: 255 if v > 0 else 0)
    ImageDraw.floodfill(solid, (221 - BOX[0], 130 - BOX[1]), 128)
    is_arrow = solid.point(lambda v: 255 if v == 128 else 0)
    none = Image.new('RGBA', em.size)
    return Image.composite(em, none, is_arrow), Image.composite(none, em, is_arrow)


def uri(im):
    b = io.BytesIO(); im.save(b, 'WEBP', lossless=True, quality=100, method=6)
    return 'data:image/webp;base64,' + base64.b64encode(b.getvalue()).decode()


def letters(x, y, w):
    """PAPERTRADES.AI with its ink starting at x, y (top of the capitals) and w wide."""
    s = open('ops/logo/v5-stacked.svg').read()
    paths = re.findall(r'<path d="[^"]*" fill="[^"]*" transform="[^"]*"/>', s)
    assert len(paths) == 14
    x0, y0, x1 = INK_BOX
    k = w / (x1 - x0)
    return f'<g transform="translate({x:.3f},{y:.3f}) scale({k:.5f}) translate({-x0},{-y0})">' + ''.join(paths).replace('#32d04c', GREEN) + '</g>'


def ink_box():
    im = Image.open('ops/logo/v5-stacked.png').convert('L').crop((0, 700, 1024, 900)).point(lambda v: 255 if v > 100 else 0)
    k = im.getbbox(); e = im.crop((k[0], 0, k[0] + 40, 200)).getbbox()      # the P gives the capitals' top
    return k[0], e[1] + 700, k[2]


INK_BOX = ink_box()


def wide(em, light=False):
    """Emblem left, name right, on nothing: the site's header. Light themes: dark letters and a thin dark edge (owner, Dec 16)."""
    cap = .55 * 220; w = cap * WORD[2] / WORD[3]; W = round(EW + 22 + w + 4)
    under, name = '', letters(EW + 22, (EH - cap) / 2, w)
    if light:
        pad = Image.new('L', em.size); pad.paste(em.getchannel('A'))
        edge = pad.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(.6))
        ink = Image.new('RGBA', em.size, INK); ink.putalpha(edge); ink.alpha_composite(em); em = ink
        name = name.replace('fill="#FFFFFF"', f'fill="{INK}"').replace('fill="#ffffff"', f'fill="{INK}"')
        name = name.replace(f'fill="{GREEN}"', f'fill="{GREEN}" stroke="{INK}" stroke-width="44" stroke-linejoin="round" paint-order="stroke"')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {EH}" width="{W}" height="{EH}" role="img" aria-label="PaperTrades.AI">'
            f'<image href="{uri(em)}" width="{EW}" height="{EH}"/>{name}</svg>')


def splash(em):
    """The opening animation's artwork (styled in build_site.SPLASH): the arrow and the robots as layers over the picture's own layout."""
    arrow, robots = split(em); x, y, w, h = WORD
    return (f'<div class="sp-art"><img class="sp-bots" src="{uri(robots)}" width="{EW}" height="{EH}" alt="">'
            f'<div class="sp-win"><img class="sp-arrow" src="{uri(arrow)}" width="{EW}" height="{EH}" alt=""></div></div>'
            f'<svg class="sp-name" viewBox="{x - 1} {y - 1} {w + 2} {h + 2}" width="{w + 2}" height="{h + 2}">{letters(x, y + .6, w)}</svg>\n')


def fit(im, n): return im.resize((n, n), Image.LANCZOS)


def circle(im, n):
    m = Image.new('L', (n * 4, n * 4), 0); ImageDraw.Draw(m).ellipse((0, 0, n * 4 - 1, n * 4 - 1), fill=255)
    out = fit(im, n).convert('RGBA'); out.putalpha(m.resize((n, n), Image.LANCZOS)); return out


def on_black(im, size, scale):
    out = Image.new('RGB', (size, size)); r = im.resize((round(im.width * scale), round(im.height * scale)), Image.LANCZOS)
    out.paste(r, ((size - r.width) // 2, (size - r.height) // 2), r if r.mode == 'RGBA' else None); return out


def main():
    em = cut_out()
    for f, s in (('brand/logo-wide.svg', wide(em)), ('brand/logo-wide-light.svg', wide(em, True)), ('ops/src/splash-logo.html', splash(em))):
        open(f, 'w').write(s)
    # the picture itself, only resized (it already fits the circle the social sites cut out)
    for n, f in ((1024, 'brand/logo.png'), (512, 'brand/logo-512.png'), (256, 'brand/logo-256.png'), (512, 'icon-512.png'), (192, 'icon-192.png'),
                 (180, 'apple-touch-icon.png'), (1024, 'social/brand/papertrades-logo-stacked.png'), (1024, 'social/brand/papertrades-logo-mark.png')):
        fit(pic, n).save(f, optimize=True)
    for n in (512, 256): circle(pic, n).save(f'brand/logo-circle-{n}.png', optimize=True)
    on_black(pic, 512, .95).save('icon-maskable-512.png', optimize=True)          # Android's safe zone
    small, rnd = on_black(em, 500, 1.68), on_black(em, 500, 1.3)                  # emblem alone: tiny sizes; round 40 px marks
    for n in (48, 32, 16): fit(small, n).save(f'brand/favicon-{n}.png', optimize=True)
    fit(small, 64).save('favicon.ico', sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    for n in (192, 96): fit(rnd, n).save(f'brand/mark-{n}.png', optimize=True)
    b = io.BytesIO(); pic.save(b, 'PNG', optimize=True)
    sq = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 500 500" width="1024" height="1024"><image width="500" height="500" href="data:image/png;base64,'
          + base64.b64encode(b.getvalue()).decode() + '"/></svg>')
    for n in ('stacked', 'mark'): open(f'social/brand/papertrades-logo-{n}.svg', 'w').write(sq)
    s = wide(em); W = int(re.search(r'width="(\d+)"', s).group(1)); inner = s[s.index('>') + 1:-6]
    H = round((W + 120) * 1000 / 2294)
    banner = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W + 120} {H}" width="2294" height="1000"><rect width="100%" height="100%"/>'
              f'<g transform="translate(60,{(H - EH) / 2:.1f})">{inner}</g></svg>')
    open('social/brand/papertrades-logo-wide.svg', 'w').write(banner)
    subprocess.run(['node', 'ops/logo_render.js', 'social/brand/papertrades-logo-wide.svg', 'social/brand/papertrades-logo-wide.png', '2294x1000'], check=True)
    print('header logo', W, 'x', EH)


if __name__ == '__main__':
    main()
