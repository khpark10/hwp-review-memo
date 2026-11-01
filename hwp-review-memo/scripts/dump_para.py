# -*- coding: utf-8 -*-
"""지정 문구가 있는 문단의 run/글자 모양을 읽기 전용으로 확인한다."""
import argparse
import re
import zipfile

from lxml import etree

from hwpx_doc import H, P


def main():
    ap = argparse.ArgumentParser(description="HWPX 문단의 위첨자·아래첨자·수식 구조 확인")
    ap.add_argument("source", help="추출 단계에서 준비한 .hwpx 파일")
    ap.add_argument("--contains", required=True, help="찾을 본문 문구")
    args = ap.parse_args()
    found = 0
    with zipfile.ZipFile(args.source) as z:
        hdr = etree.fromstring(z.read("Contents/header.xml"))
        char_pr = {e.get("id"): e for e in hdr.iter(H + "charPr")}
        sections = sorted((n for n in z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)),
                          key=lambda n: int(re.search(r"section(\d+)", n).group(1)))
        for name in sections:
            root = etree.fromstring(z.read(name))
            for i, p in enumerate(root.iter(P + "p")):
                runs = p.findall(P + "run")
                text = "".join(t.text or "" for run in runs for t in run.findall(P + "t"))
                if args.contains not in text:
                    continue
                found += 1
                print(f"{name} 문단순번={i} (model.txt 번호와 다를 수 있음) {text!r}")
                for run in runs:
                    ref = run.get("charPrIDRef")
                    print(f"  run charPr={ref}")
                    if ref in char_pr:
                        print("    " + etree.tostring(char_pr[ref], encoding="unicode", with_tail=False))
                    for child in run:
                        kind = etree.QName(child).localname
                        if kind == "t":
                            print(f"    text={child.text!r}")
                        else:
                            print(f"    <{kind}>")
                            for eq in child.iter(P + "equation"):
                                print("      수식=" + "".join(s.text or "" for s in eq.iter(P + "script")))
    if not found:
        print("일치 문단 없음. 추출 텍스트의 연속된 문구로 다시 확인하세요.")
    return 0 if found else 1


if __name__ == "__main__":
    raise SystemExit(main())
