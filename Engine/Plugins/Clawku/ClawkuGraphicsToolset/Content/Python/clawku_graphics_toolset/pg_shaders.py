# Clawku fork (UE 5.9): the HLSL of the Clawku procedural materials, written for Custom material nodes.
#
# All maths is done in the plan's space (metres, +Y up): a world position P in Unreal units is P.xzy * 0.01 and a
# direction D is D.xzy. Per instance the mesh carries seven numbers (PerInstanceCustomData): 0-2 the part's tint,
# 3-6 four numbers for the shader (a room's number, light on, lamp warmth, curtains / glow in own colour).

NOISE = """
struct PgNoise {
	float hash1(float n) { return frac(sin(n * 127.1) * 43758.5453); }
	float hash2(float2 p) { p = frac(p * float2(123.34, 456.21)); p += dot(p, p + 45.32); return frac(p.x * p.y); }
	float vnoise(float2 p) {
		float2 i = floor(p); float2 f = frac(p); f = f * f * (3.0 - 2.0 * f);
		return lerp(lerp(hash2(i), hash2(i + float2(1.0, 0.0)), f.x), lerp(hash2(i + float2(0.0, 1.0)), hash2(i + float2(1.0, 1.0)), f.x), f.y);
	}
	float fbm(float2 p) {
		float a = 0.5; float s = 0.0;
		for (int i = 0; i < 4; i++) { s += a * vnoise(p); p *= 2.03; a *= 0.5; }
		return s;
	}
};
PgNoise g;
"""

# Inputs: P N UV Tint C0 C1 C2 C3 BaseColor WearTone Emission Roughness Metallic NormalStrength TileM DampHeight Damp
#         Streaks Dirt Wet EmissionEnergy UseMaps UseInstanceGlow DebugView AlbedoTex NormalTex OrmTex
# Returns base colour; extra outputs Rough, Metal, AO, WN (world normal, Unreal space), Glow.
SURFACE = NOISE + """
float3 wp = P.xzy * 0.01;
float3 n = normalize(N.xzy);
float3 w = pow(abs(n), 4.0);
w /= (w.x + w.y + w.z);
float2 ux = wp.zy / TileM;
float2 uy = wp.xz / TileM;
float2 uz = wp.xy / TileM;
float3 ta = Texture2DSample(AlbedoTex, AlbedoTexSampler, ux).rgb * w.x + Texture2DSample(AlbedoTex, AlbedoTexSampler, uy).rgb * w.y + Texture2DSample(AlbedoTex, AlbedoTexSampler, uz).rgb * w.z;
float3 orm = Texture2DSample(OrmTex, OrmTexSampler, ux).rgb * w.x + Texture2DSample(OrmTex, OrmTexSampler, uy).rgb * w.y + Texture2DSample(OrmTex, OrmTexSampler, uz).rgb * w.z;
float3 tx = Texture2DSample(NormalTex, NormalTexSampler, ux).xyz * 2.0 - 1.0;
float3 ty = Texture2DSample(NormalTex, NormalTexSampler, uy).xyz * 2.0 - 1.0;
float3 tz = Texture2DSample(NormalTex, NormalTexSampler, uz).xyz * 2.0 - 1.0;
tx.xy *= NormalStrength; ty.xy *= NormalStrength; tz.xy *= NormalStrength;
// Each projection's tangent normal is swung onto its world axis and the three are blended.
float3 nx = float3(tx.z * sign(n.x), tx.y, tx.x);
float3 ny = float3(ty.x, ty.z * sign(n.y), ty.y);
float3 nz = float3(tz.x, tz.y, tz.z * sign(n.z));
float maps = step(0.5, UseMaps);
float3 albedo = lerp(BaseColor, ta, maps);
float rough = lerp(Roughness, orm.g, maps);
float metal = lerp(Metallic, orm.b, maps);
float ao = lerp(1.0, orm.r, maps);
float3 wn = normalize(lerp(n, nx * w.x + ny * w.y + nz * w.z + n, maps));
albedo *= Tint;
// Age in world space, so it runs across the joints between parts.
float side = 1.0 - abs(n.y);
float along = dot(wp.xz, float2(n.z, -n.x));
float rise = smoothstep(DampHeight, 0.0, wp.y + (g.fbm(float2(along, wp.y) * 0.9) - 0.5) * DampHeight) * Damp * side;
float run = smoothstep(0.55, 0.95, g.vnoise(float2(along * 2.6, wp.y * 0.11)) * 0.7 + g.fbm(float2(along * 9.0, wp.y * 0.6)) * 0.45) * Streaks * side;
float grime = smoothstep(0.45, 0.8, g.fbm(wp.xz * 0.35 + wp.y * 0.21)) * Dirt;
float age = saturate(rise + run * 0.8 + grime * 0.6);
albedo = lerp(albedo, albedo * WearTone * 1.6, age * 0.75);
rough = lerp(rough, min(1.0, rough + 0.15), age);
float puddle = smoothstep(0.5, 0.62, g.fbm(wp.xz * 0.16)) * Wet * smoothstep(0.9, 0.99, n.y);
albedo *= lerp(1.0, 0.45, max(puddle, Wet * 0.35 * smoothstep(0.6, 1.0, n.y)));
rough = lerp(rough, 0.32, Wet * 0.75 * smoothstep(0.6, 1.0, n.y));
rough = lerp(rough, 0.05, puddle);
wn = normalize(lerp(wn, n, step(0.5, puddle) * puddle));
// Folded paper: the mesh marks its fold lines in the second UV (x 1 on an edge, y 1 on the sheet's border).
float fold = smoothstep(0.0, 1.0, FoldUV.x) * Crease;
albedo *= lerp(1.0, 0.7, fold * (1.0 - FoldUV.y));
albedo = lerp(albedo, min(albedo * 1.15, float3(1.0, 1.0, 1.0)), fold * FoldUV.y * 0.6);
rough = min(1.0, rough + 0.12 * fold);
float3 glow = Emission * EmissionEnergy;
float3 lamp = lerp(lerp(float3(0.75, 0.9, 1.0), float3(1.0, 0.62, 0.3), C2), Tint * 1.4, C3);
glow *= lerp(float3(1.0, 1.0, 1.0), C1 * lamp, step(0.5, UseInstanceGlow));
Rough = rough; Metal = metal; AO = ao; WN = wn.xzy; Glow = glow;
if (DebugView > 2.5 && DebugView < 3.5) {
	// 3 lighting only: every surface the same matt grey, its own normals kept.
	Metal = 0.0; Glow = float3(0.0, 0.0, 0.0);
	return float3(0.7, 0.7, 0.7);
}
if (DebugView > 0.5) {
	// 1 albedo, 2 roughness, 4 the UV layout (a half-metre checker with the UV as colour).
	float2 c = floor(UV * 2.0);
	float chk = fmod(abs(c.x + c.y), 2.0);
	float3 shown = DebugView < 1.5 ? albedo : (DebugView < 2.5 ? float3(rough, rough, rough) : float3(frac(UV), 0.25) * lerp(0.55, 1.0, chk));
	Rough = 1.0; Metal = 0.0; AO = 1.0; Glow = shown;
	return float3(0.0, 0.0, 0.0);
}
return albedo;
"""

