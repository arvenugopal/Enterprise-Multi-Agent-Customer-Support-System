"""FastAPI API: real cloud services, durable conversation, isolated Pinecone memory, role-based access."""
import uuid, logging
from pathlib import Path
import rius
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from app.config import settings
from app import audit, telemetry
from app.db import (init, connect, message, event, policies, history, save_fact, facts, thread_owner, claim_thread,
                    list_users, create_user, update_user, pending_refund_requests, get_refund_request,
                    refund_approvers, add_refund_approval, decision_lock, Busy)
from app.auth import (current_user, require_role, is_staff, authenticate, issue_token, hash_password, seed_users,
                      jwt_secret, public)
from app.services.guardrails import validate
from app.services.facts import extract_facts
from app.services.memory import seed_policies, upsert_fact
from app.agents.workflow import build


BASE = Path(__file__).parent
app = FastAPI(title='Enterprise Multi-Agent Support')
app.mount('/static', StaticFiles(directory=BASE/'static'), name='static')
templates = Jinja2Templates(directory=BASE/'templates')
workflow = None
_checkpoint_context = None



@app.on_event('startup')
def startup():
    global workflow, _checkpoint_context
    if not settings.database_url: raise RuntimeError('DATABASE_URL is required')
    init()
    audit.init()
    telemetry.init()
    jwt_secret()  # fail fast when JWT_SECRET is missing outside local mode
    seed_users()
    if settings.rius_api_key:
        rius.init(api_key=settings.rius_api_key, service_name=settings.rius_service_name,
                  capture_content=settings.rius_capture_content)
    _checkpoint_context = PostgresSaver.from_conn_string(settings.database_url)
    checkpointer = _checkpoint_context.__enter__()
    checkpointer.setup()
    workflow = build(checkpointer)
    # Fail startup loudly if Pinecone/Bedrock ingestion cannot initialize.
    with telemetry.span('startup.seed_policies', 'job'):
        result = seed_policies(policies())
    event('system', 'knowledge_seeded', result)



@app.on_event('shutdown')
def shutdown():
    if _checkpoint_context is not None: _checkpoint_context.__exit__(None,None,None)

class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    thread_id: str | None = None

class ApprovalRequest(BaseModel):
    thread_id: str
    approved: bool
    # Every decision needs a short reason. It goes on the request and in the audit log.
    reason: str = Field(min_length=3, max_length=500)

class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)

class NewUser(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r'^[^@\s]+@[^@\s]+$')
    password: str = Field(min_length=10, max_length=256)
    role: str = Field(pattern='^(customer|reviewer|admin)$')
    customer: str | None = None

class UserUpdate(BaseModel):
    role: str | None = Field(default=None, pattern='^(customer|reviewer|admin)$')
    active: bool | None = None


def check_thread_access(thread_id, user):
    """Customers see only their own cases; staff see all. Unknown and foreign cases look the same."""
    owner = thread_owner(thread_id)
    if is_staff(user): return owner
    if owner != user['email']:
        audit.record('case.access_denied', 'denied', user['email'], user['role'], thread_id)
        raise HTTPException(404, 'Case not found')
    return owner

def view(thread_id, staff=False):
    state = workflow.get_state({'configurable': {'thread_id': thread_id}})
    if state.interrupts:
        approval = dict(state.interrupts[0].value)
        approval.setdefault('approvals_needed', 1)
        approvers = refund_approvers(approval['request_id'])
        approval['approvals'] = len(approvers)
        if staff: approval['approvers'] = approvers
        return {'thread_id':thread_id,'status':'approval_required','approval':approval}
    return {'thread_id':thread_id,'status':'completed',
            'answer':state.values.get('answer','No response available.')}

@app.get('/')
def home(request: Request): return templates.TemplateResponse(request, 'index.html', {})

@app.post('/api/auth/login')
def login(req: LoginRequest):
    user = authenticate(req.email, req.password)
    if not user:
        audit.record('auth.login', 'failed', req.email.strip().lower())
        raise HTTPException(401, 'Wrong email or password')
    audit.record('auth.login', 'ok', user['email'], user['role'])
    return {'access_token': issue_token(user), 'token_type': 'bearer', 'user': public(user)}

@app.get('/api/auth/me')
def me(user=Depends(current_user)): return user

