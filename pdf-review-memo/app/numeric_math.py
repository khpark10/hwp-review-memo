"""Bounded decimal arithmetic, without eval and with explicit invalid equations."""
import ast
from decimal import Decimal, InvalidOperation
import re

SCALE = {'원': Decimal(1), '천원': Decimal(1000), '만원': Decimal(10000),
         '백만원': Decimal(1000000), '백만': Decimal(1000000)}
UNIT = r'백만원|백만|천원|만원|원|%'
NUMBER = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
TERM = re.compile(rf'({NUMBER})\s*({UNIT})?')
FORMULA = re.compile(rf'(?<![\d.])(?P<lhs>-?\d[\d,.\s()+×xX*÷/%\-천원백만]*?)\s*(?P<eq>=|≒)\s*(?P<rhs>{NUMBER})\s*(?P<unit>{UNIT})?')


def decimal_eval(expression: str) -> Decimal:
    if len(expression) > 200:
        raise ValueError('산식 길이 제한')
    tree = ast.parse(expression, mode='eval')
    if sum(1 for _ in ast.walk(tree)) > 80:
        raise ValueError('산식 복잡도 제한')

    def walk(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return Decimal(ast.get_source_segment(expression, node))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = walk(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            a, b = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Add): return a+b
            if isinstance(node.op, ast.Sub): return a-b
            if isinstance(node.op, ast.Mult): return a*b
            if not b: raise ZeroDivisionError('0으로 나눌 수 없습니다.')
            return a/b
        raise ValueError('지원하지 않는 연산')
    result = walk(tree.body)
    if not result.is_finite() or abs(result) > Decimal('1e25'):
        raise ValueError('계산 범위 제한')
    return result


def evaluate_decimal(lhs):
    money = None
    def replace(match):
        nonlocal money
        value = Decimal(match[1].replace(',', ''))
        unit = match[2]
        if unit == '%': value /= 100
        elif unit in SCALE:
            if money is not None:
                raise ValueError('금액 단위가 여러 번 등장한 산식')
            money = unit
        return str(value)
    expression = TERM.sub(replace, lhs).replace('×', '*').replace('x', '*').replace('X', '*').replace('÷', '/')
    return decimal_eval(expression.strip()), money


def evaluate(lhs):
    value,money=evaluate_decimal(lhs)
    return float(value),money


def formula_facts(lines):
    result = []
    for line_no, line in enumerate(lines):
        for match in FORMULA.finditer(line):
            lhs, rhs = match['lhs'].strip(), Decimal(match['rhs'].replace(',', ''))
            if not re.search(r'[×xX*÷/+\-]', lhs.lstrip('-')):
                continue
            try:
                value, money = evaluate_decimal(lhs)
                unit = match['unit'] or money or ''
                if money and match['unit'] in SCALE:
                    value *= SCALE[money]/SCALE[match['unit']]
                elif unit == '%' and not money:
                    # 산식의 좌변은 비율(0.31)로 계산되지만 문서의 우변은 백분율(31.1)로 적힌다.
                    value *= 100
                precision = len(match['rhs'].split('.')[1]) if '.' in match['rhs'] else 0
                tolerance = Decimal('0.5')*(Decimal(10)**(-precision))
                if abs(value-rhs) <= tolerance:
                    continue
                fact = f"산식 '{match[0].strip()}'의 계산값은 {value:,.{max(precision, 2)}f}{unit}이며, 문서에는 {rhs:,}{unit}으로 적혀 있습니다."
                if match['eq']=='≒': fact+=' 근삿값 표기이므로 허용 오차의 근거를 확인해 주세요.'
                result.append({'line': line_no, 'quote': match[0].strip(), 'fact': fact,
                               'calculated': str(value), 'reported': str(rhs), 'invalid': False,
                               'decision_required':False,'verification':'program_verified'})
            except ZeroDivisionError:
                result.append({'line': line_no, 'quote': match[0].strip(),
                               'fact': '산식에 0으로 나누는 연산이 있어 계산할 수 없습니다.', 'invalid': True,
                               'decision_required':False,'verification':'program_verified'})
            except (ValueError, SyntaxError, InvalidOperation):
                result.append({'line': line_no, 'quote': match[0].strip(),
                               'fact': '지원하는 산식 문법으로 해석하지 못했습니다. 원문 산식을 확인해 주세요.', 'invalid': True,
                               'decision_required':False,'verification':'needs_confirmation'})
    return result


def check_formulas(lines, tol=0):
    return [(f['line']+1, f['quote'], float(f['calculated']), float(f['reported']), '')
            for f in formula_facts(lines) if not f['invalid']]