# Inputs: P N V R UV Pane C0 C1 C2 C3 RoomDepth Energy Dirt Curtains OutsideView SkyTop SkyHorizon GlassTint
# Returns the emitted colour (the room behind the glass); extra outputs Base, Rough.
WINDOW = NOISE + """
float3 wp = P.xzy * 0.01;
float3 n = normalize(N.xzy);
float3 v = normalize(V.xzy);                       // from this point to the eye
// The pane's own axes: across it, up it, out of it. The room is the box x in [-w/2, w/2], y in [-h/2, h/2],
// z in [-depth, 0]; the eye looks towards -z.
float3 right = normalize(cross(float3(0.0, 1.0, 0.0), n));
float3 up = cross(n, right);
float3 d = float3(dot(-v, right), dot(-v, up), dot(-v, n));
float2 hf = Pane * 0.5;
float3 at = float3((UV.x - 0.5) * Pane.x, (0.5 - UV.y) * Pane.y, 0.0);
float id = floor(C0 * 4096.0 + 0.5);
float3 col;
float on = C1;
float3 skymix = lerp(SkyHorizon, SkyTop, 0.6);
if (OutsideView > 0.5) {
	col = lerp(SkyHorizon, SkyTop, saturate(-v.y * 2.2 + 0.25)) * Energy;
	on = 1.0;
} else {
	float depth = RoomDepth * (0.75 + 0.5 * g.hash1(id + 2.0));
	d.z = min(d.z, -0.001);
	float3 fr = float3(d.x > 0.0 ? hf.x : -hf.x, d.y > 0.0 ? hf.y : -hf.y, -depth);
	float3 t3 = (fr - at) / d;
	float t = min(t3.x, min(t3.y, t3.z));
	float3 hit = at + d * t;
	float3 wall = lerp(float3(0.78, 0.72, 0.6), lerp(float3(0.55, 0.7, 0.66), float3(0.8, 0.62, 0.55), g.hash1(id + 5.0)), g.hash1(id + 7.0));
	float3 surf;
	float3 nrm;
	if (t == t3.z) {
		// The back wall with a few pieces of the household's furniture, drawn flat.
		float2 uv = float2(hit.x / Pane.x + 0.5, hit.y / Pane.y + 0.5);
		surf = wall;
		for (int i = 0; i < 3; i++) {
			float k = id * 17.0 + float(i) * 5.3;
			float x0 = g.hash1(k) * 0.75;
			float wd = 0.12 + g.hash1(k + 1.0) * 0.22;
			float ht = 0.25 + g.hash1(k + 2.0) * 0.45;
			if (uv.x > x0 && uv.x < x0 + wd && uv.y < ht) {
				float3 wood = lerp(float3(0.32, 0.2, 0.12), float3(0.55, 0.42, 0.3), g.hash1(k + 3.0));
				float shelves = step(0.12, frac(uv.y * (3.0 + floor(g.hash1(k + 4.0) * 4.0)) / ht * 0.5));
				surf = wood * lerp(0.55, 1.0, shelves);
			}
		}
		float px = 0.2 + g.hash1(id * 3.1) * 0.5;
		if (abs(uv.x - px) < 0.07 && abs(uv.y - 0.68) < 0.09) {
			surf = lerp(float3(0.75, 0.2, 0.15), float3(0.2, 0.4, 0.5), g.hash1(id * 9.7));
		}
		nrm = float3(0.0, 0.0, 1.0);
	} else if (t == t3.y) {
		float boards = step(0.06, frac(hit.x * 4.0)) * 0.25 + 0.75;
		surf = d.y < 0.0 ? float3(0.34, 0.24, 0.16) * boards : float3(0.82, 0.8, 0.74);
		nrm = float3(0.0, d.y < 0.0 ? 1.0 : -1.0, 0.0);
	} else {
		surf = wall * 0.92;
		nrm = float3(d.x > 0.0 ? -1.0 : 1.0, 0.0, 0.0);
	}
	// One lamp hangs in the room; it lights the walls by distance and facing.
	float3 lamp = float3((g.hash1(id + 11.0) - 0.5) * Pane.x * 0.5, hf.y - 0.35, -depth * (0.35 + 0.3 * g.hash1(id + 13.0)));
	float3 to = lamp - hit;
	float fall = 1.0 / (1.0 + dot(to, to) * 0.55);
	float facing = saturate(dot(normalize(to), nrm)) * 0.8 + 0.2;
	float3 lampcol = lerp(float3(0.72, 0.88, 1.0), float3(1.0, 0.66, 0.34), C2);
	col = surf * lampcol * fall * facing * Energy * 2.2;
	float3 oc = at - lamp;
	float b = dot(oc, d);
	float closest = dot(oc, oc) - b * b;
	if (-b > 0.0 && -b < t) {
		col += lampcol * Energy * 3.0 * smoothstep(0.012, 0.0, closest);
	}
	if (Curtains > 0.5 && C3 > 0.15) {
		// A cloth plane just behind the glass, drawn in from both sides.
		float tc = (-0.12 - at.z) / d.z;
		float3 ch = at + d * tc;
		float gap = (1.0 - C3) * hf.x;
		if (tc < t && abs(ch.x) > gap && abs(ch.y) < hf.y) {
			float fold = 0.75 + 0.25 * sin(ch.x * 38.0 + sin(ch.y * 3.0));
			float3 cloth = lerp(float3(0.85, 0.8, 0.68), float3(0.6, 0.3, 0.28), g.hash1(id + 17.0)) * fold;
			col = lerp(cloth * lampcol * Energy * 0.55, col, 0.12);
		}
	}
	// A dark room still takes a little of the evening through its window: dim and cool, never a black hole.
	col = lerp(surf * skymix * 0.16 * facing, col, on);
}
float grime = g.vnoise(wp.xy * 2.3 + wp.zy * 1.7) * 0.6 + smoothstep(0.35, 0.5, max(abs(UV.x - 0.5), abs(UV.y - 0.5))) * 0.6;
col *= 1.0 - Dirt * 0.55 * grime;
if (OutsideView < 0.5) {
	// The glass also mirrors the sky: strongest at a glancing angle, and what you mostly see of a dark room.
	float3 refl = R.xzy;
	float fres = 0.06 + 0.94 * pow(1.0 - saturate(dot(v, n)), 4.0);
	col += lerp(SkyHorizon, SkyTop, saturate(refl.y * 1.6 + 0.2)) * fres * (1.0 - Dirt * 0.5 * grime) * 0.5;
}
Base = GlassTint * (on > 0.5 ? 0.02 : 0.06);
Rough = lerp(0.06, 0.35, Dirt * grime);
return col;
"""

