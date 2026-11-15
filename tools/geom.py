"""Простые геометрические чертежи в SVG по координатам.

Пример:
    import sys; sys.path.insert(0, "tools")
    from geom import Figure, foot, midpoint

    f = Figure()
    A = f.point("A", 0, 0); B = f.point("B", 6, 0); C = f.point("C", 2, 4)
    H = f.point("H", *foot(C, A, B))
    f.polygon(A, B, C)
    f.segment(C, H, dashed=True)
    f.right_angle(C, H, B)
    f.angle(C, A, B, label="45°")
    f.ticks(A, H, 1); f.ticks(H, C, 1)
    f.seg_label(A, B, "6")
    f.save("figures/task3.svg")

Координаты математические (ось y вверх), масштаб подбирается автоматически.
Подписи точек ставятся снаружи фигуры автоматически; можно задать pos="ne"/"s"/... вручную.
"""

import math
import os

DIRS = {
    "n": (0, 1), "s": (0, -1), "e": (1, 0), "w": (-1, 0),
    "ne": (0.71, 0.71), "nw": (-0.71, 0.71), "se": (0.71, -0.71), "sw": (-0.71, -0.71),
}


class P:
    def __init__(self, name, x, y, pos=None, dot=False):
        self.name, self.x, self.y, self.pos, self.dot = name, float(x), float(y), pos, dot

    def __iter__(self):
        yield self.x
        yield self.y


# ---------- вспомогательная геометрия (возвращают координаты (x, y))


def midpoint(a, b):
    (ax, ay), (bx, by) = a, b
    return ((ax + bx) / 2, (ay + by) / 2)


def foot(p, a, b):
    """Основание перпендикуляра из p на прямую ab."""
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    return (ax + t * dx, ay + t * dy)


def intersect(a, b, c, d):
    """Точка пересечения прямых ab и cd."""
    (x1, y1), (x2, y2), (x3, y3), (x4, y4) = a, b, c, d
    den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(den) < 1e-12:
        raise ValueError("Прямые параллельны")
    t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den
    return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))


def polar(center, r, deg):
    """Точка на расстоянии r от center под углом deg (в градусах, от оси x против часовой)."""
    cx, cy = center
    return (cx + r * math.cos(math.radians(deg)), cy + r * math.sin(math.radians(deg)))


def along(a, b, t):
    """Точка, делящая отрезок ab: t=0 → a, t=1 → b."""
    (ax, ay), (bx, by) = a, b
    return (ax + t * (bx - ax), ay + t * (by - ay))


