# -*- coding: utf-8 -*-
"""extract.py — 검토 재료 만들기.

  1) .hwp  -> .hwpx 변환 (한글 COM)
  2) 문단 모델(model.txt / model.json) 생성
  3) 삽입된 그림 원본 추출(images/)
  4) 한글 인쇄 이미지로 페이지 PNG 렌더(pages/)

사용:
  python extract.py "문서.hwp" -o _work
"""
import argparse
import io
import json
import os
import re
import shutil
import sys
import time
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hwp_core
import hwpx_doc


# ── 1) HWP → HWPX ──────────────────────────────────────────────────────────
def ensure_hwpx(src, outdir):
    """확장자가 .hwp면 .hwpx로 변환해 경로를 돌려준다."""
    with open(src, "rb") as f:
        head = f.read(4)
    if src.lower().endswith(".hwpx") and head[:2] == b"PK":
        return src
    stem = os.path.splitext(os.path.basename(src))[0]
    dst = os.path.join(outdir, stem + ".hwpx")
    if os.path.exists(dst):
        return dst
    if src.lower().endswith(".hwpx"):
        # 확장자만 .hwpx이고 내용은 옛 HWP(OLE, D0CF11E0)인 파일은 .hwp 사본으로 변환한다
        os.makedirs(outdir, exist_ok=True)
        copy = os.path.join(outdir, stem + ".hwp")
        shutil.copyfile(src, copy)
        src = copy
    # 변환(SaveAs) 시에도 파일 접근 확인창이 뜨므로 워커를 걸어 둔다
    worker = hwp_core._DialogWorker().start()
    hwp = None
    try:
        hwp, ok = hwp_core.open_hwp(src, "HWP", own_worker=False)
        if not ok:
            raise RuntimeError(f"한글에서 파일을 열지 못했습니다: {src}")
        hwp.SaveAs(dst, "HWPX", "")
    finally:
        if hwp is not None:
            hwp_core.close_hwp(hwp)
        time.sleep(0.3)
        worker.stop()
    time.sleep(0.3)
    return dst