# Inputs: V Top Horizon Ground Energy. The sky as a dome of colour: horizon to zenith above, horizon to ground below.
SKY = """
float up = -normalize(V).z;
float3 above = lerp(Horizon, Top, pow(saturate(up), 0.45));
float3 below = lerp(Horizon, Ground, saturate(-up * 6.0));
return (up >= 0.0 ? above : below) * Energy;
"""

# Inputs: UV Pane Tint C0 C1 Cols Rows Energy SheetTex. A board that shows one picture of a painted sheet (a grid read
# left to right, top to bottom); C0 is the picture's number (1 the first, 0 the board's plain colour), C1 lit from
# behind. Returns base colour; extra output Glow.
SHEET = """
float index = floor(C0 + 0.5) - 1.0;
float aspect = Pane.x / max(Pane.y, 0.001);
float2 uv = UV - 0.5;
if (aspect < 1.0) { uv.x *= aspect; } else { uv.y /= aspect; }
uv = clamp(uv + 0.5, 0.004, 0.996);
float2 cell = float2(fmod(max(index, 0.0), Cols), floor(max(index, 0.0) / Cols));
float3 pic = Texture2DSample(SheetTex, SheetTexSampler, (cell + uv) / float2(Cols, Rows)).rgb;
float3 c = index >= 0.0 ? pic : Tint;
Glow = c * Energy * C1;
return c;
"""
