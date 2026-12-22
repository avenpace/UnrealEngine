# Clawku fork (UE 5.9): the measured parts of a Clawku geometry plan (clawku-plan/1) as raw mesh buffers.
#
# A plan is written in metres, right-handed, +Y up, front +Z. Unreal is centimetres, left-handed, +Z up, so a plan
# point (x, y, z) becomes (x, z, y) * 100. The shapes are worked out in plan space and converted as they are
# emitted; each triangle's vertex order is then chosen in Unreal space so its front faces along its normals.
# No `unreal` import: this module is plain numbers and can be tested anywhere.

import math

CM = 100.0


class Buffers:
    """Vertex buffers of one part, in Unreal space. UV0 is in real metres (one unit of UV is one metre)."""

    def __init__(self, half):
        self.half = half
        self.positions, self.normals, self.uv0, self.uv1, self.indices = [], [], [], [], []
        self.uv_scale_min, self.uv_scale_max, self.degenerate = 1e9, 0.0, 0

    @property
    def triangles(self):
        return len(self.indices) // 3

    def tri(self, pts, nrms, uvs=None, uv1=None):
        out = [nrms[0][i] + nrms[1][i] + nrms[2][i] for i in range(3)]
        if uvs is None:
            axis = max(range(3), key=lambda i: abs(out[i]))
            ua, wa = (axis + 1) % 3, (axis + 2) % 3
            uvs = [(p[ua] + self.half[ua], p[wa] + self.half[wa]) for p in pts]
        e1 = [pts[1][i] - pts[0][i] for i in range(3)]
        e2 = [pts[2][i] - pts[0][i] for i in range(3)]
        cross = _cross(e1, e2)
        real = math.sqrt(sum(c * c for c in cross)) * 0.5
        flat = abs((uvs[1][0] - uvs[0][0]) * (uvs[2][1] - uvs[0][1]) - (uvs[1][1] - uvs[0][1]) * (uvs[2][0] - uvs[0][0])) * 0.5
        if real < 1e-10 or flat < 1e-10:
            self.degenerate += 1
        else:
            self.uv_scale_min = min(self.uv_scale_min, flat / real)
            self.uv_scale_max = max(self.uv_scale_max, flat / real)
        # The same triangle in Unreal space: swapping two axes mirrors it, so the facing is tested there.
        up = [(p[0] * CM, p[2] * CM, p[1] * CM) for p in pts]
        un = [(n[0], n[2], n[1]) for n in nrms]
        uo = (out[0], out[2], out[1])
        ucross = _cross([up[1][i] - up[0][i] for i in range(3)], [up[2][i] - up[0][i] for i in range(3)])
        # A DynamicMesh triangle (a, b, c) faces along -(b - a) x (c - a).
        order = (0, 1, 2) if sum(ucross[i] * uo[i] for i in range(3)) < 0.0 else (0, 2, 1)
        base = len(self.positions)
        for k in order:
            self.positions.append(up[k])
            self.normals.append(un[k])
            self.uv0.append(uvs[k])
            if uv1 is not None:
                self.uv1.append(uv1[k])
        self.indices.extend((base, base + 1, base + 2))

    def quad(self, pts, nrms, uvs=None, uv1=None):
        for a, b, c in ((0, 1, 2), (0, 2, 3)):
            self.tri([pts[a], pts[b], pts[c]], [nrms[a], nrms[b], nrms[c]],
                     None if uvs is None else [uvs[a], uvs[b], uvs[c]], None if uv1 is None else [uv1[a], uv1[b], uv1[c]])


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _unit(axis, sign):
    v = [0.0, 0.0, 0.0]
    v[axis] = float(sign)
    return v


RING = ((-1, -1), (1, -1), (1, 1), (-1, 1))


def box(size, bevel=0.0, segments=0):
    """A box centred on the origin: plain (12 triangles), chamfered (segments 1, 44 triangles) or rounded."""
    h = [s * 0.5 for s in size]
    b = Buffers(h)
    if bevel <= 0.0 or segments <= 0:
        for a in range(3):
            u, w = (a + 1) % 3, (a + 2) % 3
            for sgn in (-1.0, 1.0):
                pts = []
                for ku, kw in RING:
                    p = [0.0, 0.0, 0.0]
                    p[a], p[u], p[w] = sgn * h[a], ku * h[u], kw * h[w]
                    pts.append(p)
                b.quad(pts, [_unit(a, sgn)] * 4)
    elif segments == 1:
        def corner(signs, face):
            p = [signs[i] * (h[i] - bevel) for i in range(3)]
            p[face] = signs[face] * h[face]
            return p

        for sx in (-1, 1):
            for sy in (-1, 1):
                for sz in (-1, 1):
                    s = (sx, sy, sz)
                    b.tri([corner(s, 0), corner(s, 1), corner(s, 2)], [_unit(0, sx), _unit(1, sy), _unit(2, sz)])
        for a in range(3):
            u, w = (a + 1) % 3, (a + 2) % 3
            for sgn in (-1, 1):
                pts = []
                for ku, kw in RING:
                    s = [0, 0, 0]
                    s[a], s[u], s[w] = sgn, ku, kw
                    pts.append(corner(s, a))
                b.quad(pts, [_unit(a, sgn)] * 4)
            for su in (-1, 1):
                for sw in (-1, 1):
                    s0, s1 = [0, 0, 0], [0, 0, 0]
                    s0[a], s0[u], s0[w] = -1, su, sw
                    s1[a], s1[u], s1[w] = 1, su, sw
                    b.quad([corner(s0, u), corner(s1, u), corner(s1, w), corner(s0, w)],
                           [_unit(u, su), _unit(u, su), _unit(w, sw), _unit(w, sw)])
    else:
        # A grid on every face, pushed out from the inner box by the bevel radius.
        inner = [x - bevel for x in h]

        def steps(half):
            return [-half + bevel * i / segments for i in range(segments + 1)] + [half - bevel + bevel * i / segments for i in range(segments + 1)]

        for a in range(3):
            u, w = (a + 1) % 3, (a + 2) % 3
            qu, qw = steps(h[u]), steps(h[w])
            for sgn in (-1.0, 1.0):
                pos, nor = [], []
                for i in qu:
                    for j in qw:
                        p = [0.0, 0.0, 0.0]
                        p[a], p[u], p[w] = sgn * h[a], i, j
                        q = [max(-inner[k], min(inner[k], p[k])) for k in range(3)]
                        d = [p[k] - q[k] for k in range(3)]
                        ln = math.sqrt(sum(x * x for x in d)) or 1.0
                        n = [x / ln for x in d]
                        pos.append([q[k] + n[k] * bevel for k in range(3)])
                        nor.append(n)
                m = len(qw)
                for i in range(len(qu) - 1):
                    for j in range(m - 1):
                        k = [i * m + j, (i + 1) * m + j, (i + 1) * m + j + 1, i * m + j + 1]
                        b.quad([pos[x] for x in k], [nor[x] for x in k])
    return b


