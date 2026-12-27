"""Trusted text-command boundary. Models/OCR never invoke confirm or ledger writes.

Drafts use exact account names and explicit fields. Only a fresh authenticated
user confirmation of the reviewed draft can execute a frozen draft.
All callers hold the workspace lock, including concurrent/replayed confirmations.
"""
import re
import secrets
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import uuid4
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from .models import Account, ChatAction, Message, Proposal, Job, now
from .schemas import TransactionInput, CorrectionInput
from .ledger import post, get_scoped
from .corrections import detail, revise
from .reporting import today

KINDS={'บันทึกรายจ่าย':'expense','บันทึกรายรับ':'income','โอนเงิน':'transfer','จ่ายบัตร':'card_payment'}
HELP='บอกฉันแบบคุยกันได้เลยค่ะ เช่น “ซื้อกาแฟ 75 จากเงินสด” หรือ “เงินเดือนเข้า 30,000” ถ้าขาดข้อมูล ฉันจะถามเพิ่ม แล้วทวนให้ตรวจอีกครั้งก่อนบันทึก'



def amount(text):
    if not re.fullmatch(r'(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?(?:\s*บาท)?',text):
        raise ValueError('จำนวนต้องเป็นบาท มากกว่า 0 และมีทศนิยมไม่เกิน 2 ตำแหน่ง')
    try: value=int(Decimal(re.sub(r'\s*บาท$','',text).replace(',',''))*100)
    except InvalidOperation: raise ValueError('จำนวนเงินไม่ถูกต้อง')
    if not 0<value<=100_000_000_000: raise ValueError('จำนวนเงินเกินขอบเขตที่รองรับ')
    return value


def named(db,wid,name,kinds):
    # Names are not unique in the database. Never guess among duplicate names.
    rows=db.scalars(select(Account).where(Account.workspace_id==wid,Account.kind.in_(kinds))).all()
    found=[a for a in rows if a.name.casefold()==name.casefold()]
    if len(found)!=1: raise ValueError('ไม่พบชื่อบัญชี/หมวดที่ตรงเพียงรายการเดียว กรุณาตรวจชื่อ: '+name)
    return found[0].id


def summary(db,wid,tx):
    names={}
    for field in ('account_id','other_account_id','category_id'):
        if tx.get(field): names[field]=get_scoped(db,Account,wid,tx[field]).name
    label={'opening':'ยอดยกมา','income':'รายรับ','expense':'รายจ่าย','transfer':'โอนเงิน','card_payment':'จ่ายบัตร'}[tx['kind']]
    text=f"{label} · {tx['description']}\nจำนวน: ฿{Decimal(tx['amount'])/100:,.2f}\nวันที่: {tx['occurred_on']}\nบัญชี: {names['account_id']}"
    if names.get('other_account_id'): text+='\nปลายทาง: '+names['other_account_id']
    if names.get('category_id'): text+='\nหมวด: '+names['category_id']
    return text


