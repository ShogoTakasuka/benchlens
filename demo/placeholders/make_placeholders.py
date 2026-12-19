"""Deterministic SVG illustrations, rendered only in the Linux capture image.

Bench, watch glass, powder, fibers and lumps follow the supplied make_guide.py.
No HTML guide/card layout or non-Noto font stack is retained.
"""
import argparse
from html import escape
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unicodedata

sys.path.insert(0, "/capture")
from fonts_check import verify_noto_fonts
from photo_import import NAMES, verify_jpeg
from strings import NOTE_P1, NOTE_P1J
from playwright.sync_api import sync_playwright

W, H = 240, 320
BENCH = '#2a2a2c'
rng = random.Random(7)

def bench(extra=''):
    s = f'<rect width="{W}" height="{H}" rx="10" fill="{BENCH}"/>'
    # faint scratches for texture
    for _ in range(14):
        x = rng.uniform(0, W); y = rng.uniform(0, H); l = rng.uniform(10, 40); a = rng.uniform(-0.4, 0.4)
        s += f'<line x1="{x:.1f}" y1="{y:.1f}" x2="{x+l*math.cos(a):.1f}" y2="{y+l*math.sin(a):.1f}" stroke="#3a3a3d" stroke-width="1"/>'
    return s

def watch_glass(cx=120, cy=165, r=88):
    return (f'<ellipse cx="{cx}" cy="{cy+4}" rx="{r}" ry="{r}" fill="#1c1c1e" opacity="0.6"/>'
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="#3b3f44" stroke="#9aa3ad" stroke-width="2.5"/>'
            f'<circle cx="{cx}" cy="{cy}" r="{r-10}" fill="#353a3f"/>'
            f'<path d="M {cx-r+16} {cy-30} A {r-14} {r-14} 0 0 1 {cx-20} {cy-r+16}" stroke="#ffffff" stroke-opacity="0.35" stroke-width="3" fill="none"/>')

def powder(cx=120, cy=165, rad=52, n=520, size=(0.8, 1.8)):
    s = ''
    for _ in range(n):
        a = rng.uniform(0, 2*math.pi); d = rad*math.sqrt(rng.random())
        x = cx + d*math.cos(a); y = cy + d*math.sin(a)*0.9
        r = rng.uniform(*size); g = rng.randint(225, 255)
        s += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.2f}" fill="rgb({g},{g},{g})"/>'
    return s

def fibers(cx=120, cy=165, rad=55, n=70):
    s = ''
    for _ in range(n):
        a = rng.uniform(0, 2*math.pi); d = rad*math.sqrt(rng.random())
        x = cx + d*math.cos(a); y = cy + d*math.sin(a)*0.9
        pts = [(x, y)]
        ang = rng.uniform(0, 2*math.pi)
        for _ in range(4):
            ang += rng.uniform(-0.6, 0.6); L = rng.uniform(5, 10)
            x += L*math.cos(ang); y += L*math.sin(ang); pts.append((x, y))
        d_ = 'M ' + ' L '.join(f'{px:.1f} {py:.1f}' for px, py in pts)
        g = rng.randint(220, 250)
        s += f'<path d="{d_}" stroke="rgb({g},{g},{g})" stroke-width="{rng.uniform(1.2,2.4):.1f}" fill="none" stroke-linecap="round"/>'
    return s

def lumps(cx=120, cy=165, n=9):
    s = ''
    for _ in range(n):
        a = rng.uniform(0, 2*math.pi); d = 45*math.sqrt(rng.random())
        x = cx + d*math.cos(a); y = cy + d*math.sin(a)*0.9
        r = rng.uniform(9, 17)
        pts = []
        for k in range(9):
            t = 2*math.pi*k/9; rr = r*rng.uniform(0.75, 1.15)
            pts.append((x+rr*math.cos(t), y+rr*math.sin(t)*0.85))
        d_ = 'M ' + ' L '.join(f'{px:.1f} {py:.1f}' for px, py in pts) + ' Z'
        s += f'<path d="{d_}" fill="#e9e4d6" stroke="#cfc8b4" stroke-width="1" stroke-linejoin="round"/>'
        s += f'<ellipse cx="{x-r*0.3:.1f}" cy="{y-r*0.3:.1f}" rx="{r*0.28:.1f}" ry="{r*0.16:.1f}" fill="#ffffff" opacity="0.7"/>'
    s += powder(cx, cy, 50, 90, (0.6, 1.2))
    return s