@app.post('/api/chat')
@rius.observe
@telemetry.traced('POST /api/chat', 'request')
def chat(req: ChatRequest, user=Depends(current_user)):
    thread = req.thread_id or str(uuid.uuid4())
    telemetry.set_thread(thread)
    if req.thread_id and thread_owner(thread):
        check_thread_access(thread, user)
    else:
        if claim_thread(thread, user['email']) == user['email']:
            audit.record('case.opened', 'ok', user['email'], user['role'], thread)
        else:
            check_thread_access(thread, user)
    if req.thread_id:
        old = workflow.get_state({'configurable': {'thread_id': thread}})
        if old.interrupts:
            raise HTTPException(409,'Resolve pending human approval before sending another message.')
    try:
        validate(req.question)
    except ValueError as e:
        event(thread,'guardrail_blocked',{'reason':str(e)})
        telemetry.count('GuardrailBlocks')
        return {'thread_id':thread,'status':'completed','answer':'I cannot help with that request.'}
    try:
        # Explicit facts are persisted in Postgres and Pinecone. Do not swallow vector errors.
        extracted = extract_facts(req.question)
        for key,value in extracted.items():
            upsert_fact(thread,key,value)
            save_fact(thread,key,value)
        message(thread,'user',req.question)
        customer = None if is_staff(user) else user['customer'] or '__no_customer__'
        workflow.invoke({'question':req.question,'thread_id':thread,'customer':customer,
                         'user_email':user['email'],'user_role':user['role']},
                        config={'configurable':{'thread_id':thread}})
        result = view(thread, staff=is_staff(user))
        if result['status']=='completed': message(thread,'assistant',result['answer'])
        else:
            a = result['approval']
            audit.record('refund.requested', 'pending', user['email'], user['role'], a['request_id'],
                         {'order_id': a['order_id'], 'amount': a['amount'], 'approvals_needed': a['approvals_needed'],
                          'thread_id': thread})
        return result
    except Exception as e:
        logging.getLogger(__name__).exception('Chat workflow failed')
        event(thread,'error',{'error_type':type(e).__name__,'message':str(e)[:300]})
        raise HTTPException(500,'Workflow failed; inspect server logs and /api/events/{thread_id}.') from e


@app.post('/api/approve')
@rius.observe
@telemetry.traced('POST /api/approve', 'request')
def approve(req: ApprovalRequest, user=Depends(require_role('reviewer', 'admin'))):
    telemetry.set_thread(req.thread_id)
    reason = req.reason.strip()
    if len(reason) < 3: raise HTTPException(422, 'Give a short reason for the decision')
    owner = thread_owner(req.thread_id)
    if owner == user['email']:
        # Separation of duties: nobody approves a refund on a case they opened.
        audit.record('refund.blocked', 'own_case', user['email'], user['role'], req.thread_id)
        raise HTTPException(403, 'You cannot decide a refund on your own case')
    try:
        with decision_lock(req.thread_id):
            state = workflow.get_state({'configurable':{'thread_id':req.thread_id}})
            if not state.interrupts: raise HTTPException(409,'No pending approval for this case')
            request_id = state.interrupts[0].value['request_id']
            pending = get_refund_request(request_id)
            needed = pending['approvals_needed'] if pending else 1
            if req.approved:
                approvers = add_refund_approval(request_id, user['email'], reason, user['role'])
                if approvers is None:
                    audit.record('refund.blocked', 'already_approved', user['email'], user['role'], request_id)
                    raise HTTPException(409, 'You already approved this refund. A different reviewer must give the second approval.')
                if len(approvers) < needed:
                    # Wait for a second person; the order is not touched yet.
                    return view(req.thread_id, staff=True)
            try:
                workflow.invoke(Command(resume={'approved':req.approved,'reviewer':user['email'],
                                                'reason':reason,'role':user['role']}),
                                config={'configurable':{'thread_id':req.thread_id}})
            except Exception:
                logging.getLogger(__name__).exception('Approval workflow failed')
                raise HTTPException(500,'Approval failed; inspect server logs.') from None
    except Busy:
        raise HTTPException(409, 'Another reviewer is deciding this case right now. Refresh and try again.') from None
    result = view(req.thread_id, staff=True)
    if result['status']=='completed': message(req.thread_id,'assistant',result['answer'])
    return result


@app.get('/api/events/{thread_id}')
def events(thread_id: str, user=Depends(current_user)):
    check_thread_access(thread_id, user)
    with connect() as c:
        rows=c.execute('SELECT kind,detail,created_at FROM events WHERE thread_id=%s ORDER BY created_at',(thread_id,)).fetchall()
    return [{'kind':r['kind'],'detail':r['detail'],'created_at':r['created_at'].isoformat()} for r in rows]

@app.get('/api/health')
def health():
    return {'ok':workflow is not None,'index':settings.pinecone_index,'semantic_memory_namespace':'customer-memory'}

@app.get('/api/knowledge')
def knowledge():
    return {'documents':[{'id':d['id'],'title':d['title']} for d in policies()], 'source':'pinecone'}

@app.get('/api/orders')
def orders(user=Depends(current_user)):
    with connect() as c:
        if is_staff(user):
            rows=c.execute('SELECT id,status,amount,refunded FROM orders ORDER BY id').fetchall()
        else:
            rows=c.execute('SELECT id,status,amount,refunded FROM orders WHERE customer=%s ORDER BY id',(user['customer'],)).fetchall()
    return {'orders':[dict(r,amount=float(r['amount'])) for r in rows]}