def parse(db,wid,text):
    lines=[line.strip() for line in text.strip().splitlines() if line.strip()]
    first=lines[0]
    target=None; before=None
    edit=re.fullmatch(r'แก้รายการ\s+([0-9a-fA-F-]{36})(?:\s+เป็น\s+(.+?)(?:\s*บาท)?)?',first)
    fields={}
    if edit:
        target=edit[1]; before=detail(db,wid,target)
        if before['status']!='active': raise ValueError('รายการนี้ถูกแก้ไขหรือยกเลิกแล้ว กรุณาเปิดรายการล่าสุด')
        if before['kind'] not in KINDS.values(): raise ValueError('แก้ยอดตั้งต้นได้ที่หน้ารายการ')
        tx={k:before[k] for k in ('kind','description','amount','occurred_on')}
        tx['account_id']=before['accounts'][0]['id']
        tx['category_id']=before['category']['id'] if before['category'] else None
        tx['other_account_id']=before['accounts'][1]['id'] if len(before['accounts'])>1 else None
        if edit[2]: fields['จำนวน']=edit[2]
    else:
        # Convenient one-line form; each label must appear in this order.
        quick=re.fullmatch(r'(บันทึกรายจ่าย|บันทึกรายรับ)\s+(.+?)\s+([0-9,.]+)\s*บาท\s+บัญชี\s+(.+?)\s+หมวด\s+(.+?)(?:\s+วันที่\s+(\d{4}-\d{2}-\d{2}))?',first)
        if quick:
            fields=dict(zip(('รายละเอียด','จำนวน','บัญชี','หมวด'),quick.group(2,3,4,5)))
            if quick[6]: fields['วันที่']=quick[6]
            first=quick[1]
        if first not in KINDS: raise ValueError(HELP)
        tx={'kind':KINDS[first],'occurred_on':today().isoformat(),'other_account_id':None,'category_id':None}
    for line in lines[1:]:
        pair=re.fullmatch(r'(รายละเอียด|จำนวน|บัญชี|หมวด|ปลายทาง|วันที่|เหตุผล)\s*[:：]\s*(.+)',line)
        if not pair or pair[1] in fields: raise ValueError('รูปแบบไม่ถูกต้องหรือมีช่องข้อมูลซ้ำ\n'+HELP)
        fields[pair[1]]=pair[2].strip()
    if not fields: raise ValueError('กรุณาระบุข้อมูลที่จะเปลี่ยน เช่น จำนวน: 95')
    if not target and not {'รายละเอียด','จำนวน','บัญชี'}<=fields.keys(): raise ValueError(HELP)
    if not target and 'เหตุผล' in fields: raise ValueError('เหตุผลใช้กับการแก้ไขรายการเท่านั้น')
    if 'รายละเอียด' in fields: tx['description']=fields['รายละเอียด']
    if 'จำนวน' in fields: tx['amount']=amount(fields['จำนวน'])
    if 'วันที่' in fields:
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',fields['วันที่']): raise ValueError('วันที่ต้องเป็น YYYY-MM-DD')
        try: tx['occurred_on']=date.fromisoformat(fields['วันที่']).isoformat()
        except ValueError: raise ValueError('วันที่ไม่มีอยู่จริง กรุณาตรวจวัน เดือน และปี')
    if 'บัญชี' in fields: tx['account_id']=named(db,wid,fields['บัญชี'],('asset',) if tx['kind']!='expense' else ('asset','liability'))
    if tx['kind'] in ('income','expense'):
        if 'ปลายทาง' in fields: raise ValueError('รายรับ/รายจ่ายใช้หมวด ไม่ใช้ปลายทาง')
        if 'หมวด' in fields: tx['category_id']=named(db,wid,fields['หมวด'],(tx['kind'],))
        if not tx.get('category_id'): raise ValueError(HELP)
    else:
        if 'หมวด' in fields: raise ValueError('โอนเงิน/จ่ายบัตรใช้ปลายทาง ไม่ใช้หมวด')
        if 'ปลายทาง' in fields: tx['other_account_id']=named(db,wid,fields['ปลายทาง'],('asset',) if tx['kind']=='transfer' else ('liability',))
        if not tx.get('other_account_id') or tx['other_account_id']==tx['account_id']: raise ValueError('กรุณาระบุบัญชีปลายทางที่ต่างจากต้นทาง')
    tx['idempotency_key']=str(uuid4())
    tx=TransactionInput(**tx).model_dump(mode='json')
    after=summary(db,wid,tx)
    old=summary(db,wid,{**tx,**{k:before[k] for k in ('kind','description','amount','occurred_on')},'account_id':before['accounts'][0]['id'],'other_account_id':before['accounts'][1]['id'] if len(before['accounts'])>1 else None,'category_id':before['category']['id'] if before['category'] else None}) if before else None
    reason=fields.get('เหตุผล','แก้ไขผ่านแชทตามคำขอผู้ใช้')
    if target: CorrectionInput(reason=reason,idempotency_key=uuid4(),transaction=tx)
    return dict(transaction=tx,target=target,reason=reason,before=old,after=after,revision_key=str(uuid4()))


