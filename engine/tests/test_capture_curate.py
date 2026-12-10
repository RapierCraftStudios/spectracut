"""Legibility math at display sizes, busy rejection, ranking, picking, contact-sheet layout. No browser."""
import pytest
from PIL import Image

from spectracut_engine.capture import (CaptureRecord, ScreenSet, Usage, contact_sheet, curate, effective_height, judge, rank,
                                       sheet_layout)
from spectracut_engine.capture.curate import Thresholds, group_key
from spectracut_engine.capture.models import Metrics, TextStats

TH = Thresholds()


def rec(id="a", screen="dash", state="populated", device="laptop", theme="dark", width=3456, height=2234, median=28.0, p10=22.0,
        count=40, contrast=9.0, busy=0, density=0.4, settled=True, errors=(), file=""):
    return CaptureRecord(id=id, screen=screen, state=state, device=device, theme=theme, file=file, sha256="x", width=width,
                         height=height, metrics=Metrics(font_px=TextStats(count=count, min=p10, p10=p10, median=median),
                                                        contrast=TextStats(count=count, min=contrast, p10=contrast, median=contrast),
                                                        busy_count=busy, density=density, settled=settled, errors=list(errors)))


def test_effective_height_is_scale_independent_and_display_size_driven():
    # 14 CSS px text on a 1728 CSS px wide laptop screen shown 900 px wide
    at2x = effective_height(14 * 2, 1728 * 2, 900)
    at1x = effective_height(14 * 1, 1728 * 1, 900)
    assert at2x == pytest.approx(at1x) == pytest.approx(7.29, abs=0.01)
    # same laptop screen at an OG-card width of 600 px: text is 2/3 as tall
    assert effective_height(28, 3456, 600) == pytest.approx(4.86, abs=0.01)
    # phone: 14 CSS px on a 402 wide screen shown 300 px wide in a film
    assert effective_height(14 * 3, 402 * 3, 300) == pytest.approx(10.45, abs=0.01)


def test_legibility_gate_per_usage():
    c = rec(median=28, p10=22)  # 14 / 11 CSS px
    hero = judge(c, [Usage(name="hero_still", display_width=900, device="laptop")], TH)
    assert hero.status == "pass" and hero.per_usage["hero_still"] == pytest.approx(7.29, abs=0.01)
    og = judge(c, [Usage(name="og_card", display_width=600, device="laptop")], TH)
    assert og.status == "fail" and og.reasons[0].startswith("legibility[og_card]")
    # 4px small text fails even if the median is fine
    small = judge(rec(median=40, p10=10), [Usage(name="hero_still", display_width=900)], TH)
    assert small.status == "fail" and "small text" in small.reasons[0]


def test_usage_device_filter():
    phone = rec(device="phone", width=1206, height=2622, median=42, p10=33)
    v = judge(phone, [Usage(name="hero_still", display_width=900, device="laptop"),
                      Usage(name="phone_in_film", display_width=300, device="phone")], TH)
    assert v.status == "pass" and list(v.per_usage) == ["phone_in_film"]


@pytest.mark.parametrize("kw,word", [
    (dict(busy=2), "busy"), (dict(settled=False), "busy"), (dict(count=1), "no-text"), (dict(density=0.01), "empty"),
    (dict(contrast=1.8), "low-contrast"), (dict(errors=["pageerror boom"]), "error")])
def test_rejections(kw, word):
    v = judge(rec(**kw), [Usage(name="hero_still", display_width=900)], TH)
    assert v.status == "fail" and any(r.startswith(word) for r in v.reasons)


def test_busy_state_scores_zero_and_ranks_last():
    good, bad = rec(id="g"), rec(id="b", state="loading", busy=3, density=0.9)
    u = [Usage(name="hero_still", display_width=900)]
    good = good.model_copy(update={"verdict": judge(good, u, TH)})
    bad = bad.model_copy(update={"verdict": judge(bad, u, TH)})
    assert bad.verdict.score == 0 and good.verdict.score > 0
    assert [c.id for c in rank([bad, good])] == ["g", "b"]


def test_ranking_prefers_density_contrast_and_headroom():
    u = [Usage(name="hero_still", display_width=900)]
    cands = [rec(id="sparse", density=0.12), rec(id="rich", density=0.5), rec(id="lowcon", density=0.5, contrast=3.5)]
    cands = [c.model_copy(update={"verdict": judge(c, u, TH)}) for c in cands]
    assert [c.id for c in rank(cands)][0] == "rich"
    assert [c.id for c in rank(cands)][-1] in ("sparse", "lowcon")


def test_curate_picks_best_state_per_group_and_rejects_loading():
    caps = [rec(id="d-pop-dark", state="populated"), rec(id="d-load-dark", state="loading", busy=4),
            rec(id="d-pop-light", theme="light", state="populated", density=0.3), rec(id="d-alt-light", theme="light", state="alt", density=0.55),
            rec(id="s-dark", screen="set", median=20, p10=16)]   # 10 CSS px text: fails hero legibility
    res = curate(ScreenSet(job="t", captures=caps), [Usage(name="hero_still", display_width=900, device="laptop")])
    assert res.picks["dash/dark/laptop"] == "d-pop-dark"
    assert res.picks["dash/light/laptop"] == "d-alt-light"
    assert "d-load-dark" in res.rejected and "s-dark" in res.rejected
    assert res.missing == ["set/dark/laptop"]
    picked = {c.id for c in res.screenset.captures if c.picked}
    assert picked == {"d-pop-dark", "d-alt-light"}


def test_group_key():
    assert group_key(rec(screen="a", theme="t", device="phone")) == "a/t/phone"


def test_sheet_layout_geometry():
    rows = [("dash", "laptop"), ("dash", "phone")]
    lay = sheet_layout(rows, ["dark", "light", "mid"], cell_w=300, row_heights=[200, 400], label_w=100, head_h=30, chip_h=40, pad=10)
    assert lay["size"][0] == 100 + 10 + 3 * (300 + 10)
    assert set(lay["cells"]) == {(r, c) for r in range(2) for c in range(3)}
    x0, y0, w, h = lay["cells"][(0, 0)]["img"]
    assert (x0, y0, w, h) == (110, 40, 300, 200)
    assert lay["cells"][(0, 1)]["img"][0] == 110 + 310          # themes are columns
    assert lay["cells"][(1, 0)]["img"][1] == 40 + 200 + 4 + 40 + 10   # rows stack below prior chip
    assert lay["cells"][(0, 0)]["chip"][1] == y0 + h + 4
    assert lay["size"][1] == lay["cells"][(1, 0)]["chip"][1] + 40 + 10


def test_contact_sheet_renders_png(tmp_path):
    for n, col in (("a.png", (30, 30, 60)), ("b.png", (240, 240, 250))):
        Image.new("RGB", (300, 200), col).save(tmp_path / n)
    caps = [rec(id="a", file="a.png", width=300, height=200), rec(id="b", theme="light", file="b.png", width=300, height=200),
            rec(id="bad", theme="light", state="loading", busy=2, file="b.png", width=300, height=200)]
    ss = ScreenSet(job="t", captures=caps, root=str(tmp_path))
    res = curate(ss, [Usage(name="hero_still", display_width=900, device="laptop")], sheet_path=tmp_path / "sheet.png",
                 manifest_path=tmp_path / "curated.json")
    im = Image.open(res.sheet)
    assert im.width > 600 and im.height > 200
    again = ScreenSet.load(tmp_path / "curated.json")
    assert sum(c.picked for c in again.captures) == len(res.picks)