def cyl(size, bevel=0.0, sides=12):
    """An upright cylinder (diameter size[0], height size[1]); its side is unrolled in metres."""
    r, hy = size[0] * 0.5, size[1] * 0.5
    b = Buffers([r, hy, r])
    rings = [(r, -hy, (1.0, 0.0)), (r, hy, (1.0, 0.0))]
    if bevel > 0.0:
        s = math.sqrt(0.5)
        rings = [(r - bevel, -hy, (s, -s)), (r, -hy + bevel, (1.0, 0.0)), (r, hy - bevel, (1.0, 0.0)), (r - bevel, hy, (s, s))]
    tau = math.pi * 2.0
    for i in range(sides):
        a0, a1 = tau * i / sides, tau * (i + 1) / sides
        for k in range(len(rings) - 1):
            pts, nrms, uvs = [], [], []
            for ring, ang in ((rings[k], a0), (rings[k], a1), (rings[k + 1], a1), (rings[k + 1], a0)):
                pts.append([math.cos(ang) * ring[0], ring[1], math.sin(ang) * ring[0]])
                nrms.append([math.cos(ang) * ring[2][0], ring[2][1], math.sin(ang) * ring[2][0]])
                uvs.append((ang * r, ring[1] + hy))
            b.quad(pts, nrms, uvs)
        for ring, cn in ((rings[0], [0.0, -1.0, 0.0]), (rings[-1], [0.0, 1.0, 0.0])):
            b.tri([[0.0, ring[1], 0.0], [math.cos(a0) * ring[0], ring[1], math.sin(a0) * ring[0]],
                   [math.cos(a1) * ring[0], ring[1], math.sin(a1) * ring[0]]], [cn, cn, cn])
    return b


def pane(size):
    """A flat pane facing the plan's +Z. UV0 runs 0-1 across it (v down); UV1 carries its real width and height."""
    w, h = size[0] * 0.5, size[1] * 0.5
    b = Buffers([w, h, 0.0])
    n = [0.0, 0.0, 1.0]
    real = (size[0], size[1])
    b.quad([[-w, -h, 0.0], [w, -h, 0.0], [w, h, 0.0], [-w, h, 0.0]], [n] * 4, [(0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0)], [real] * 4)
    b.uv_scale_min, b.uv_scale_max = 1e9, 0.0            # a 0-1 pane is not measured in metres
    return b


def mesh(spec):
    """Plain triangles from the plan (a folded sheet): three vertices each with normals, UV in metres and a second UV
    (x: 1 on an edge, 0 in the face; y: 1 on the sheet's border)."""
    size = [float(x) for x in spec["size"]]
    b = Buffers([s / 2.0 for s in size])
    v, n, u, u2 = spec["vertices"], spec["normals"], spec["uv"], spec["uv2"]
    for t in range(len(v) // 9):
        ids = (t * 3, t * 3 + 1, t * 3 + 2)
        b.tri([v[i * 3:i * 3 + 3] for i in ids], [n[i * 3:i * 3 + 3] for i in ids], [tuple(u[i * 2:i * 2 + 2]) for i in ids],
              [tuple(u2[i * 2:i * 2 + 2]) for i in ids])
    return b


def part(spec):
    """The buffers of one plan part: {"shape": "box"|"cyl"|"pane", "size": [x, y, z], "bevel", "segments", "sides"}."""
    kind, size = str(spec.get("shape", "box")), [float(x) for x in spec["size"]]
    if kind == "mesh":
        return mesh(spec)
    if kind == "cyl":
        return cyl(size, float(spec.get("bevel", 0.0)), int(spec.get("sides", 12)))
    if kind == "pane":
        return pane(size)
    return box(size, float(spec.get("bevel", 0.0)), int(spec.get("segments", 0)))