def handle(db,c,user_id,text,review_message_id=None,allow_model_dialogue=False):
    """Return None for ordinary chat, safe reply for intercepted commands.

    Called ONLY by authenticated text POST, never workers, OCR or providers.
    The route owns the transaction and workspace lock; no commit occurs here.
    """
    text=text.strip()
    from .assistant_preferences import handle as preference_handle
    preference_reply=preference_handle(db,c,user_id,text)
    if preference_reply is not None:return preference_reply
    command=re.fullmatch(r'(ยืนยัน|ยกเลิก)\s+([0-9a-fA-F]{8})',text)
    scope=(ChatAction.workspace_id==c.workspace_id,ChatAction.conversation_id==c.id,ChatAction.user_id==user_id)
    if text=='ยืนยัน' or (command and command[1]=='ยืนยัน'):
        pending=db.scalar(select(Job.id).where(Job.workspace_id==c.workspace_id,Job.user_id==user_id,Job.task=='chat',Job.status=='pending',Job.payload['conversation_id'].as_string()==c.id).limit(1))
        if pending:return 'กำลังเตรียมข้อเสนอใหม่ค่ะ ยังไม่บันทึก กรุณารอข้อความทวนให้เสร็จก่อน แล้วพิมพ์ ยืนยัน อีกครั้ง'
    context=dict(c.capture_context or {})
    partial=context.get('ai_followup',{})
    if text=='ยกเลิก' and partial.get('expires',0)>now() and partial.get('draft'):
        for old in db.scalars(select(ChatAction).where(*scope,ChatAction.status=='pending').with_for_update()):old.status='cancelled'
        for key in ('pending','ai_followup','receipt_focus'):context.pop(key,None)
        c.capture_context=context
        return 'ยกเลิกร่างที่กำลังกรอกแล้ว ยังไม่ได้เปลี่ยนข้อมูลทางการเงิน'
    if (text=='ยืนยัน' or command and command[1]=='ยืนยัน') and partial.get('expires',0)>now() and partial.get('draft'):
        return 'ร่างที่กำลังแก้ยังขาดข้อมูลค่ะ ขอให้ครบและทวนร่างใหม่ก่อน จึงจะยืนยันได้ ยังไม่ได้บันทึกข้อมูล'
    if text in ('ทวนอีกที','ทวนหน่อย','ทวนรายการ','สรุปที่จะบันทึก'):
        action=db.scalar(select(ChatAction).where(*scope,ChatAction.status=='pending').with_for_update())
        if not action or action.expires<=now():return 'ไม่มีรายการที่รอยืนยันตอนนี้ค่ะ บอกฉันได้เลยว่าอยากจดอะไร'
        context['review_action_id']=action.id;c.capture_context=context
        return review_text(action)
    if text in ('ยืนยัน','ยกเลิก'):
        action=db.scalar(select(ChatAction).where(*scope,ChatAction.id==context.get('review_action_id')).with_for_update())
        if not action:return 'ยังไม่มีรายการให้ยืนยันค่ะ บอกสิ่งที่อยากบันทึกก่อน แล้วฉันจะทวนให้ตรวจ'
        if action.status=='confirmed':return 'ข้อเสนอนี้บันทึกแล้ว ไม่มีการบันทึกซ้ำค่ะ'
        if action.status=='pending' and text=='ยืนยัน':
            latest=db.scalar(select(Message).where(Message.workspace_id==c.workspace_id,Message.conversation_id==c.id,Message.role=='assistant').order_by(Message.created_at.desc(),Message.id.desc()).limit(1))
            expected=context.get('review_message_id')
            if not latest or latest.id!=expected or (review_message_id is not None and str(review_message_id)!=expected):
                return 'ข้อความทวนเปลี่ยนไปแล้วค่ะ ยังไม่บันทึก พิมพ์ ทวนอีกที เพื่อตรวจรายการล่าสุดก่อนนะคะ'
        command=re.fullmatch(r'(ยืนยัน|ยกเลิก)\s+([0-9a-fA-F]{8})',text+' '+action.code)
    if text in ('ยกเลิกการกรอก','เริ่มใหม่'):

        context=dict(c.capture_context or {});context.pop('pending',None);context.pop('ai_followup',None);c.capture_context=context
        for old in db.scalars(select(ChatAction).where(*scope,ChatAction.status=='pending')):old.status='cancelled'
        return 'ยกเลิกข้อมูลที่กำลังกรอกและข้อเสนอในห้องนี้แล้ว ยังไม่ได้เปลี่ยนยอดเงิน'
    if command:
        action=db.scalar(select(ChatAction).where(*scope,ChatAction.code==command[2].upper()).with_for_update())
        if not action: return 'ไม่พบรหัสข้อเสนอในห้องนี้ ยังไม่บันทึกข้อมูล กรุณาตรวจรหัสจากข้อความทวนรายการ'
        if action.status=='confirmed': return 'ข้อเสนอนี้บันทึกแล้ว ไม่มีการบันทึกซ้ำ'
        if action.status!='pending':
            label={'cancelled':'ยกเลิกแล้ว','superseded':'มีข้อเสนอใหม่แทนแล้ว','expired':'หมดอายุแล้ว','conflict':'ข้อมูลเปลี่ยนไป'}[action.status]
            return 'ข้อเสนอนี้ใช้ไม่ได้แล้ว: '+label+' กรุณาส่งคำขอใหม่'
        if action.expires<=now():
            action.status='expired'; return 'ข้อเสนอหมดอายุแล้ว กรุณาส่งคำขอใหม่เพื่อตรวจสอบอีกครั้ง'
        if command[1]=='ยกเลิก':
            action.status='cancelled'
            if action.id==context.get('review_action_id'):
                for key in ('pending','ai_followup','receipt_focus'):context.pop(key,None)
                c.capture_context=context
            return 'ยกเลิกข้อเสนอแล้ว ยังไม่ได้เปลี่ยนข้อมูลทางการเงิน'
        p=action.payload
        if p.get('type')=='management':
            from .assistant_management import apply
            return apply(db,c,user_id,action)
        if p.get('type')=='inbox_action':
            from .assistant_inbox_statement import apply_inbox_action
            return apply_inbox_action(db,c,user_id,action)
        if p.get('type')=='transactions':
            from .chat_batch import apply
            return apply(db,c,user_id,action)
        image_id=p.get('attachment_id')
        if image_id and db.scalar(select(Proposal.id).where(Proposal.workspace_id==c.workspace_id,Proposal.attachment_id==image_id,Proposal.status=='confirmed').limit(1)):
            action.status='conflict';return 'รูปนี้มีรายการบันทึกแล้วค่ะ ไม่บันทึกซ้ำ'
        from .chat_batch import duplicate_state
        if p.get('duplicate_checks') is not None and duplicate_state(db,c.workspace_id,p)[0]!=p['duplicate_checks']:
            action.status='conflict';return 'มีรายการที่อาจซ้ำเพิ่มหรือเปลี่ยนไปค่ะ ยังไม่บันทึก กรุณาส่งคำขอใหม่เพื่อตรวจอีกครั้ง'
        # Validate stale reviews before any writes. Posting must remain in the
        # top-level transaction: PostgreSQL's immutable-ledger xmin guard rejects
        # journals inserted in a savepoint. Any posting failure rolls back the
        # whole HTTP request (including messages/status), never a partial ledger.
        try:
            if p.get('mode')!='reverse' and summary(db,c.workspace_id,p['transaction'])!=p['after']: raise HTTPException(409,'ชื่อบัญชีหรือหมวดเปลี่ยนไป กรุณาทวนใหม่')
            if p['target']:
                current=detail(db,c.workspace_id,p['target'])
                if current['status']!='active': raise HTTPException(409,'รายการถูกแก้ไขหรือยกเลิกไปแล้ว กรุณาเปิดรายการล่าสุด')
                original_tx={**p['transaction'],**{k:current[k] for k in ('kind','description','amount','occurred_on')},'account_id':current['accounts'][0]['id'],'other_account_id':current['accounts'][1]['id'] if len(current['accounts'])>1 else None,'category_id':current['category']['id'] if current['category'] else None}
                if summary(db,c.workspace_id,original_tx)!=p['before']: raise HTTPException(409,'ข้อมูลต้นฉบับเปลี่ยนไป กรุณาทวนใหม่')
        except HTTPException as exc:
            action.status='conflict'
            return 'ยังไม่บันทึก: '+str(exc.detail)+' กรุณาส่งคำขอใหม่'
        if p['target'] and p.get('mode')=='reverse':
            from .schemas import RevisionInput
            revise(db,c.workspace_id,user_id,p['target'],RevisionInput(reason=p['reason'],idempotency_key=p['revision_key']))
            action.status='confirmed'
            ctx_clean = dict(c.capture_context or {})
            ctx_clean.pop('receipt_focus', None)
            c.capture_context = ctx_clean
            db.flush()
            return 'กลับรายการ / ยกเลิกรายการเรียบร้อยแล้ว (เก็บประวัติ audit เดิมไว้ครบ)\n'+p['before']
        if p['target']:
            result=revise(db,c.workspace_id,user_id,p['target'],CorrectionInput(reason=p['reason'],idempotency_key=p['revision_key'],transaction=p['transaction']),allow_kind_change=bool(p.get('allow_kind_change')))
            entry_id=result['replacement']['id']
        else: entry_id=post(db,c.workspace_id,user_id,TransactionInput(**p['transaction'])).id
        if image_id:
            db.add(Proposal(workspace_id=c.workspace_id,source='ai_chat',description=p['transaction']['description'],amount=p['transaction']['amount'],kind=p['transaction']['kind'],status='confirmed',entry_id=entry_id,attachment_id=image_id,receipt=p.get('receipt')))
        action.status='confirmed'; action.entry_id=entry_id
        ctx_clean = dict(c.capture_context or {})
        ctx_clean.pop('receipt_focus', None)
        ctx_clean['last_entry_id'] = entry_id
        c.capture_context = ctx_clean
        db.flush()
        return ('แก้ไขและเก็บประวัติเดิมเรียบร้อยแล้ว' if p['target'] else 'บันทึกรายการเรียบร้อยแล้ว')+'\n'+p['after']
    # Intercept malformed confirm/cancel commands (e.g. "ยืนยัน 5BF8DB72 แล้ว") while
    # allowing natural finance sentences ("ยกเลิกสมาชิก Netflix 299 บาท", "ยกเลิกรายการกาแฟเมื่อวาน") to reach the LLM.
    if re.match(r'^(?:ยืนยัน|ยกเลิก)\s+[0-9a-fA-F]{8}\b',text) or (
        text.startswith(('ยืนยัน','ยกเลิก'))
        and not re.search(r'สมาชิก|รายการ|งบ|ยอด|บัตร|บัญชี|เป้า|ประจำ|บาท|\d',text)
        and db.scalar(select(ChatAction.id).where(*scope,ChatAction.status=='pending',ChatAction.expires>now()).limit(1))
    ):
        return 'พิมพ์แค่ ยืนยัน หรือ ยกเลิก สำหรับรายการที่ฉันเพิ่งทวนได้เลยค่ะ'
    from .chat_dialogue import answer_clarification
    selection=answer_clarification(db,c,user_id,text)
    if selection is not None:return selection
    from .chat_batch import edit
    batch_reply=edit(db,c,user_id,text)
    if batch_reply is not None:return batch_reply
    # Treat an explicit category selection like a form edit on the current
    # reviewed draft. Free-form requests still go through the assistant.
    category_change=re.fullmatch(r'(?:เปลี่ยน|แก้)\s*หมวด(?:หมู่)?\s*(?:เป็น|ไปเป็น)\s*(.{1,100})',text)
    if category_change and not (partial.get('expires',0)>now() and partial.get('draft')):
        action=db.scalar(select(ChatAction).where(*scope,ChatAction.id==context.get('review_action_id'),
            ChatAction.status=='pending',ChatAction.expires>now()).with_for_update())
        tx=action.payload.get('transaction') if action and not action.payload.get('target') else None
        if tx and tx['kind'] in ('expense','income'):
            matches=db.scalars(select(Account).where(Account.workspace_id==c.workspace_id,
                Account.kind==tx['kind'],Account.name==category_change[1].strip()).limit(2)).all()
            if len(matches)==1:
                updated=TransactionInput(**{**tx,'category_id':matches[0].id,
                    'idempotency_key':str(uuid4())}).model_dump(mode='json')
                try:after=summary(db,c.workspace_id,updated)
                except HTTPException:return 'ข้อมูลบัญชีเปลี่ยนไปแล้วค่ะ ขอเริ่มรายการใหม่อีกครั้ง'
                return prepare_review(db,c,user_id,{**action.payload,'transaction':updated,
                    'after':after,'revision_key':str(uuid4())})
    # An explicit short correction changes only the pending draft, never the ledger.
    change=re.fullmatch(r'(?:จริง\s*ๆ|แก้ยอด|เปลี่ยนยอด|เอาเป็น|เปลี่ยนเป็น|แก้เป็น|ยอดจริง)(?:\s*(?:เป็น|คือ))?\s*([\d,.]+)\s*(?:บาท)?\s*(?:นะ|ค่ะ|ครับ|จ้า)?',text)
    if change:
        action=db.scalar(select(ChatAction).where(*scope,ChatAction.status=='pending').with_for_update())
        if not action or action.expires<=now():
            from .chat_dialogue import available
            if allow_model_dialogue and available(db,c):return None
            return 'ยังไม่มีรายการที่รอยืนยันค่ะ บอกฉันก่อนว่าอยากจดหรือแก้รายการไหน'
        if action.payload.get('type') in ('management','inbox_action','reversal'):return None
        if action.payload.get('type')=='transactions':return 'ต้องการแก้รายการที่เท่าไหร่คะ? เช่น แก้ยอดรายการที่ 2 เป็น 80 บาท'
        try:
            payload={**action.payload,'transaction':{**action.payload['transaction'],'amount':amount(change[1]),'idempotency_key':str(uuid4())},'revision_key':str(uuid4())}
            payload['transaction']=TransactionInput(**payload['transaction']).model_dump(mode='json')
            payload['after']=summary(db,c.workspace_id,payload['transaction'])
        except (ValueError,ValidationError):return 'ยอดยังไม่ชัดค่ะ ขอเป็นจำนวนบาทที่มีทศนิยมไม่เกิน 2 ตำแหน่งนะคะ'
        except HTTPException:return 'ข้อมูลบัญชีเปลี่ยนไปแล้วค่ะ ขอเริ่มรายการใหม่อีกครั้ง'
        return prepare_review(db,c,user_id,payload)
    # Fully explicit multi-line commands need no provider call. Ambiguous prose
    # still goes through the configured assistant and its scoped validation.
    blocks=re.split(r'\n(?=(?:บันทึกรายจ่าย|บันทึกรายรับ|โอนเงิน|จ่ายบัตร)(?:\s|$))',text)
    if len(blocks)>1 and text.startswith(tuple(KINDS)):
        if len(blocks)>10:return 'หนึ่งชุดรองรับไม่เกิน 10 รายการค่ะ ยังไม่ได้บันทึก'
        try:items=[parse(db,c.workspace_id,block.strip()) for block in blocks]
        except (ValueError,ValidationError,HTTPException):return 'ข้อมูลบางรายการยังไม่ครบค่ะ กรุณาตรวจบัญชี หมวด จำนวน และวันที่ ยังไม่ได้บันทึกทั้งชุด'
        return prepare_review(db,c,user_id,dict(type='transactions',items=items,attachment_id=None))
    structured=text.splitlines()[0] in KINDS or ('\n' in text and text.startswith(tuple(KINDS))) or (text.startswith(('บันทึกรายจ่าย','บันทึกรายรับ')) and bool(re.search(r'\sบัญชี\s.+\sหมวด\s',text))) or bool(re.match(r'แก้รายการ\s+[0-9a-fA-F-]{36}',text))
    try:
        if not structured:
            from .chat_dialogue import available
            if allow_model_dialogue and available(db,c):return None
            from .natural_capture import normalize,NeedInfo
            try:normalized=normalize(db,c,user_id,text)
            except NeedInfo as exc:
                return 'ยังไม่บันทึกค่ะ '+str(exc)
            if normalized is None:return None
            text=normalized
        payload=parse(db,c.workspace_id,text)
    except ValidationError: return 'ยังไม่บันทึกค่ะ ขอเช็กจำนวนเงิน วันที่ หรือรายละเอียดอีกนิดนะคะ'
    except ValueError as exc:
        message=str(exc)
        return 'ยังไม่บันทึกค่ะ '+message
    except HTTPException: return 'ไม่พบรายการที่แก้ไขได้ใน workspace นี้ ยังไม่เปลี่ยนข้อมูล'
    return prepare_review(db,c,user_id,payload)