def vial(label_lines, messy=False):
    s = ''
    x, y, w, h = 85, 70, 70, 170
    # shadow
    s += f'<ellipse cx="{x+w/2}" cy="{y+h+6}" rx="{w/2+6}" ry="7" fill="#151517" opacity="0.7"/>'
    # glass
    s += f'<rect x="{x}" y="{y+26}" width="{w}" height="{h-26}" rx="9" fill="#cfd6dc" fill-opacity="0.22" stroke="#d9dee3" stroke-width="2"/>'
    # powder at bottom
    s += f'<rect x="{x+4}" y="{y+h-46}" width="{w-8}" height="42" rx="6" fill="#f2f2f2"/>'
    for _ in range(80):
        px = rng.uniform(x+6, x+w-6); py = rng.uniform(y+h-44, y+h-8)
        s += f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{rng.uniform(0.6,1.3):.2f}" fill="#d9d9d9"/>'
    # cap
    s += f'<rect x="{x-3}" y="{y}" width="{w+6}" height="30" rx="6" fill="#f4f6f8" stroke="#c9ced3" stroke-width="1.5"/>'
    s += f'<ellipse cx="{x+w/2}" cy="{y+3}" rx="{w/2-4}" ry="6" fill="#8e1f24"/>'
    # label
    ly = y + 62
    if messy:
        s += f'<path d="M {x-2} {ly} L {x+w+3} {ly+5} L {x+w+1} {ly+52} L {x} {ly+47} Z" fill="#fbfbf7" stroke="#d8d8cf"/>'
        # Separate Noto glyphs vary in tilt, baseline and stroke weight.
        for i, letter in enumerate(label_lines[0]):
            px, py = x + 6 + i * 10, ly + 28 + rng.uniform(-3, 3)
            angle, weight = rng.uniform(-14, 16), rng.uniform(.1, .8)
            s += (f'<text x="{px:.2f}" y="{py:.2f}" font-family="Noto Sans" '
                  f'font-size="16" font-style="italic" fill="#222" stroke="#222" '
                  f'stroke-width="{weight:.2f}" transform="rotate({angle:.2f} {px:.2f} {py:.2f})">'
                  f'{escape(letter)}</text>')
    else:
        s += f'<rect x="{x-1}" y="{ly}" width="{w+2}" height="50" rx="2" fill="#fbfbf7" stroke="#d8d8cf"/>'
        for i, t in enumerate(label_lines):
            s += f'<text x="{x+w/2}" y="{ly+22+i*20}" text-anchor="middle" font-family="Noto Sans, Noto Sans CJK JP" font-size="15" fill="#1a1a1a">{t}</text>'
    return s


def notebook(lines, japanese=False):
    if len(lines) < 5 or not all(isinstance(line, str) and line.strip() for line in lines):
        raise ValueError("Expected at least 5 nonempty notebook lines")
    art = '<rect width="240" height="320" fill="#faf9f3"/>'
    for y in range(42, 302, 20):
        art += f'<path d="M 10 {y} H 230" stroke="#ccd7df" stroke-width=".5"/>'
    art += '<path d="M 20 10 V 310" stroke="#dfb6b5" stroke-width=".6"/>'
    # Space all baselines above the SAMPLE mark at y=302.
    # One SVG text node per line: preserve the original spelling and spaces.
    for i, line in enumerate(lines):
        x, y = 26 + rng.uniform(-.5, .5), 40 + i * min(20, 240 / (len(lines) - 1))
        angle = rng.uniform(-.65, .65)
        # Fit every full line within the ruled page, including long CJK lines.
        units = sum(1 if unicodedata.east_asian_width(c) in ('W', 'F') else .62 for c in line)
        # Reserve letter spacing and one em for italic/rotation overhang.
        size = min(8.1, (198 - len(line) * .05) / (units + 1))
        family = 'Noto Sans CJK JP' if japanese else 'Noto Sans'
        art += (f'<text xml:space="preserve" x="{x:.3f}" y="{y}" font-family="{family}" '
                f'font-size="{size}" font-style="italic" letter-spacing=".05" '
                f'transform="rotate({angle:.3f} {x:.3f} {y})" fill="#26394a">{escape(line)}</text>')
    return art


def artwork(number, japanese=False):
    global rng
    rng = random.Random(700 + number)
    if number == 1:
        lines = NOTE_P1J if japanese else NOTE_P1
        art = notebook(lines, japanese=japanese)
    else:
        # Identical background for P3–P7 and dish geometry for P4–P6.
        rng = random.Random(7)
        art = bench()
        rng = random.Random(700 + number)
        if number in (3, 7):
            rng = random.Random(703)  # Same vial; P7 omits the date.
            art += vial(['XY-50'], messy=True) if number == 7 else vial(['XY-50 /', '12/01'])
            art += ('<defs><clipPath id="vial-powder"><rect x="89" y="194" width="62" height="42" rx="6"/></clipPath></defs>'
                    '<g clip-path="url(#vial-powder)">' + fibers(cx=120, cy=218, rad=17, n=7) + '</g>')
        else:
            art += watch_glass()
            art += {4: lambda: powder(), 5: lambda: fibers(),
                    6: lambda: powder(n=380) + fibers(n=18)}[number]()
    art += ('<rect x="166" y="302" width="70" height="13" rx="2" fill="#eee"/>'
            '<text x="201" y="311" text-anchor="middle" font-family="Noto Sans, Noto Sans CJK JP" '
            'font-size="6.5" fill="#444">SAMPLE / 見本</text>')
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="1536" height="2048" '
            'viewBox="0 0 240 320" style="display:block;font-family:Noto Sans,Noto Sans CJK JP">' + art + '</svg>')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('/placeholders'))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary, sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1536, "height": 2048}, device_scale_factor=1)
            for name in NAMES:
                number = int(name[1])
                page.set_content('<html><body style="margin:0;overflow:hidden;font-family:Noto Sans">' + artwork(number, japanese=name.endswith('J')) + '</body></html>')
                print(f'{name}: {verify_noto_fonts(page)}')
                png = Path(temporary) / 'image.png'
                page.screenshot(path=str(png), animations='disabled')
                target = Path(temporary) / f'{name}.jpg'
                subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(png),
                                '-map_metadata', '-1', '-frames:v', '1', '-q:v', '4',
                                '-threads', '1', '-fflags', '+bitexact', '-flags:v', '+bitexact',
                                str(target)], check=True)
                data = target.read_bytes()
                verify_jpeg(data)
                if len(data) > 400_000:
                    raise ValueError(f'{name} exceeds 400 KB')
                (args.output / target.name).write_bytes(data)
        finally:
            browser.close()


if __name__ == '__main__':
    main()
