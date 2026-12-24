"""Evidence links and verified summary badges assembled from scoped backend reads, never model URLs."""


def collect(job, result):
    source = result.get('source')
    if source not in ('ledger_backend', 'workspace_backend', 'statement_backend'):
        return
    refs = list(getattr(job, '_finance_refs', []))
    if source == 'ledger_backend':
        filters = {k: result[k] for k in ('start', 'end', 'month', 'account_id', 'category_id', 'kind', 'q') if result.get(k)}
        if 'income' in result:
            refs.append(dict(type='summary', label='ยอดจริงจากบัญชี', income=result['income'], expense=result['expense'], filters=filters))
        for row in result.get('categories', [])[:8]:
            category = row.get('id') or row.get('category_id')
            if category:
                refs.append(dict(type='category', label=row['name'], amount=row['amount'], filters={**filters, 'category_id': category, 'kind': 'expense'}))
        for item in result.get('items', [])[:10]:
            if item.get('id') and item.get('occurred_on') is not None:
                refs.append(dict(type='entry', label=item['description'], amount=item['amount'], date=item['occurred_on'], filters={**filters, 'entry_id': item['id']}))
    elif source == 'workspace_backend':
        for group in result.get('results', []):
            res = group.get('resource')
            if res == 'balances' and group.get('summary'):
                s = group['summary']
                refs.append(dict(type='balance', label='ยอดคงเหลือบัญชี', amount=s.get('net_satang'), filters={}))
            elif res == 'budgets':
                refs.append(dict(type='budget', label='งบประมาณรายเดือน', filters={}))
            elif res == 'goals':
                refs.append(dict(type='goal', label='เป้าหมายการออม', filters={}))
            elif res == 'recurring':
                refs.append(dict(type='recurring', label='รายการประจำ', filters={}))
            elif res == 'inbox_proposals':
                refs.append(dict(type='inbox', label='AI Inbox', filters={}))
            elif res == 'statement_imports':
                refs.append(dict(type='statement', label='นำเข้า Statement', filters={}))
    unique = {str((r['type'], r.get('filters', {}), r.get('label', ''))): r for r in refs}
    job._finance_refs = list(unique.values())[-24:]