def prepare_review(db,c,user_id,payload):
    """Freeze validated data, never post it. Used by trusted parsers and validated AI drafts."""
    from .chat_batch import annotate
    payload=annotate(db,c.workspace_id,payload)
    scope=(ChatAction.workspace_id==c.workspace_id,ChatAction.conversation_id==c.id,ChatAction.user_id==user_id)
    # Only a successfully validated new draft supersedes the old pending draft.
    for old in db.scalars(select(ChatAction).where(*scope,ChatAction.status=='pending')):old.status='superseded'
    code=secrets.token_hex(4).upper()
    while db.scalar(select(ChatAction.id).where(ChatAction.conversation_id==c.id,ChatAction.code==code)):
        code=secrets.token_hex(4).upper()
    action=ChatAction(workspace_id=c.workspace_id,conversation_id=c.id,user_id=user_id,code=code,payload=payload,expires=now()+900)
    db.add(action);db.flush()
    context=dict(c.capture_context or {});context.pop('ai_followup',None);context.pop('pending',None)
    context['review_action_id']=action.id;context.pop('review_message_id',None);c.capture_context=context
    return review_text(action)


def review_text(action):
    payload=action.payload
    if payload.get('type')=='management':
        review='แผนจัดการ '+str(len(payload['steps']))+' ขั้นตอน (ยืนยันแล้วทำทั้งชุด):\n\n'+payload['after']
    elif payload.get('type')=='inbox_action':
        review='จัดการ AI Inbox '+str(len(payload['steps']))+' รายการ (ยืนยันแล้วทำทั้งชุด):\n\n'+payload['after']
    elif payload.get('type')=='transactions':
        review='จะบันทึก '+str(len(payload['items']))+' รายการ (ยืนยันครั้งเดียว บันทึกทั้งชุด):\n\n'+'\n\n'.join(str(i)+'. '+item['after'] for i,item in enumerate(payload['items'],1))
        review+='\nแก้ยอดได้ เช่น แก้ยอดรายการที่ 2 เป็น 80 บาท หรือ ลบรายการที่ 2'
        if payload.get('attachment_id'):review+='\nหลักฐาน: รูปที่แนบในข้อความทวนนี้'
    elif payload.get('mode')=='reverse':
        review='รายการที่จะกลับ/ยกเลิก:\n'+payload['before']+'\n\nผลหลังยืนยัน:\n'+payload['after']+'\nเหตุผล: '+payload['reason']
    else:
        review=('ก่อนแก้ไข:\n'+payload['before']+'\n\nหลังแก้ไข:\n' if payload['target'] else 'จะบันทึกรายการ:\n')+payload['after']
        if payload.get('attachment_id'):review+='\nหลักฐาน: รูปที่แนบในข้อความทวนนี้'
        if payload['target']:review+='\nเหตุผล: '+payload['reason']
    if payload.get('duplicate_warnings'):
        review+='\n\n⚠ อาจซ้ำ กรุณาตรวจสอบก่อนยืนยัน:\n'+'\n'.join(payload['duplicate_warnings'])
    if payload.get('receipt'):
        from .receipt_reader import notes
        if notes(payload['receipt']):review+='\n\nอ่านจากสลิป:\n'+notes(payload['receipt'])
    # Retain the optional code for older clients and advanced use. Ordinary users only type ยืนยัน.
    return 'กรุณาตรวจสอบ — ยังไม่บันทึก\n\n'+review+f'\n\nถ้าถูกต้อง พิมพ์ ยืนยัน ได้เลยค่ะ หรือ ยกเลิก ถ้าไม่เอารายการนี้ (ไม่ต้องใส่เครื่องหมายคำพูดหรือรหัส)\nอยากเปลี่ยนอะไรบอกได้เลย ข้อเสนอนี้รอได้ 15 นาที\n\nรหัสทางเลือก:\nยืนยัน {action.code}\n'