def dist(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


# ---------- чертёж


class Figure:
    def __init__(self, size=340, stroke=2.2, font=22):
        self.size, self.stroke, self.font = size, stroke, font
        self.points, self.items, self.circles = [], [], []
        self.neighbors = {}

    # объекты
    def point(self, name, x, y, pos=None, dot=False):
        p = P(name, x, y, pos, dot)
        self.points.append(p)
        return p

    def _link(self, a, b):
        self.neighbors.setdefault(id(a), []).append(b)
        self.neighbors.setdefault(id(b), []).append(a)

    def segment(self, a, b, dashed=False, color="#1e1e1e"):
        self.items.append(("seg", a, b, dashed, color))
        if isinstance(a, P) and isinstance(b, P):
            self._link(a, b)

    def polygon(self, *pts, dashed=False):
        for i in range(len(pts)):
            self.segment(pts[i], pts[(i + 1) % len(pts)], dashed)

    def circle(self, center, r, dashed=False):
        self.circles.append((center, r))
        self.items.append(("circle", center, r, dashed))

    def angle(self, a, vertex, b, arcs=1, label=None, color="#1e1e1e"):
        self.items.append(("angle", a, vertex, b, arcs, label, color))

    def right_angle(self, a, vertex, b):
        self.items.append(("right", a, vertex, b))

    def ticks(self, a, b, n=1):
        self.items.append(("ticks", a, b, n))

    def seg_label(self, a, b, text, side=1):
        """Подпись у середины отрезка; side=1/-1 — с какой стороны."""
        self.items.append(("seglabel", a, b, text, side))

    def text(self, x, y, text, italic=False):
        self.items.append(("text", x, y, text, italic))

    # отрисовка
    def _transform(self):
        xs = [p.x for p in self.points]
        ys = [p.y for p in self.points]
        for (c, r) in self.circles:
            xs += [c[0] - r, c[0] + r]
            ys += [c[1] - r, c[1] + r]
        minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
        k = self.size / max(maxx - minx, maxy - miny, 1e-9)
        pad = self.font * 1.6
        w = (maxx - minx) * k + 2 * pad
        h = (maxy - miny) * k + 2 * pad
        return (lambda x, y: (pad + (x - minx) * k, pad + (maxy - y) * k)), k, w, h

    def _label_dir(self, p):
        if p.pos:
            return DIRS[p.pos]
        nbrs = self.neighbors.get(id(p), [])
        vx = vy = 0.0
        for q in nbrs:
            d = math.hypot(q.x - p.x, q.y - p.y) or 1
            vx += (q.x - p.x) / d
            vy += (q.y - p.y) / d
        if math.hypot(vx, vy) < 1e-6:
            cx = sum(q.x for q in self.points) / len(self.points)
            cy = sum(q.y for q in self.points) / len(self.points)
            vx, vy = cx - p.x, cy - p.y
            if math.hypot(vx, vy) < 1e-6:
                vx, vy = -1, -1
        n = math.hypot(vx, vy)
        return (-vx / n, -vy / n)

    def svg(self):
        T, k, W, H = self._transform()
        s, f = self.stroke, self.font
        out = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{W:.0f}" height="{H:.0f}" '
            f'viewBox="0 0 {W:.1f} {H:.1f}">',
            '<g fill="none" stroke-linecap="round" stroke-linejoin="round">',
        ]

        def ang(vertex, p):
            (vx, vy), (px, py) = T(*vertex), T(*p)
            return math.atan2(py - vy, px - vx)

        for it in self.items:
            kind = it[0]
            if kind == "seg":
                _, a, b, dashed, color = it
                (x1, y1), (x2, y2) = T(*a), T(*b)
                dash = ' stroke-dasharray="7 6"' if dashed else ""
                out.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{color}" stroke-width="{s}"{dash}/>')
            elif kind == "circle":
                _, c, r, dashed = it
                cx, cy = T(*c)
                dash = ' stroke-dasharray="7 6"' if dashed else ""
                out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * k:.1f}" stroke="#1e1e1e" stroke-width="{s}"{dash}/>')
            elif kind == "angle":
                _, a, v, b, arcs, label, color = it
                a1, a2 = ang(v, a), ang(v, b)
                d = (a2 - a1 + math.pi) % (2 * math.pi) - math.pi
                vx, vy = T(*v)
                for i in range(arcs):
                    r = 22 + 5 * i
                    x1, y1 = vx + r * math.cos(a1), vy + r * math.sin(a1)
                    x2, y2 = vx + r * math.cos(a1 + d), vy + r * math.sin(a1 + d)
                    sweep = 1 if d > 0 else 0
                    out.append(f'<path d="M{x1:.1f},{y1:.1f} A{r},{r} 0 0 {sweep} {x2:.1f},{y2:.1f}" stroke="{color}" stroke-width="{s * 0.75:.2f}"/>')
                if label:
                    mid = a1 + d / 2
                    r = 22 + 5 * (arcs - 1) + f * 0.9
                    out.append(self._text(vx + r * math.cos(mid), vy + r * math.sin(mid), label, f * 0.8))
            elif kind == "right":
                _, a, v, b = it
                vx, vy = T(*v)
                a1, a2 = ang(v, a), ang(v, b)
                q = 12
                p1 = (vx + q * math.cos(a1), vy + q * math.sin(a1))
                p2 = (vx + q * math.cos(a2), vy + q * math.sin(a2))
                p3 = (p1[0] + p2[0] - vx, p1[1] + p2[1] - vy)
                out.append(f'<path d="M{p1[0]:.1f},{p1[1]:.1f} L{p3[0]:.1f},{p3[1]:.1f} L{p2[0]:.1f},{p2[1]:.1f}" stroke="#1e1e1e" stroke-width="{s * 0.75:.2f}"/>')
            elif kind == "ticks":
                _, a, b, n = it
                (x1, y1), (x2, y2) = T(*a), T(*b)
                mx, my = (x1 + x2) / 2, (y1 + y2) / 2
                L = math.hypot(x2 - x1, y2 - y1) or 1
                ux, uy = (x2 - x1) / L, (y2 - y1) / L
                nx, ny = -uy, ux
                for i in range(n):
                    off = (i - (n - 1) / 2) * 5
                    cx, cy = mx + ux * off, my + uy * off
                    out.append(f'<line x1="{cx - nx * 7:.1f}" y1="{cy - ny * 7:.1f}" x2="{cx + nx * 7:.1f}" y2="{cy + ny * 7:.1f}" stroke="#1e1e1e" stroke-width="{s * 0.8:.2f}"/>')
            elif kind == "seglabel":
                _, a, b, text, side = it
                (x1, y1), (x2, y2) = T(*a), T(*b)
                L = math.hypot(x2 - x1, y2 - y1) or 1
                nx, ny = -(y2 - y1) / L * side, (x2 - x1) / L * side
                out.append(self._text((x1 + x2) / 2 + nx * f * 0.75, (y1 + y2) / 2 + ny * f * 0.75, text, f * 0.85))
            elif kind == "text":
                _, x, y, text, italic = it
                tx, ty = T(x, y)
                out.append(self._text(tx, ty, text, f * 0.85, italic))

        out.append("</g>")
        for p in self.points:
            x, y = T(p.x, p.y)
            if p.dot:
                out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.2" fill="#1e1e1e"/>')
            if p.name:
                dx, dy = self._label_dir(p)
                out.append(self._text(x + dx * f * 0.8, y - dy * f * 0.8, p.name, f, italic=True))
        out.append("</svg>")
        return "\n".join(out)

    def _text(self, x, y, text, size, italic=False):
        style = ' font-style="italic"' if italic else ""
        text = text.replace("&", "&amp;").replace("<", "&lt;")
        return (
            f'<text x="{x:.1f}" y="{y:.1f}" font-family="Times New Roman, serif" font-size="{size:.0f}"{style} '
            f'fill="#1e1e1e" stroke="none" text-anchor="middle" dominant-baseline="central">{text}</text>'
        )

    def save(self, path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(self.svg())
        return path
