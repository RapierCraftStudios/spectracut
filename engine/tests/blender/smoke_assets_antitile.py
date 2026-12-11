"""Blender smoke test for assets.antitile: builds a stochastic + macro-variation PBR material from generated maps, asserts the
node setup, renders a plane with a flat vs stochastic material at the same scale and requires the stochastic render to differ
and to contain no strong periodic autocorrelation peak (repeat detection).
Run: blender -b --factory-startup --python smoke_assets_antitile.py -- <engine_src_dir> <out_dir>
Prints NODES_OK and TILING_PEAK_FLAT=<x> TILING_PEAK_STOCH=<y>; exits 1 on failure."""
import bpy, os, sys, math
a = sys.argv[sys.argv.index("--") + 1:]
ENG, OUT = a[:2]
sys.path.insert(0, ENG)
from spectracut_engine.assets import antitile
os.makedirs(OUT, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)

# generated 256px 'texture': a distinctive blotch pattern so repetition is detectable
import random
random.seed(3)
N = 256
px = [0.0] * (N * N * 4)
blobs = [(random.random() * N, random.random() * N, 8 + random.random() * 22, random.random()) for _ in range(40)]
for y in range(N):
    for x in range(N):
        v = 0.25
        for bx, by, r, c in blobs:
            for ox in (-N, 0, N):
                for oy in (-N, 0, N):
                    d2 = (x - bx - ox) ** 2 + (y - by - oy) ** 2
                    if d2 < r * r:
                        v = max(v, 0.3 + 0.7 * c)
        i = (y * N + x) * 4; px[i:i + 4] = [v, v * 0.9, v * 0.8, 1.0]
img = bpy.data.images.new("gen", N, N); img.pixels = px; img.filepath_raw = os.path.join(OUT, "gen.png"); img.file_format = "PNG"; img.save()
flat = bpy.data.images.new("gen_flat", N, N); flat.pixels = [0.5, 0.5, 1.0, 1.0] * (N * N)
flat.filepath_raw = os.path.join(OUT, "gen_n.png"); flat.file_format = "PNG"; flat.save()
maps = {"color": img.filepath_raw, "rough": img.filepath_raw, "normal": flat.filepath_raw}

m_flat = antitile.build_material("flat", maps, tile_size_m=1.0, stochastic=False, macro=0.0, macro_rough=0.0, coord="UV")
m_st = antitile.build_material("stoch", maps, tile_size_m=1.0, stochastic=True, rotation=1.0, macro=0.3, coord="UV")
types = {n.bl_idname for n in m_st.node_tree.nodes}
need = {"ShaderNodeGroup", "ShaderNodeMapping", "ShaderNodeTexImage", "ShaderNodeBsdfPrincipled", "ShaderNodeNormalMap"}
assert need <= types, need - types
sg = antitile.stochastic_group(); mg = antitile.macro_group()
inner = {n.bl_idname for n in sg.nodes}
assert {"ShaderNodeTexVoronoi", "ShaderNodeVectorRotate", "ShaderNodeMapRange"} <= inner, inner
assert "ShaderNodeTexNoise" in {n.bl_idname for n in mg.nodes}
assert sum(1 for n in m_st.node_tree.nodes if n.bl_idname == "ShaderNodeTexImage") == 6  # color/rough/normal x (A,B)
print("NODES_OK")

sc = bpy.context.scene; sc.render.engine = "CYCLES"; sc.cycles.samples = 12; sc.cycles.device = "CPU"
sc.render.resolution_x = sc.render.resolution_y = 512; sc.render.image_settings.file_format = "PNG"
sc.view_settings.view_transform = "Standard"
w = bpy.data.worlds.new("w"); sc.world = w; w.use_nodes = True; w.node_tree.nodes["Background"].inputs[1].default_value = 1.5
bpy.ops.mesh.primitive_plane_add(size=1.0)  # 1 m plane, UV 0..1; mapping scale makes ~4 repeats via UV scale below
pl = bpy.context.object
cam = bpy.data.objects.new("c", bpy.data.cameras.new("c")); sc.collection.objects.link(cam); sc.camera = cam
cam.data.type = "ORTHO"; cam.data.ortho_scale = 1.0; cam.location = (0, 0, 2)
pl.scale = (1, 1, 1)
for mat in (m_flat, m_st):  # 4x4 repeats across the plane
    mp = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeMapping"); mp.inputs["Scale"].default_value = (4, 4, 4)
res = {}
for mat in (m_flat, m_st):
    pl.data.materials.clear(); pl.data.materials.append(mat)
    sc.render.filepath = os.path.join(OUT, mat.name + ".png"); bpy.ops.render.render(write_still=True)
    res[mat.name] = bpy.data.images.load(sc.render.filepath, check_existing=False)

def peak(im):
    """Max normalised autocorrelation at lags 1/4 plane (the repeat period), minus the median -> repeat strength."""
    W = im.size[0]; p = im.pixels[:]; g = [p[(i * 4)] for i in range(W * W)]
    mean = sum(g) / len(g); g = [x - mean for x in g]; var = sum(x * x for x in g) or 1.0
    def ac(dx, dy):
        s = 0.0
        for y in range(0, W - dy, 4):
            for x in range(0, W - dx, 4):
                s += g[y * W + x] * g[(y + dy) * W + x + dx]
        return s / (var / 16 * ((W - dx) * (W - dy)) / (W * W))
    per = W // 4
    return ac(per, 0) - sorted([ac(per + 11, 0), ac(per - 13, 0), ac(per + 29, 3), ac(per // 2 + 7, 5)])[1]
pf, ps = peak(res["flat"]), peak(res["stoch"])
print(f"TILING_PEAK_FLAT={pf:.3f} TILING_PEAK_STOCH={ps:.3f}")
ok = pf > 0.2 and ps < pf * 0.6
sys.exit(0 if ok else 1)