def bind_review(db,c,user_id,message):
    context=dict(c.capture_context or {})
    action=db.scalar(select(ChatAction).where(ChatAction.id==context.get('review_action_id'),ChatAction.workspace_id==c.workspace_id,ChatAction.conversation_id==c.id,ChatAction.user_id==user_id,ChatAction.status=='pending'))
    if action and message.content==review_text(action):
        if action.payload.get('attachment_id'):message.attachment_id=action.payload['attachment_id']
        context['review_message_id']=message.id;c.capture_context=context


def begin_request(db,c,user_id):
    """A queued new request must never inherit a previous confirmation binding."""
    context=dict(c.capture_context or {})
    context.pop('preference_review',None)
    action=db.scalar(select(ChatAction).where(ChatAction.id==context.get('review_action_id'),ChatAction.workspace_id==c.workspace_id,ChatAction.conversation_id==c.id,ChatAction.user_id==user_id))
    context.pop('review_message_id',None)
    if action and action.status!='pending':context.pop('review_action_id',None)
    c.capture_context=context


def _apply_item_patch(db, wid, tx, patch):
    """Validate and apply inline quick-edit fields to a single draft transaction."""
    updated = dict(tx)
    if patch.get('description') is not None:
        desc = re.sub(r'[\x00-\x1f\x7f]+', ' ', patch['description']).strip()
        if not desc:
            raise HTTPException(422, 'กรุณาระบุรายละเอียดรายการ')
        updated['description'] = desc
    if patch.get('amount') is not None:
        if patch['amount'] <= 0 or patch['amount'] > 100_000_000_000:
            raise HTTPException(422, 'จำนวนเงินต้องมากกว่า 0 และไม่เกินขอบเขตที่รองรับ')
        updated['amount'] = int(patch['amount'])
    if patch.get('occurred_on') is not None:
        raw_date = str(patch['occurred_on']).strip()
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', raw_date):
            raise HTTPException(422, 'วันที่ต้องอยู่ในรูปแบบ YYYY-MM-DD')
        try:
            updated['occurred_on'] = date.fromisoformat(raw_date).isoformat()
        except ValueError:
            raise HTTPException(422, 'วันที่ไม่ถูกต้อง กรุณาตรวจวัน เดือน และปี')
    kind = updated['kind']
    if patch.get('account_id') is not None:
        acc = get_scoped(db, Account, wid, patch['account_id'])
        allowed = ('asset', 'liability') if kind in ('expense', 'opening') else ('asset',)
        if acc.kind not in allowed:
            raise HTTPException(422, 'ชนิดบัญชีไม่ตรงกับประเภทรายการ')
        updated['account_id'] = acc.id
    if patch.get('category_id') is not None:
        if kind not in ('income', 'expense'):
            raise HTTPException(422, 'รายการประเภทนี้ไม่ใช้หมวดหมู่')
        cat = get_scoped(db, Account, wid, patch['category_id'])
        if cat.kind != kind:
            raise HTTPException(422, 'ชนิดหมวดหมู่ไม่ตรงกับประเภทรายการ')
        updated['category_id'] = cat.id
    if patch.get('other_account_id') is not None:
        if kind not in ('transfer', 'card_payment'):
            raise HTTPException(422, 'รายการประเภทนี้ไม่ใช้บัญชีปลายทาง')
        other = get_scoped(db, Account, wid, patch['other_account_id'])
        expected = 'asset' if kind == 'transfer' else 'liability'
        if other.kind != expected:
            raise HTTPException(422, 'ชนิดบัญชีปลายทางไม่ตรงกับประเภทรายการ')
        if other.id == updated['account_id']:
            raise HTTPException(422, 'บัญชีปลายทางต้องไม่ซ้ำกับบัญชีต้นทาง')
        updated['other_account_id'] = other.id
    if kind in ('transfer', 'card_payment') and updated.get('other_account_id') == updated.get('account_id'):
        raise HTTPException(422, 'บัญชีปลายทางต้องไม่ซ้ำกับบัญชีต้นทาง')
    updated['idempotency_key'] = str(uuid4())
    try:
        validated = TransactionInput(**updated).model_dump(mode='json')
    except ValidationError:
        raise HTTPException(422, 'ข้อมูลรายการไม่ถูกต้อง กรุณาตรวจสอบอีกครั้ง')
    return validated


