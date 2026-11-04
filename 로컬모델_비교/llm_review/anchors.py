# -*- coding: utf-8 -*-
"""메모 위치(앵커)를 프로그램이 정한다. LLM은 '문제 문구'만 짚고, 유일한 앵커 만들기는 여기서 한다.

규칙(스킬과 같음): 한 문단 안, 탭·고정폭 빈칸·강제 줄바꿈(\x00)을 건너지 않음, 문서 전체에서 1회.
"""
import re

# full.txt의 표 구분·제어문자 표시
SEP = re.compile(r"\s*(?:\||⏎|⇥|↵|⍽|│|¤|┌|└|▦)\s*")
# 줄머리 기호와 '1. 사 업 명' 같은 번호만 뗀다('2027. 1.' 같은 날짜는 남긴다)
LEAD = re.compile(r"^(?:[·∙•⦁○□◦▶※\-–]|o(?=\s)|\d{1,2}\.(?=\s+[가-힣]))\s*")


def clean(seg):
    seg = seg.strip()
    for _ in range(3):
        seg = LEAD.sub("", seg).strip()
    return seg


def squash(s):
    """공백·제어문자 표시를 모두 뺀 글자만(문단과 full.txt 줄을 비교할 때 쓴다)."""
    return re.sub(r"[\s\x00⇥↵⍽¤⏎|│▦]+", "", s)


class Anchors:
    def __init__(self, paras, max_len=60):
        self.paras = paras
        self.max_len = max_len
        # 문단 경계(\x01)로 이어 붙인 한 문자열: 큰 문서에서도 str.count 한 번으로 센다
        self._all = "\x01".join(paras)

    def count(self, s):
        if not s or "\x01" in s or "\x00" in s:
            return 0
        return self._all.count(s)

    def _hits(self, seg, limit=50):
        if self.count(seg) == 0:
            return []
        out = []
        for i, p in enumerate(self.paras):
            if seg in p:
                out.extend((i, m.start()) for m in re.finditer(re.escape(seg), p))
                if len(out) >= limit:
                    break
        return out

    def build(self, quote, hint=None, min_len=4):
        """quote(문제 문구)를 포함하는 유일한 앵커. hint(그 줄의 전체 글)가 있으면 같은 줄의 문단을 고른다."""
        segs = [clean(s) for s in SEP.split(quote or "")]
        segs = sorted((s for s in segs if len(s) >= min_len), key=len, reverse=True)
        hint_sq = squash(hint) if hint else None
        for seg in segs:
            hits = self._hits(seg)
            if not hits:
                continue
            if len(hits) > 1 and hint_sq:
                near = [h for h in hits if squash(self.paras[h[0]]) and squash(self.paras[h[0]]) in hint_sq]
                hits = near or hits
            pi, pos = hits[0]
            a = self._grow(pi, pos, len(seg))
            if a:
                return a
        return None

    def _grow(self, pi, pos, n):
        p = self.paras[pi]
        a, b = pos, pos + n
        while True:
            s = p[a:b]
            st = s.strip()
            if len(st) >= 4 and self.count(st) == 1:
                return st
            if b - a >= self.max_len:
                return None
            if b < len(p) and p[b] != "\x00":
                b += 1
            elif a > 0 and p[a - 1] != "\x00":
                a -= 1
            else:
                return None

    def near_title(self, lines, idx, pattern, back=60):
        """idx 위쪽에서 pattern(예: 산출내역서 제목)에 맞는 줄을 찾아 그 줄에 앵커를 만든다."""
        for k in range(idx, max(-1, idx - back), -1):
            if re.search(pattern, lines[k]):
                a = self.build(lines[k], hint=lines[k])
                if a:
                    return a, k
        return None, None

    def near_line(self, lines, idx, back=12):
        """그 줄(없으면 바로 앞 줄들)에서 유일한 앵커를 찾는다. (앵커, 실제 줄번호)"""
        for k in range(idx, max(-1, idx - back), -1):
            line = lines[k]
            for seg in sorted(SEP.split(line), key=len, reverse=True):
                seg = clean(seg)
                if len(seg) < 4:
                    continue
                a = self.build(seg, hint=line)
                if a:
                    return a, k
        return None, None
