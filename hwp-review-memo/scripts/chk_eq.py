# -*- coding: utf-8 -*-
"""지정 HWPX의 인라인 수식과 주변 문장을 읽기 전용으로 출력한다."""
import argparse
import re
import zipfile

from lxml import etree

from hwpx_doc import P


def main():
    ap = argparse.ArgumentParser(description="HWPX 수식 개체와 주변 텍스트 확인")
    ap.add_argument("source", help="추출 단계에서 준비한 .hwpx 파일")
    ap.add_argument("--contains", default="", help="본문/수식에서 찾을 문구(생략하면 전체 수식)")
    args = ap.parse_args()
    found = 0
    with zipfile.ZipFile(args.source) as z:
        sections = sorted((n for n in z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)),
                          key=lambda n: int(re.search(r"section(\d+)", n).group(1)))
        for name in sections:
            root = etree.fromstring(z.read(name))
            for i, p in enumerate(root.iter(P + "p")):
                parts, eq_count = [], 0
                for node in p.iter():
                    owner = next(node.iterancestors(P + "p"), None)
                    if owner is not p:
                        continue
                    if node.tag == P + "t":
                        parts.append(node.text or "")
                    elif node.tag == P + "equation":
                        script = "".join(s.text or "" for s in node.iter(P + "script"))
                        parts.append(f"⟪EQ:{script}⟫")
                        eq_count += 1
                text = "".join(parts)
                if eq_count and args.contains in text:
                    print(f"{name} 문단순번={i} (model.txt 번호와 다를 수 있음) {text}")
                    found += 1
    if not found:
        print("조건에 맞는 수식 개체 없음. 글자 위첨자는 dump_para.py로 확인하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