@app.get('/api/history/{thread_id}')
def conversation_history(thread_id: str, user=Depends(current_user)):
    check_thread_access(thread_id, user)
    return history(thread_id)

@app.get('/api/memory/{thread_id}')
def memory_info(thread_id: str, user=Depends(current_user)):
    check_thread_access(thread_id, user)
    return {'thread_id':thread_id,'facts':facts(thread_id),
            'namespace':'customer-memory','index':settings.pinecone_index}

@app.get('/api/refund-requests/{thread_id}')
def refund_requests(thread_id: str, user=Depends(current_user)):
    check_thread_access(thread_id, user)
    with connect() as c:
        rows=c.execute('SELECT id,order_id,decision,amount,created_at,decided_at,decided_by,decision_reason,approvals_needed '
                       'FROM refund_requests WHERE thread_id=%s ORDER BY created_at DESC',(thread_id,)).fetchall()
    staff = is_staff(user)
    # Staff see who decided and why; customers see the outcome only.
    return [{'id':str(r['id']),'order_id':r['order_id'],'decision':r['decision'],'amount':float(r['amount']),'created_at':r['created_at'].isoformat(),
             'decided_at':r['decided_at'].isoformat() if r['decided_at'] else None,
             'approvals_needed':r['approvals_needed'],
             'decided_by':r['decided_by'] if staff else None,
             'reason':r['decision_reason'] if staff else None,
             'approvers':refund_approvers(r['id']) if staff else None} for r in rows]


@app.get('/api/review/pending')
def review_queue(user=Depends(require_role('reviewer', 'admin'))):
    return [dict(r, own_case=r['owner_email']==user['email'], i_approved=user['email'] in r['approvers'])
            for r in pending_refund_requests()]


@app.get('/api/admin/users')
def admin_list_users(user=Depends(require_role('admin'))):
    return [dict(u, created_at=u['created_at'].isoformat()) for u in list_users()]


@app.post('/api/admin/users', status_code=201)
def admin_create_user(req: NewUser, user=Depends(require_role('admin'))):
    if req.role == 'customer' and not req.customer:
        raise HTTPException(422, 'A customer account needs the customer name it belongs to')
    try:
        create_user(req.email.lower(), hash_password(req.password), req.role, req.customer if req.role=='customer' else None)
    except ValueError:
        raise HTTPException(409, 'User already exists') from None
    audit.record('admin.user_created', 'ok', user['email'], user['role'], req.email.lower(), {'role': req.role})
    return {'email': req.email.lower(), 'role': req.role}


@app.patch('/api/admin/users/{email}')
def admin_update_user(email: str, req: UserUpdate, user=Depends(require_role('admin'))):
    if email.lower() == user['email'] and (req.active is False or (req.role and req.role != 'admin')):
        audit.record('admin.user_updated', 'denied', user['email'], user['role'], email.lower(), {'reason': 'own_access'})
        raise HTTPException(400, 'You cannot remove your own admin access')
    row = update_user(email.lower(), req.role, req.active)
    if not row: raise HTTPException(404, 'User not found')
    audit.record('admin.user_updated', 'ok', user['email'], user['role'], email.lower(),
                 {'role': req.role, 'active': req.active})
    return row


@app.get('/api/admin/audit')
def admin_audit(action: str | None = None, actor: str | None = None, target: str | None = None,
                before: int | None = None, limit: int = Query(100, ge=1, le=500), user=Depends(require_role('admin'))):
    """Audit entries, newest first. Page back with ?before=<seq of the last entry you saw>."""
    return audit.entries(action=action, actor=actor, target=target, limit=limit, before=before)


@app.get('/api/admin/audit/verify')
def admin_audit_verify(user=Depends(require_role('admin'))):
    """Recompute the hash chain. Keep the returned head hash somewhere else to detect a cut-off tail later."""
    return audit.verify()


@app.get('/api/admin/usage')
def admin_usage(days: int = Query(7, ge=1, le=90), user=Depends(require_role('admin'))):
    """Model calls, tokens, cost and latency for the last N days."""
    return telemetry.usage(days)


@app.get('/api/admin/traces')
def admin_traces(thread_id: str | None = None, limit: int = Query(20, ge=1, le=200), user=Depends(require_role('admin'))):
    """Recent requests, newest first, each with its span count, tokens and cost."""
    return telemetry.traces(limit=limit, thread_id=thread_id)


@app.get('/api/admin/traces/{trace_id}')
def admin_trace(trace_id: str, user=Depends(require_role('admin'))):
    """Every step of one request: agents, guardrail checks and model calls, with timing and cost."""
    t = telemetry.trace(trace_id)
    if t is None: raise HTTPException(404, 'Trace not found')
    return t
