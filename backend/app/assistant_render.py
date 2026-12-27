"""Typed SQL-backed formatting helpers."""


def money(value):
    return ('-' if value < 0 else '') + f'{abs(value) // 100:,}.{abs(value) % 100:02d}'


def clean(value):
    from .assistant_evidence import clean as _clean
    return _clean(value)


def transaction_line(item, number):
    names = ' → '.join(clean(a['name']) for a in item.get('accounts', []))
    return (
        f"{number}. {clean(item['occurred_on'])} · {clean(item['description'])} · {money(item['amount'])} บาท"
        + (' · ' + names if names else '')
    )
