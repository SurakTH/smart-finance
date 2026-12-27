"""Deterministic Decimal calculator for accounting math. Zero DB queries, no eval."""
import ast
from decimal import Decimal, InvalidOperation, Overflow, ROUND_CEILING, ROUND_HALF_UP
import operator
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, ValidationError

MAX_EXPR_LEN = 240
MAX_NODES = 64
MAX_EXPONENT = Decimal('20')
MAX_MAGNITUDE = Decimal('1e15')

BINARY_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


class CalcRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    operation: Literal['evaluate', 'savings_rate', 'percent_change', 'installment', 'goal_projection'] = 'evaluate'
    expression: str | None = Field(default=None, min_length=1, max_length=MAX_EXPR_LEN, description='Arithmetic expression using numbers and + - * / () ** (for operation=evaluate).')
    income: float | None = Field(default=None, allow_inf_nan=False, ge=-1e12, le=1e12, description='Total income in THB (for savings_rate).')
    expense: float | None = Field(default=None, allow_inf_nan=False, ge=-1e12, le=1e12, description='Total expense in THB (for savings_rate).')
    current: float | None = Field(default=None, allow_inf_nan=False, ge=-1e12, le=1e12, description='Current period amount in THB (for percent_change).')
    previous: float | None = Field(default=None, allow_inf_nan=False, ge=-1e12, le=1e12, description='Previous period amount in THB (for percent_change).')
    principal: float | None = Field(default=None, allow_inf_nan=False, gt=0, le=1e12, description='Loan/installment principal in THB (for installment).')
    annual_rate_percent: float | None = Field(default=None, allow_inf_nan=False, ge=0, le=200, description='Annual interest rate in % (for installment).')
    monthly_rate_percent: float | None = Field(default=None, allow_inf_nan=False, ge=0, le=50, description='Monthly interest rate in % (for installment; overrides annual_rate_percent).')
    months: int | None = Field(default=None, ge=1, le=600, strict=True, description='Number of monthly payments (for installment).')
    target: float | None = Field(default=None, allow_inf_nan=False, gt=0, le=1e12, description='Savings target in THB (for goal_projection).')
    saved: float | None = Field(default=0, allow_inf_nan=False, ge=0, le=1e12, description='Current saved amount in THB (for goal_projection).')
    monthly_contribution: float | None = Field(default=None, allow_inf_nan=False, gt=0, le=1e12, description='Planned monthly saving in THB (for goal_projection).')


def tool():
    return {
        'type': 'function',
        'function': {
            'name': 'calculate',
            'description': 'Exact Decimal math helper (no DB access). Use for non-trivial arithmetic, ratios, savings rate, percent change, monthly loan/installment PMT, or savings goal timelines.',
            'parameters': CalcRequest.model_json_schema(),
        },
    }