# ── 2) 문단 모델 ───────────────────────────────────────────────────────────
def write_model(hwpx, outdir):
    paras = hwpx_doc.build_paragraph_model(hwpx)
    with open(os.path.join(outdir, "model.json"), "w", encoding="utf-8") as f:
        json.dump(paras, f, ensure_ascii=False, indent=1)
    lines = []
    for p in paras:
        ind = "   " * p["depth"]
        lines.append(f"[{p['idx']:03d}]{ind}<{p['style']}> {p['text']}")
        for o in p["objects"]:
            desc = f"rows={o.get('rows')}" if o["kind"] == "tbl" else "bin"
            lines.append(f"        * {o['kind']} {desc} caption={o.get('caption')}")
    with open(os.path.join(outdir, "model.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return paras


# ── 3) 그림 추출 ───────────────────────────────────────────────────────────
def extract_images(hwpx, outdir):
    imgdir = os.path.join(outdir, "images")
    os.makedirs(imgdir, exist_ok=True)
    n = 0
    z = zipfile.ZipFile(hwpx)
    for name in z.namelist():
        if name.startswith("BinData/"):
            data = z.read(name)
            with open(os.path.join(imgdir, os.path.basename(name)), "wb") as f:
                f.write(data)
            n += 1
    return n


# ── 4) 페이지 렌더 (한글 인쇄 이미지) ─────────────────────────────────────
def _wait_render_done(pagedir, settle=0.8, timeout=180):
    """한글이 페이지 PNG를 모두 쓸 때까지 기다린다.

    PrintToImage는 호출 즉시 반환하고 저장은 백그라운드로 진행되므로,
    파일 수와 총 크기가 settle 초 동안 변하지 않으면 끝난 것으로 본다.
    """
    deadline = time.time() + timeout
    prev, since = None, time.time()
    while time.time() < deadline:
        files = [f for f in os.listdir(pagedir) if f.endswith(".png")]
        try:
            sig = (len(files),
                   sum(os.path.getsize(os.path.join(pagedir, f)) for f in files))
        except OSError:
            time.sleep(0.2)
            continue
        if sig != prev:
            prev, since = sig, time.time()
        elif time.time() - since >= settle:
            return files
        time.sleep(0.2)
    return [f for f in os.listdir(pagedir) if f.endswith(".png")]


def render_pages(hwpx, outdir, pages=None, dpi_resolution=150, max_pages=None,
                 force=False):
    """HPrintToImage로 페이지 이미지를 만든다.

    한글의 PrintToImage는 Range를 지정해도 **문서 전체를 한 번에** 인쇄하고
    '{지정이름}{쪽번호}.png' 로 저장한다. 따라서 인쇄 호출은 딱 1회만 하고,
    쪽 선택은 생성된 파일을 골라 쓰는 방식으로 처리한다.
    (예전 구현은 쪽마다 호출해서 135쪽 문서를 80번 인쇄했다.)

    주의: 확장자와 무관하게 내용은 BMP다.
    """
    from PIL import Image

    pagedir = os.path.join(outdir, "pages")
    os.makedirs(pagedir, exist_ok=True)

    # 필요한 쪽이 이미 다 있으면 다시 인쇄하지 않는다
    if not force:
        have = {int(m.group(1))
                for m in (re.match(r"p(\d+)\.png$", f)
                          for f in os.listdir(pagedir)) if m}
        need = set(pages) if pages else None
        if need is not None:
            if need and need <= have:
                print(f"      (기존 페이지 이미지 재사용 {len(need)}쪽, 다시 인쇄하지 않음)")
                return len(need)
        elif have:
            print(f"      (기존 페이지 이미지 {len(have)}쪽 재사용, 다시 인쇄하지 않음)")
            return len(have)

    for f in os.listdir(pagedir):
        if f.endswith(".png"):
            os.remove(os.path.join(pagedir, f))

    hwp, ok = hwp_core.open_hwp(hwpx, "HWPX", visible=True)
    if not ok:
        hwp_core.close_hwp(hwp)
        return 0
    written = 0
    try:
        ps = hwp.HParameterSet.HPrintToImage
        hwp.HAction.GetDefault("PrintToImage", ps.HSet)   # 반드시 먼저
        ps.filename = os.path.join(pagedir, "render") + ".png"
        ps.Format = 1
        ps.resolution = dpi_resolution
        ps.Range = 0                                  # 0 = 전체
        hwp.HAction.Execute("PrintToImage", ps.HSet)  # ← 인쇄는 1회만
        _wait_render_done(pagedir)
    finally:
        hwp_core.close_hwp(hwp)

    # '{base}{쪽}.png' 로 저장된 결과를 pNNN.png 로 정규화
    want = set(pages) if pages else None
    produced = sorted(f for f in os.listdir(pagedir)
                      if f.startswith("render") and f.endswith(".png"))
    for f in produced:
        m = re.search(r"(\d+)\.png$", f)
        if not m:
            continue
        pg = int(m.group(1))
        keep = (want is None or pg in want) and (max_pages is None or pg <= max_pages)
        if not keep:
            os.remove(os.path.join(pagedir, f))
            continue
        try:
            im = Image.open(os.path.join(pagedir, f))
            im.save(os.path.join(pagedir, f"p{pg:03d}.png"), "PNG")
            os.remove(os.path.join(pagedir, f))
            written += 1
        except Exception:
            pass
    return written


def main():
    ap = argparse.ArgumentParser(description="HWP/HWPX 검토 재료 추출")
    ap.add_argument("source", help="문서 경로(.hwp 또는 .hwpx)")
    ap.add_argument("-o", "--outdir", default="_review", help="출력 폴더")
    ap.add_argument("--no-render", action="store_true", help="페이지 이미지 생략")
    ap.add_argument("--pages", default="", help="렌더할 쪽 (예: 1-5,8)")
    ap.add_argument("--force-render", action="store_true",
                    help="이미 만든 페이지 이미지가 있어도 다시 인쇄")
    args = ap.parse_args()

    os.makedirs(args.outdir, exist_ok=True)
    src = os.path.abspath(args.source)
    if not os.path.exists(src):
        raise SystemExit(f"파일 없음: {src}")

    print(f"[1/4] HWPX 준비: {os.path.basename(src)}")
    hwpx = ensure_hwpx(src, args.outdir)
    hwpx_doc.check_review_scope(hwpx)
    print(f"      -> {hwpx}")

    print("[2/4] 문단 모델 생성")
    paras = write_model(hwpx, args.outdir)
    print(f"      -> model.txt / model.json ({len(paras)}개 문단)")

    # BOM을 붙여 Windows PowerShell 5.1의 Get-Content도 기본값으로 한글을 바르게 읽게 한다
    with open(os.path.join(args.outdir, "full.txt"), "w", encoding="utf-8-sig") as f:
        f.write(hwpx_doc.dump_with_tables(hwpx))
    print("      -> full.txt (표 셀 포함 덤프 — 수치 검토는 이 파일로)")

    print("[3/4] 그림 추출")
    n = extract_images(hwpx, args.outdir)
    print(f"      -> images/ {n}개")

    if args.no_render:
        print("[4/4] 페이지 렌더 생략")
    else:
        pages = None
        if args.pages:
            pages = []
            for part in args.pages.split(","):
                if "-" in part:
                    a, b = part.split("-")
                    pages += list(range(int(a), int(b) + 1))
                else:
                    pages.append(int(part))
        print("[4/4] 페이지 렌더 (한글 인쇄 이미지, 인쇄는 1회)")
        n = render_pages(hwpx, args.outdir, pages=pages,
                         force=args.force_render)
        print(f"      -> pages/ {n}쪽")

    stats = hwpx_doc.document_stats(hwpx)
    print("\n문서 통계:", stats)
    print("\n다음 단계: model.txt 와 pages/ 를 읽고 memos.json 을 작성한 뒤")
    print(f"  python run_review.py \"{os.path.basename(hwpx)}\" memos.json --apply")


if __name__ == "__main__":
    main()