def patch_pending_action(db, c, user_id, action_id, items_patch=None, remove_index=None, reason=None):
    """Atomically edit a pending draft action on ChatDraftCard without calling AI."""
    from copy import deepcopy
    from .chat_batch import annotate
    from .chat_search import ui_state

    action = db.scalar(
        select(ChatAction)
        .where(
            ChatAction.id == action_id,
            ChatAction.workspace_id == c.workspace_id,
            ChatAction.conversation_id == c.id,
            ChatAction.user_id == user_id,
        )
        .with_for_update()
    )
    if not action:
        raise HTTPException(404, 'ไม่พบข้อเสนอในห้องนี้')
    if action.status != 'pending' or action.expires <= now():
        raise HTTPException(409, 'ข้อเสนอนี้หมดอายุหรือถูกดำเนินการไปแล้ว')

    payload = deepcopy(action.payload or {})
    ptype = payload.get('type')
    if ptype in ('management', 'inbox_action', 'reversal') or payload.get('mode') == 'reverse':
        raise HTTPException(422, 'ข้อเสนอประเภทนี้ยังไม่รองรับการแก้ไขบนการ์ด')
    if items_patch is None and remove_index is None and reason is None:
        raise HTTPException(422, 'ไม่มีข้อมูลที่ต้องการแก้ไข')
    if items_patch is not None and remove_index is not None:
        raise HTTPException(422, 'กรุณาเลือกลบรายการหรือแก้ไขรายการทีละอย่าง')

    if remove_index is not None:
        if ptype != 'transactions':
            raise HTTPException(422, 'ลบรายการย่อยได้เฉพาะชุดหลายรายการ')
        items = payload.get('items') or []
        if not 0 <= remove_index < len(items):
            raise HTTPException(422, 'ไม่พบหมายเลขรายการที่ต้องการลบ')
        if len(items) <= 1:
            raise HTTPException(422, 'เหลือรายการเดียวแล้ว กดยกเลิกแทนได้เลยค่ะ')
        items.pop(remove_index)
        payload['items'] = items

    if items_patch is not None:
        if ptype == 'transactions':
            items = payload.get('items') or []
            if len(items_patch) != len(items):
                raise HTTPException(422, 'จำนวนรายการที่ส่งแก้ไม่ตรงกับร่างปัจจุบัน')
            for i, patch in enumerate(items_patch):
                tx = _apply_item_patch(db, c.workspace_id, items[i]['transaction'], patch)
                items[i]['transaction'] = tx
                items[i]['after'] = summary(db, c.workspace_id, tx)
                items[i]['revision_key'] = str(uuid4())
            payload['items'] = items
        else:
            if len(items_patch) != 1:
                raise HTTPException(422, 'ร่างรายการเดี่ยวรับข้อมูลแก้ไขได้ 1 รายการ')
            tx = _apply_item_patch(db, c.workspace_id, payload['transaction'], items_patch[0])
            payload['transaction'] = tx
            payload['after'] = summary(db, c.workspace_id, tx)
            payload['revision_key'] = str(uuid4())

    if payload.get('target'):
        if reason is not None:
            cleaned_reason = reason.strip()
            if not cleaned_reason:
                raise HTTPException(422, 'กรุณาระบุเหตุผลการแก้ไข')
            payload['reason'] = cleaned_reason[:300]
        try:
            CorrectionInput(reason=payload['reason'], idempotency_key=payload['revision_key'], transaction=payload['transaction'])
        except ValidationError:
            raise HTTPException(422, 'ข้อมูลการแก้ไขไม่ถูกต้อง')

    payload = annotate(db, c.workspace_id, payload)
    action.payload = payload
    action.expires = now() + 900
    db.flush()

    ctx = dict(c.capture_context or {})
    if ctx.get('review_action_id') == action.id and ctx.get('review_message_id'):
        review_msg = db.get(Message, ctx['review_message_id'])
        if review_msg and review_msg.workspace_id == c.workspace_id and review_msg.conversation_id == c.id and review_msg.role == 'assistant':
            review_msg.content = review_text(action)
    db.flush()
    return ui_state(db, c.workspace_id, c.id, user_id)['pending_action']
