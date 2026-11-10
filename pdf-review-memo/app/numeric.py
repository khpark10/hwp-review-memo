from decimal import Decimal
import re

from .legacy import check_numbers as cn
from .models import ReviewDocument
from .numeric_math import formula_facts, evaluate, check_formulas
from .table_audit import audit_tables

# Replace arithmetic only in the isolated vendored engine, not in the original project.
cn.evaluate = evaluate
cn.check_formulas = check_formulas
PURE_NUMBER = re.compile(r'^\s*([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(?:백만원|천원|만원|원|명|회|개|건|개소|%)?\s*$')
TOTAL = re.compile(r'^(?:합계|총계|소계|계)$')


def number(text):
    match = PURE_NUMBER.fullmatch(text or '')
    return Decimal(match[1].replace(',', '')) if match else None


def candidates(document: ReviewDocument):
    out = formula_facts(document.lines)
    warnings = []
    strict, audit = audit_tables(document)
    document.numeric_audit = audit
    relations = audit['summary']['relations']
    if audit['summary']['tables_partial']:
        warnings.append(f"{audit['summary']['tables_partial']}개 표에 자동 검산 관계를 확정하지 못한 부분이 있습니다. 표별 검사 이력을 확인하세요.")
    out.extend(strict)
    for name, check in [('산출내역', cn.check_breakdown), ('재원계획', cn.check_finance),
                        ('비율·증감률', cn.check_rates), ('표 사이 대조', cn.check_cross_tables)]:
        try:
            for no, fact in check(document.lines):
                line = max(0, min(no-1, len(document.lines)-1))
                out.append({'line': line, 'quote': '', 'fact': f'{name}: {fact}'})
        except Exception:
            warnings.append(f'{name} 자동 검사의 일부 구조를 해석하지 못했습니다. 해당 검사 범위는 미완료입니다.')
    unique = []
    for candidate in out:
        if not any(c['line'] == candidate['line'] and c['fact'] == candidate['fact'] for c in unique):
            candidate['id'] = len(unique)+1
            unique.append(candidate)
    return unique, warnings, relations
