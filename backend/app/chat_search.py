"""Literal substring search restricted to live, persistent rooms owned by the caller."""
from sqlalchemy import select,func,or_,and_
from .models import Conversation,Message
from .chat_privacy import rooms,live,serialize

def search(db,wid,uid,q,page):
    q=q.strip()
    match=Message.content.icontains(q,autoescape=True)
    messages=select(Message).where(Message.workspace_id==wid,Message.conversation_id==Conversation.id,match).correlate(Conversation)
    query=rooms().where(Conversation.workspace_id==wid,Conversation.user_id==uid,Conversation.temporary==0,live())
    if q:query=query.where(or_(Conversation.title.icontains(q,autoescape=True),messages.exists()))
    total=db.scalar(select(func.count()).select_from(query.subquery()))
    latest=messages.order_by(Message.created_at.desc(),Message.id.desc()).limit(1)
    mid=latest.with_only_columns(Message.id).scalar_subquery() if q else None
    content=latest.with_only_columns(Message.content).scalar_subquery() if q else None
    query=query.order_by(Conversation.updated_at.desc(),Conversation.id).offset((page-1)*20).limit(20)
    items=[]
    if q:
        for c,message_id,text in db.execute(query.add_columns(mid,content)):
            snippet=None
            if text:
                start=max(0,text.casefold().find(q.casefold())-35)
                snippet=('…' if start else '')+text[start:start+160]+('…' if len(text)>start+160 else '')
            items.append({**serialize(c),'message_id':message_id,'snippet':snippet})
    else:items=[{**serialize(c),'message_id':None,'snippet':None} for c in db.scalars(query)]
    return dict(items=items,total=total,page=page,page_size=20)

def window(db,wid,cid,focus=None):
    base=select(Message).where(Message.workspace_id==wid,Message.conversation_id==cid)
    if not focus:
        return list(reversed(db.scalars(base.order_by(Message.created_at.desc(),Message.id.desc()).limit(500)).all()))
    from fastapi import HTTPException
    target=db.scalar(base.where(Message.id==focus))
    if not target:raise HTTPException(404,'ไม่พบข้อความในห้องนี้')
    before=or_(Message.created_at<target.created_at,and_(Message.created_at==target.created_at,Message.id<target.id))
    after=or_(Message.created_at>target.created_at,and_(Message.created_at==target.created_at,Message.id>target.id))
    previous=list(reversed(db.scalars(base.where(before).order_by(Message.created_at.desc(),Message.id.desc()).limit(50)).all()))
    following=db.scalars(base.where(after).order_by(Message.created_at,Message.id).limit(50)).all()
    return previous+[target]+following

