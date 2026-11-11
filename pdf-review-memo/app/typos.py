"""자주 틀리는 한글 표기를 규칙으로 찾는다(LLM 호출 없음).

오탐을 막기 위해 문맥과 상관없이 항상 틀린 표기만 둔다. 예를 들어 '바램'(색이 바램),
'결제/결재', '-지 않되'(연결 어미)처럼 뜻에 따라 맞을 수 있는 말은 넣지 않는다.
"""
import re

from .legacy.rules import finding

END = r'(?=[\s.,)]|$)'
# (틀린 표기 정규식, 바른 표기, 덧붙일 설명)
COMMON = [
    (r'됬', '됐', "'되었'의 준말은 '됐'입니다."),
    (r'몇일', '며칠', None),
    (r'역활', '역할', None),
    (r'금새(?!우)', '금세', "'금시에'의 준말은 '금세'입니다."),
    (r'희안', '희한', None),
    (r'오랫만', '오랜만', None),
    (r'(?<![가-힣])왠만', '웬만', None),
    (r'(?<![가-힣])왠일', '웬일', None),
    (r'(?<![가-힣])웬지', '왠지', None),
    (r'않돼', '안 돼', None),
    (r'(?<=[할줄갈볼올될])께(?=요|[\s.,]|$)', '게', "'-ㄹ게'로 씁니다."),
    (r'어의없', '어이없', None),
    (r'일일히', '일일이', None),
    (r'깨끗히', '깨끗이', None),
    (r'틈틈히', '틈틈이', None),
    (r'번번히', '번번이', None),
    (r'곰곰히', '곰곰이', None),
    (r'꼼꼼이', '꼼꼼히', None),
    (r'내노라', '내로라', None),
    (r'널부러', '널브러', None),
    (r'닥달', '닦달', None),
    (r'애시당초', '애당초', None),
    (r'절대절명', '절체절명', None),
    (r'(?<=[있없였었했겠])슴'+END, '음', "명사형 어미는 '-음'으로 씁니다(예: 있음, 하였음)."),
    (r'(?<=[가-힣])되서'+END, '돼서', "'되어서'의 준말은 '돼서'입니다."),
    (r'되요'+END, '돼요', "'되어요'의 준말은 '돼요'입니다."),
]
PATTERNS = [(re.compile(pattern), right, why) for pattern, right, why in COMMON]
SOURCE = '규칙:자주 틀리는 표기'


def common_typos(lines, skip=()):
    out = []
    for i, line in enumerate(lines):
        if i in skip: continue
        for pattern, right, why in PATTERNS:
            for match in pattern.finditer(line):
                wrong = match.group(0)
                text = f"'{wrong}'을(를) '{right}'(으)로 고쳐 주세요." + (f' {why}' if why else '')
                quote = line[max(0, match.start() - 6):match.end() + 6].strip() or wrong
                out.append(finding(SOURCE, '문장', i, text, quote=quote))
    return out
