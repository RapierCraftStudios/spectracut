"""CC0 sources: Poly Haven (api.polyhaven.com) and ambientCG (ambientcg.com/api/v2). Every record passes the licence gate."""
from __future__ import annotations
from .models import AssetFile, AssetRecord, check_licence
from .route import Fetcher

PH_API = "https://api.polyhaven.com"
ACG_API = "https://ambientcg.com/api/v2/full_json"
PH_MAPS = ("Diffuse", "Rough", "nor_gl", "Displacement", "AO", "Metal")
RES_ORDER = ["1k", "2k", "4k", "8k", "16k"]


def _pick_res(avail: list[str], want: str) -> str:
    """Wanted resolution if present, else the closest lower, else the lowest higher."""
    if want in avail:
        return want
    order = sorted(avail, key=lambda r: RES_ORDER.index(r) if r in RES_ORDER else 99)
    lower = [r for r in order if r in RES_ORDER and RES_ORDER.index(r) < RES_ORDER.index(want)]
    return lower[-1] if lower else order[0]


def polyhaven(aid: str, fetcher: Fetcher, role: str = "", res: str = "4k") -> AssetRecord:
    info, r1 = fetcher.get_json(f"{PH_API}/info/{aid}")
    files, r2 = fetcher.get_json(f"{PH_API}/files/{aid}")
    t = {0: "hdri", 1: "texture", 2: "model"}[info["type"]]
    out: list[AssetFile] = []
    got = res
    if t == "hdri":
        rs = list(files["hdri"]); got = _pick_res(rs, res)
        fmt = "exr" if "exr" in files["hdri"][got] else "hdr"
        f = files["hdri"][got][fmt]
        out.append(AssetFile(role="hdri", url=f["url"], rel_path=f"{aid}_{got}.{fmt}", size=f.get("size"), md5=f.get("md5")))
    elif t == "texture":
        got = _pick_res(list(files["Diffuse"]), res)
        for m in PH_MAPS:
            if m not in files:
                continue
            fm = files[m][got]
            fmt = "jpg" if "jpg" in fm else ("png" if "png" in fm else next(iter(fm)))
            if m == "nor_gl" and "png" in fm:
                fmt = "png"
            f = fm[fmt]
            out.append(AssetFile(role=m, url=f["url"], rel_path=f"{aid}_{m}_{got}.{fmt}", size=f.get("size"), md5=f.get("md5")))
    else:
        got = _pick_res(list(files["gltf"]), res)
        g = files["gltf"][got]["gltf"]
        out.append(AssetFile(role="gltf", url=g["url"], rel_path=f"{aid}_{got}.gltf", size=g.get("size"), md5=g.get("md5")))
        for p, f in (g.get("include") or {}).items():
            out.append(AssetFile(role="gltf-dep", url=f["url"], rel_path=p, size=f.get("size"), md5=f.get("md5")))
    authors = ", ".join(sorted((info.get("authors") or {}).keys())) or "Poly Haven contributors"
    return AssetRecord(
        id=aid, source="polyhaven", kind=t, name=info.get("name", aid), role=role, page_url=f"https://polyhaven.com/a/{aid}",
        licence=check_licence("CC0"), author=authors, resolution=got.upper(),
        preview_url=f"https://cdn.polyhaven.com/asset_img/thumbs/{aid}.png?width=512&height=512",
        files=out, metadata_route=r1 if r1 == r2 else f"{r1}+{r2}")


def ambientcg_search(q: str, fetcher: Fetcher, typ: str = "Material", limit: int = 12) -> list[dict]:
    d, _ = fetcher.get_json(f"{ACG_API}?type={typ}&q={q}&sort=Popular&limit={limit}&include=downloadData,imageData,tagData")
    return d.get("foundAssets", [])


def ambientcg(aid: str, fetcher: Fetcher, role: str = "", res: str = "4K", fmt: str = "JPG") -> AssetRecord:
    d, route = fetcher.get_json(f"{ACG_API}?id={aid}&include=downloadData,imageData")
    a = next((x for x in d["foundAssets"] if x["assetId"].lower() == aid.lower()), None)
    if not a:
        raise KeyError(f"ambientCG asset {aid} not found")
    dls = a["downloadFolders"]["default"]["downloadFiletypeCategories"]["zip"]["downloads"]
    want = f"{res}-{fmt}".upper()
    pick = next((x for x in dls if x["attribute"].upper() == want), None)
    if not pick:
        raise KeyError(f"{aid}: no {want} download (have {[x['attribute'] for x in dls]})")
    prev = (a.get("previewImage") or {}).get("512-JPG-FFFFFF", "")
    return AssetRecord(
        id=a["assetId"], source="ambientcg", kind="texture" if a["dataType"] == "Material" else a["dataType"].lower(),
        name=a.get("displayName", aid), role=role, page_url=f"https://ambientcg.com/view?id={a['assetId']}",
        licence=check_licence("CC0"), author="ambientCG (Lennart Demes)", resolution=res.upper(), preview_url=prev,
        files=[AssetFile(role="zip", url=pick["downloadLink"], rel_path=pick["fileName"], size=pick.get("size"))],
        metadata_route=route, notes="tags: " + ", ".join((a.get("tags") or [])[:8]))
