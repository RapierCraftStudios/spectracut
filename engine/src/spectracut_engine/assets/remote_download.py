"""Runs ON THE RENDER HOST (stdlib only; use Blender's bundled python): downloads a plan's files into
<root>/<source>/<id>/, verifies published md5, records sha256, unzips ambientCG zips. Usage: remote_download.py plan.json report.json"""
import hashlib, json, os, sys, urllib.request, zipfile

UA = {"User-Agent": "spectracut-assets/0.1"}


def digest(p, algo):
    h = hashlib.new(algo)
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def fetch(url, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".part"
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=300) as r, open(tmp, "wb") as o:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            o.write(b)
    os.replace(tmp, dst)


def main(plan_p, report_p):
    plan = json.load(open(plan_p)); root = plan["root"]; report = {}
    for a in plan["assets"]:
        d = os.path.join(root, a["source"], a["id"]); files = {}; extracted = []
        for f in a["files"]:
            dst = os.path.join(d, *f["rel_path"].split("/"))
            if not (os.path.exists(dst) and (not f.get("md5") or digest(dst, "md5") == f["md5"])):
                fetch(f["url"], dst)
            ok = (not f.get("md5")) or digest(dst, "md5") == f["md5"]
            files[f["rel_path"]] = {"sha256": digest(dst, "sha256"), "md5_ok": ok, "size": os.path.getsize(dst)}
            if not ok:
                print("MD5 MISMATCH", a["id"], f["rel_path"], flush=True)
            if dst.lower().endswith(".zip"):
                ex = os.path.join(d, "maps")
                with zipfile.ZipFile(dst) as z:
                    z.extractall(ex)
                    extracted += [os.path.join(ex, n) for n in z.namelist() if not n.endswith("/")]
        report[a["source"] + "/" + a["id"]] = {"dir": d, "files": files, "extracted": extracted}
        print("OK", a["source"], a["id"], len(files), flush=True)
    json.dump(report, open(report_p, "w"), indent=1)


if __name__ == "__main__":
    main(*sys.argv[1:3])