def ui_state(db,wid,cid,user_id):
    from .models import ChatAction,Conversation,Account,now
    from .chat_dialogue import clarification_choices
    c=db.get(Conversation,cid)
    if not c or c.workspace_id!=wid or c.user_id!=user_id:
        return dict(pending_action=None,clarification=None)
    ctx=c.capture_context or {}
    pending_action=None
    action_id=ctx.get('review_action_id')
    if action_id:
        action=db.scalar(select(ChatAction).where(ChatAction.id==action_id,ChatAction.workspace_id==wid,ChatAction.conversation_id==cid,ChatAction.user_id==user_id,ChatAction.status=='pending',ChatAction.expires>now()))
        if action:
            p=action.payload or {}
            ptype=p.get('type')
            account_names={}
            referenced_ids=set()
            if ptype=='transactions':
                for x in p.get('items',[]):
                    tx=x.get('transaction') or {}
                    for k in ('account_id','category_id','other_account_id'):
                        if tx.get(k):referenced_ids.add(tx[k])
            elif ptype not in ('management','inbox_action'):
                tx=p.get('transaction') or {}
                for k in ('account_id','category_id','other_account_id'):
                    if tx.get(k):referenced_ids.add(tx[k])
            if referenced_ids:
                account_names={a.id:a.name for a in db.scalars(select(Account).where(Account.workspace_id==wid,Account.id.in_(referenced_ids))).all()}
            def _serialize_tx_item(tx,summary=''):
                return dict(
                    kind=tx.get('kind','expense'),
                    description=tx.get('description',''),
                    amount_satang=tx.get('amount',0),
                    occurred_on=tx.get('occurred_on',''),
                    summary=summary,
                    account_id=tx.get('account_id'),
                    account_name=account_names.get(tx.get('account_id'),''),
                    category_id=tx.get('category_id'),
                    category_name=account_names.get(tx.get('category_id'),''),
                    other_account_id=tx.get('other_account_id'),
                    other_account_name=account_names.get(tx.get('other_account_id'),''),
                )
            editable=False
            if ptype=='transactions':
                action_type='transactions'
                editable=True
                items=[_serialize_tx_item(x['transaction'],x.get('after','')) for x in p.get('items',[])]
                total=sum(i['amount_satang'] for i in items)
            elif ptype=='management':
                action_type='management'
                items=[dict(kind=s.get('operation','management'),description=s.get('operation',''),amount_satang=s.get('amount') or (s.get('data') or {}).get('amount') or (s.get('data') or {}).get('target') or 0,occurred_on=(s.get('data') or {}).get('occurred_on') or '') for s in p.get('steps',[])]
                total=None
            elif ptype=='inbox_action':
                action_type='inbox_action'
                items=[dict(kind=s.get('action','inbox'),description=(s.get('transaction') or {}).get('description') or s.get('description',''),amount_satang=(s.get('transaction') or {}).get('amount') or s.get('amount') or 0,occurred_on=(s.get('transaction') or {}).get('occurred_on') or '') for s in p.get('steps',[])]
                total=sum(i['amount_satang'] for i in items if i['kind']=='confirm')
            elif p.get('mode')=='reverse':
                action_type='reverse'
                tx=p.get('transaction') or {}
                items=[_serialize_tx_item(tx)]
                total=tx.get('amount',0)
            elif p.get('target'):
                action_type='edit'
                editable=True
                tx=p.get('transaction') or {}
                items=[_serialize_tx_item(tx)]
                total=tx.get('amount',0)
            else:
                action_type='transaction'
                editable=True
                tx=p.get('transaction') or {}
                items=[_serialize_tx_item(tx)]
                total=tx.get('amount',0)
            pending_action=dict(
                id=action.id,
                code=action.code,
                action_type=action_type,
                editable=editable,
                summary=p.get('after',''),
                before=p.get('before'),
                reason=p.get('reason'),
                items=items,
                total_satang=total,
                expires_at=action.expires,
                review_message_id=ctx.get('review_message_id'),
                duplicate_warnings=p.get('duplicate_warnings') or [],
            )
    clarification=None
    followup=ctx.get('ai_followup') or {}
    if followup.get('expires',0)>now() and followup.get('draft'):
        field=followup.get('field','')
        target=followup['draft']
        if field.startswith('transactions.'):
            parts=field.split('.')
            if len(parts)==3 and parts[1].isdigit() and int(parts[1])<len(target.get('transactions') or []):
                target=target['transactions'][int(parts[1])]
                field=parts[2]
        opts=clarification_choices(db,c,target,field)
        if opts:
            clarification=dict(
                field=field,
                choices=[dict(label=a.name,value=a.name) for a in opts[:10]],
                expires_at=followup['expires'],
            )
    return dict(pending_action=pending_action,clarification=clarification)


def page(db,wid,cid,before=None,after=None,user_id=None):
    from fastapi import HTTPException
    if before and after:raise HTTPException(422,'เลือก cursor ได้ครั้งละทิศทางเดียว')
    base=select(Message).where(Message.workspace_id==wid,Message.conversation_id==cid)
    cursor=before or after
    target=db.scalar(base.where(Message.id==cursor)) if cursor else None
    if cursor and not target:raise HTTPException(404,'ไม่พบข้อความในห้องนี้')
    older=lambda m:or_(Message.created_at<m.created_at,and_(Message.created_at==m.created_at,Message.id<m.id))
    newer=lambda m:or_(Message.created_at>m.created_at,and_(Message.created_at==m.created_at,Message.id>m.id))
    query=base.where(older(target)) if before else base.where(newer(target)) if after else base
    rows=db.scalars(query.order_by(Message.created_at,Message.id).limit(50) if after else query.order_by(Message.created_at.desc(),Message.id.desc()).limit(50)).all()
    if not after:rows=list(reversed(rows))
    state=ui_state(db,wid,cid,user_id) if user_id else dict(pending_action=None,clarification=None)
    return {'items':[dict(id=m.id,role=m.role,content=m.content,attachment_id=m.attachment_id,references=m.references) for m in rows],
            'has_older':bool(rows and db.scalar(base.where(older(rows[0])).with_only_columns(Message.id).limit(1))),
            'has_newer':bool(rows and db.scalar(base.where(newer(rows[-1])).with_only_columns(Message.id).limit(1))),
            **state}