def _q2(value: Decimal) -> str:
    return str(value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def _safe_decimal(value: Decimal) -> Decimal:
    if not value.is_finite() or abs(value) > MAX_MAGNITUDE:
        raise ValueError('Number magnitude out of supported range')
    return value


def _eval_ast(node, budget: list[int]) -> Decimal:
    budget[0] += 1
    if budget[0] > MAX_NODES:
        raise ValueError('Expression too complex')
    if isinstance(node, ast.Expression):
        return _safe_decimal(_eval_ast(node.body, budget))
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return _safe_decimal(Decimal(str(node.value)))
    if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY_OPS:
        return _safe_decimal(UNARY_OPS[type(node.op)](_eval_ast(node.operand, budget)))
    if isinstance(node, ast.BinOp):
        left = _eval_ast(node.left, budget)
        right = _eval_ast(node.right, budget)
        if isinstance(node.op, ast.Pow):
            if abs(right) > MAX_EXPONENT or right != int(right):
                raise ValueError('Exponent must be an integer between -20 and 20')
            return _safe_decimal(left ** int(right))
        if isinstance(node.op, ast.Div) and right == 0:
            raise ValueError('Division by zero')
        op = BINARY_OPS.get(type(node.op))
        if op is None:
            raise ValueError('Unsupported operator')
        return _safe_decimal(op(left, right))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ('abs', 'min', 'max', 'round'):
        args = [_eval_ast(a, budget) for a in node.args]
        if not args or node.keywords:
            raise ValueError('Invalid function call')
        if node.func.id == 'abs' and len(args) == 1:
            return abs(args[0])
        if node.func.id == 'min':
            return min(args)
        if node.func.id == 'max':
            return max(args)
        if node.func.id == 'round' and len(args) in (1, 2):
            digits = int(args[1]) if len(args) == 2 else 0
            if not -6 <= digits <= 6:
                raise ValueError('Round digits out of range')
            quant = Decimal('1') if digits <= 0 else Decimal('1.' + '0' * digits)
            return args[0].quantize(quant, rounding=ROUND_HALF_UP)
    raise ValueError('Unsupported expression syntax')


def run(raw: str) -> dict:
    try:
        req = CalcRequest.model_validate_json(raw)
        if req.operation == 'evaluate':
            if not req.expression:
                raise ValueError('expression is required')
            cleaned = req.expression.replace(',', '').strip()
            tree = ast.parse(cleaned, mode='eval')
            value = _safe_decimal(_eval_ast(tree, [0]))
            exact_str = format(value.normalize(), 'f')
            if len(exact_str) > 40:
                exact_str = f'{value.normalize():G}'
            return dict(source='calculator', operation='evaluate', expression=req.expression, result=_q2(value), exact=exact_str)
        if req.operation == 'savings_rate':
            if req.income is None or req.expense is None:
                raise ValueError('income and expense are required')
            inc = Decimal(str(req.income))
            exp = Decimal(str(req.expense))
            net = inc - exp
            rate = None if inc <= 0 else (net * Decimal('100') / inc)
            return dict(source='calculator', operation='savings_rate', income=_q2(inc), expense=_q2(exp), net_savings=_q2(net), savings_rate_percent=_q2(rate) if rate is not None else None)
        if req.operation == 'percent_change':
            if req.current is None or req.previous is None:
                raise ValueError('current and previous are required')
            cur = Decimal(str(req.current))
            prev = Decimal(str(req.previous))
            delta = cur - prev
            pct = None if prev == 0 else (delta * Decimal('100') / abs(prev))
            return dict(source='calculator', operation='percent_change', delta=_q2(delta), change_percent=_q2(pct) if pct is not None else None)
        if req.operation == 'installment':
            if req.principal is None or req.months is None:
                raise ValueError('principal and months are required')
            p = Decimal(str(req.principal))
            n = req.months
            if req.monthly_rate_percent is not None:
                r = Decimal(str(req.monthly_rate_percent)) / Decimal('100')
            else:
                r = Decimal(str(req.annual_rate_percent or 0)) / Decimal('100') / Decimal('12')
            if r == 0:
                pmt = p / Decimal(n)
            else:
                factor = (Decimal('1') + r) ** n
                pmt = p * (r * factor) / (factor - Decimal('1'))
            total = pmt * Decimal(n)
            interest = total - p
            return dict(
                source='calculator',
                operation='installment',
                principal=_q2(p),
                months=n,
                monthly_rate_percent=_q2(r * Decimal('100')),
                monthly_payment=_q2(pmt),
                total_payment=_q2(total),
                total_interest=_q2(interest),
            )
        if req.operation == 'goal_projection':
            if req.target is None or req.monthly_contribution is None:
                raise ValueError('target and monthly_contribution are required')
            target = Decimal(str(req.target))
            saved = Decimal(str(req.saved or 0))
            monthly = Decimal(str(req.monthly_contribution))
            remaining = max(Decimal('0'), target - saved)
            exact_months = Decimal('0') if remaining == 0 else (remaining / monthly)
            ceil_months = 0 if remaining == 0 else int(exact_months.to_integral_value(rounding=ROUND_CEILING))
            return dict(
                source='calculator',
                operation='goal_projection',
                target=_q2(target),
                saved=_q2(saved),
                remaining=_q2(remaining),
                monthly_contribution=_q2(monthly),
                months_needed=ceil_months,
                exact_months=_q2(exact_months),
            )
        raise ValueError('Unsupported operation')
    except (ValidationError, ValueError, InvalidOperation, Overflow, SyntaxError, ZeroDivisionError) as exc:
        from .tool_arguments import issues
        return dict(
            error='invalid_calculation',
            issues=issues(exc) if isinstance(exc, ValidationError) else [],
            message='คำนวณไม่ได้ กรุณาตรวจตัวเลขหรือสูตรให้ถูกต้องแล้วลองอีกครั้ง',
        )
