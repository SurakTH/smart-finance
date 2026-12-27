"use client";
import {imageInputError,transferredFiles} from "../lib/chat-images";
import {apiRequest, setUnauthorizedHandler} from "../lib/api";
import {todayBangkok as today} from "../lib/format";
import {ChatEvidence,type Evidence} from "./chat-evidence";
import {ChatDraftCard,type PendingAction,type ClarificationState,type DraftPatchBody} from "./chat-draft-card";
import {ChatMarkdown} from "./chat-markdown";
import {ChatComposer, isReviewCommand, type ChatComposerHandle} from "./chat-composer";
import {TransactionDialog, type DialogAccount as Account, type DialogProposal as Proposal} from "./transaction-dialog";
import {useChatStream} from "./use-chat-stream";
import {WorkspaceManager} from "./workspaces";
import {PwaSettings} from "./pwa";
import {clearVault} from "../public/offline-store.js";
import {AssistantHistory} from "./assistant-history";
import {AIInbox} from "./ai-inbox";
import {CloudAiNotice} from "./cloud-ai-notice";
import {StatementImportPage} from "./statement-import";
import {InsightsPage} from "./insights";
import {AISettingsPage} from "./ai-settings";
import {AccountSettings} from "./account-settings";
import {AccountSecurity, SecondFactorInput} from "./account-security";
import {LoginError, signInWithPassword} from "../lib/authentication";
import {
  useState,
  useEffect,
  useLayoutEffect,
  useCallback,
  useRef,
  type FormEvent,
  type DragEvent,
} from "react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import {
  Building2,
  LayoutDashboard,
  ArrowLeftRight,
  Wallet,
  Sparkles,
  Inbox,
  Settings,
  Plus,
  LogOut,
  ShieldCheck,
  ArrowUpRight,
  X,
  Paperclip,
  ChevronRight,
  ChartNoAxesCombined,
  Menu,
  ArrowLeft,
  MessageSquare,
  Trash2,
  Tags,
  Grid2X2,
  ChartPie,
  Target,
  Repeat2,
  Users,
  Pencil,
  Copy,
  Check,
  Ghost,
  ChevronDown,
  Brain,
} from "lucide-react";
import { Button } from "./ui/button";
import { ChatHistory } from "./chat-history";
import { ChatRetention } from "./chat-retention";
import { MembersPage } from "./members";
import { RecurringPage } from "./recurring";
import { GoalsPage } from "./goals";
import { BudgetsPage } from "./budgets";
import { ServicesHub, AccountManager } from "./services";
import { DashboardView, TransactionsExplorer, type DashboardSummary } from "./reports";

type Conversation = { id: string; title: string; privacy: string; temporary?:boolean };
type Message = { references?:Evidence[]|null; id: string; role: string; content: string; attachment_id?: string | null };
type Job = { task?:string; id: string; status: string; error: string | null; conversation_id?:string|null; stopping?:boolean; message?:string|null };
type Summary = DashboardSummary;
type Workspace = { id: string; name: string; role: string };
const nav = [
  { path: "/", label: "ภาพรวม", icon: LayoutDashboard },
  { path: "/imports", label: "นำเข้า statement", icon: ArrowLeftRight },
  { path: "/transactions", label: "รายการเงิน", icon: ArrowLeftRight },
  { path: "/assistant", label: "ผู้ช่วย AI", icon: Sparkles },
  { path: "/inbox", label: "AI Inbox", icon: Inbox },
  { path: "/insights", label: "วิเคราะห์", icon: ChartNoAxesCombined },
  { path: "/services", label: "บริการทั้งหมด", icon: Grid2X2 },
  { path: "/budgets", label: "งบประมาณ", icon: ChartPie },
  { path: "/goals", label: "เป้าหมายออม", icon: Target },
  { path: "/recurring", label: "รายการประจำ", icon: Repeat2 },
  { path: "/workspaces", label: "จัดการพื้นที่ทำงาน", icon: Building2 },
  { path: "/members", label: "สมาชิก", icon: Users },
  { path: "/accounts", label: "บัญชี", icon: Wallet },
  { path: "/categories", label: "หมวดหมู่", icon: Tags },
  { path: "/settings", label: "ตั้งค่า", icon: Settings },
];
async function api<T>(
  path: string,
  body?: unknown,
  method?: string,
  suppressAuthReset = false,
): Promise<T> {
  return apiRequest<T>(path, { body, method, suppressAuthReset });
}

export default function Finance() {
  const [focusMessage,setFocusMessage]=useState(''),[renaming,setRenaming]=useState(false),[roomTitle,setRoomTitle]=useState('');

  const path = usePathname();
  const urlSearchParams = useSearchParams();
  const searchKey = urlSearchParams.toString();
  const isChat = path === "/assistant";
  const [historyOpen, setHistoryOpen] = useState(false);
  const [compact, setCompact] = useState(true);
  const composerRef = useRef<ChatComposerHandle>(null);
  const chatScroll = useRef<HTMLDivElement>(null);
  const selectedCid=useRef('');
  const skipNextRoomLoad=useRef('');
  const messageRows=useRef<Message[]>([]);
  const olderLock=useRef(false),followBottom=useRef(true);
  const olderAnchor=useRef<{id:string;offset:number;context:string}|null>(null);
  const [hasOlder,setHasOlder]=useState(false),[loadingOlder,setLoadingOlder]=useState(false);

  const historyToggle = useRef<HTMLButtonElement>(null);
  const historyClose = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const media = window.matchMedia("(max-width: 900px)");
    const update = () => { setCompact(media.matches); setHistoryOpen(!media.matches); };
    update(); media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  const focusMessageRef = useRef(focusMessage);
  focusMessageRef.current = focusMessage;
  useEffect(() => {
    if (!isChat) return;
    const root = document.documentElement;
    root.classList.add("chat-viewport-lock");
    if (window.scrollY !== 0) window.scrollTo(0, 0);
    const viewport = window.visualViewport;
    let rafId = 0;
    let lastHeight = -1;
    let lastTop = -1;
    let lastWidth = Math.round(viewport ? viewport.width : window.innerWidth);
    let baselineHeight = Math.max(window.innerHeight, Math.round(viewport?.height || 0));
    let wasKbOpen = false;
    const resetBaseline = () => {
      const h = Math.round(viewport ? viewport.height : window.innerHeight);
      baselineHeight = Math.max(window.innerHeight, h);
      lastWidth = Math.round(viewport ? viewport.width : window.innerWidth);
    };
    const apply = () => {
      rafId = 0;
      const width = Math.round(viewport ? viewport.width : window.innerWidth);
      const height = Math.round(viewport ? viewport.height : window.innerHeight);
      const top = Math.round(viewport ? viewport.offsetTop : 0);
      if (Math.abs(width - lastWidth) > 80) {
        lastWidth = width;
        baselineHeight = Math.max(window.innerHeight, height);
      } else if (height > baselineHeight) {
        baselineHeight = height;
      }
      if (height !== lastHeight) {
        lastHeight = height;
        root.style.setProperty("--chat-height", `${height}px`);
      }
      if (top !== lastTop) {
        lastTop = top;
        root.style.setProperty("--chat-top", `${top}px`);
      }
      const kbOpen = compact && (baselineHeight - height) > 120;
      if (kbOpen) root.dataset.chatKeyboard = "open";
      else delete root.dataset.chatKeyboard;
      if (kbOpen && !wasKbOpen) {
        if (window.scrollY !== 0) window.scrollTo(0, 0);
        if (chatScroll.current && followBottom.current && !focusMessageRef.current) {
          chatScroll.current.scrollTop = chatScroll.current.scrollHeight;
        }
      }
      wasKbOpen = kbOpen;
    };
    const schedule = () => {
      if (!rafId) rafId = requestAnimationFrame(apply);
    };
    apply();
    viewport?.addEventListener("resize", schedule);
    viewport?.addEventListener("scroll", schedule);
    window.addEventListener("resize", schedule);
    return () => {
      if (rafId) cancelAnimationFrame(rafId);
      viewport?.removeEventListener("resize", schedule);
      viewport?.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      root.classList.remove("chat-viewport-lock");
      root.style.removeProperty("--chat-height");
      root.style.removeProperty("--chat-top");
      delete root.dataset.chatKeyboard;
    };
  }, [isChat, compact]);
  const returnFocusToHistoryToggle = useRef(false);
  const closeHistoryDrawer = useCallback(() => {
    returnFocusToHistoryToggle.current = true;
    setHistoryOpen(false);
  }, []);
  useEffect(() => {
    if (!historyOpen && returnFocusToHistoryToggle.current) {
      returnFocusToHistoryToggle.current = false;
      historyToggle.current?.focus();
    }
  }, [historyOpen]);
  useEffect(() => {
    if (!historyOpen || !compact || !isChat) return;
    historyClose.current?.focus();
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeHistoryDrawer();
    };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [historyOpen, compact, isChat, closeHistoryDrawer]);
  const [allowRegistration,setAllowRegistration]=useState(false);
  const [needsLoginCode, setNeedsLoginCode] = useState(false);
  const [accountSessionRevision, setAccountSessionRevision] = useState(0);
  useEffect(()=>{api<{allow_registration:boolean}>('/auth/options').then(o=>setAllowRegistration(o.allow_registration===true)).catch(()=>{});},[]);
  const [user, setUser] = useState<{ email: string; name?: string } | null>(null),
    [ready, setReady] = useState(false);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]),
    [wid, setWid] = useState("");
  const [accounts, setAccounts] = useState<Account[]>([]),
    [proposals, setProposals] = useState<Proposal[]>([]),
    [summary, setSummary] = useState<Summary | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]),
    [cid, setCid] = useState(""),
    [messages, setMessages] = useState<Message[]>([]),
    [jobs, setJobs] = useState<Job[]>([]);
  const [error, setError] = useState(""),
    [notice, setNotice] = useState(""),
    [busy, setBusy] = useState(false),
    [editing, setEditing] = useState<Proposal | "new" | null>(null);
  const [ledgerVersion, setLedgerVersion] = useState(0);
  const [month, setMonth] = useState(today().slice(0, 7)),
    [linkCode, setLinkCode] = useState("");
  const [chatFile, setChatFile] = useState<File | null>(null);
  const [chatPreview, setChatPreview] = useState("");
  const [chatUploadError,setChatUploadError]=useState("");
  const [draggingImage,setDraggingImage]=useState(false),[showLatest,setShowLatest]=useState(false),[copiedMessage,setCopiedMessage]=useState("");
  const [showThinking,setShowThinking]=useState(true);
  useEffect(()=>{try{const saved=localStorage.getItem('sf-show-thinking');if(saved==='0')setShowThinking(false);}catch{}},[]);
  function toggleShowThinking(){setShowThinking(old=>{const next=!old;try{localStorage.setItem('sf-show-thinking',next?'1':'0');}catch{}return next;});}
  const imageDragDepth=useRef(0),copyTimer=useRef<ReturnType<typeof setTimeout>|null>(null);
  useEffect(()=>()=>{if(copyTimer.current)clearTimeout(copyTimer.current);},[]);
  function attachChatFiles(files:File[]) {
    if(!files.length)return false;
    const problem=busy?'กำลังส่งข้อความอยู่ รอสักครู่แล้วแนบรูปอีกครั้งค่ะ':imageInputError(files);
    if(problem){setChatUploadError(problem);return false;}
    setChatUploadError('');setChatFile(files[0]);return true;
  }
  function dropChatImage(event:DragEvent<HTMLElement>) {
    if(!event.dataTransfer.types.includes('Files'))return;
    event.preventDefault();imageDragDepth.current=0;setDraggingImage(false);
    if(attachChatFiles(transferredFiles(event.dataTransfer)))composerRef.current?.focus();
  }
  async function copyAnswer(message:Message) {
    try {await navigator.clipboard.writeText(message.content.replace(/\n\nรหัสทางเลือก:\nยืนยัน [A-F0-9]{8}\n$/,''));setCopiedMessage(message.id);if(copyTimer.current)clearTimeout(copyTimer.current);copyTimer.current=setTimeout(()=>setCopiedMessage(''),2000);}
    catch {setChatUploadError('คัดลอกไม่สำเร็จ ลองเลือกข้อความแล้วคัดลอกด้วยตัวเองค่ะ');}
  }

  useEffect(() => {
    if (!chatFile) { setChatPreview(""); return; }
    const url = URL.createObjectURL(chatFile);
    setChatPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [chatFile]);
  const prevComposerScope = useRef<{ wid: string; cid: string }>({ wid: "", cid: "" });
  useEffect(() => {
    setChatFile(null);
    setChatUploadError("");
    setDraggingImage(false);
    imageDragDepth.current = 0;
    setShowLatest(false);
    setCopiedMessage("");
    const prev = prevComposerScope.current;
    const switchedWorkspace = Boolean(prev.wid && wid && prev.wid !== wid);
    const switchedRoom = Boolean(prev.cid && cid && prev.cid !== cid);
    if (switchedWorkspace || switchedRoom) {
      composerRef.current?.clear();
    }
    prevComposerScope.current = { wid, cid };
  }, [cid, wid, path]);
  useEffect(() => {
    setError("");
    setNotice("");
    setLinkCode("");
    setRenaming(false);
    setFocusMessage("");
    if (typeof window !== "undefined") window.scrollTo(0, 0);
  }, [path]);
  useEffect(() => {
    setError("");
    setNotice("");
    setLinkCode("");
  }, [wid]);
  selectedCid.current=cid;messageRows.current=messages;
  useLayoutEffect(()=>{const anchor=olderAnchor.current;if(!anchor)return;olderAnchor.current=null;if(anchor.context!==wid+cid+focusMessage)return;const element=document.getElementById('chat-message-'+anchor.id),el=chatScroll.current;if(element&&el)el.scrollTop+=element.getBoundingClientRect().top-anchor.offset;},[messages,wid,cid,focusMessage]);
  const latestMessage = messages.at(-1)?.id;
  useEffect(() => {
    if (isChat && chatScroll.current && followBottom.current && !focusMessage) chatScroll.current.scrollTop = chatScroll.current.scrollHeight;
  }, [latestMessage, cid, isChat]);
  useEffect(()=>{if(focusMessage&&messages.some(m=>m.id===focusMessage))document.getElementById("chat-message-"+focusMessage)?.scrollIntoView({block:"center"});},[focusMessage,latestMessage]);
  useEffect(() => {
    if (!isChat || !notice) return;
    const timer = setTimeout(() => setNotice(""), 5000);
    return () => clearTimeout(timer);
  }, [notice, isChat]);
  useEffect(()=>{
    if(path!=="/settings" || !user || !wid) return;
    const frame=requestAnimationFrame(()=>{const id=window.location.hash.slice(1);if(id)document.getElementById(id)?.scrollIntoView({block:"start"});});
    return()=>cancelAnimationFrame(frame);
  },[path,user,wid,workspaces]);
  useEffect(()=>{if(wid){try{sessionStorage.setItem("sf-workspace",wid);}catch{}}},[wid]);
  function selectWorkspace(id:string) {
    try {sessionStorage.setItem("sf-workspace",id);} catch {}
    setWid(id);
  }
  const base = "/workspaces/" + wid;
  const activeMonth = useRef(month);
  activeMonth.current = month;
  const activeWid = useRef(wid);
  activeWid.current = wid;
  const [temporary,setTemporary]=useState(false),[temporaryRoom,setTemporaryRoom]=useState<Conversation|null>(null);
  useEffect(()=>{setTemporaryRoom(null);},[wid]);
  useEffect(()=>{setFocusMessage('');setRenaming(false);},[wid]);
  const selectedRoom=temporaryRoom?.id===cid?temporaryRoom:conversations.find(c=>c.id===cid);
  const requestedConsumed=useRef('');
  useEffect(()=>{
    if(!isChat)return;
    const requested=new URLSearchParams(searchKey).get('conversation')||'';
    const token=`${wid}:${searchKey}`;
    if(!requested||requestedConsumed.current===token)return;
    if(conversations.some(c=>c.id===requested)){
      requestedConsumed.current=token;
      selectedCid.current=requested;
      setCid(requested);
    }
  },[isChat,wid,searchKey,conversations]);
  const lastWorkspaceApplied=useRef('');
  const loadWorkspaces = useCallback(async () => {
    const list = await api<Workspace[]>("/workspaces");
    setWorkspaces(list);
    const requestedWorkspace=new URLSearchParams(window.location.search).get("workspace")||"";
    let preferred="";
    try {preferred=requestedWorkspace||sessionStorage.getItem("sf-workspace")||"";} catch {}
    setWid((old) => {
      if (requestedWorkspace && list.some((w) => w.id === requestedWorkspace) && lastWorkspaceApplied.current !== requestedWorkspace) {
        lastWorkspaceApplied.current = requestedWorkspace;
        return requestedWorkspace;
      }
      return list.some((w) => w.id === old) ? old : list.some((w) => w.id === preferred) ? preferred : list[0]?.id || "";
    });
  }, []);
  useEffect(() => {
    const requestedWorkspace = new URLSearchParams(searchKey).get("workspace") || "";
    if (!requestedWorkspace || !workspaces.length) return;
    if (workspaces.some((w) => w.id === requestedWorkspace) && lastWorkspaceApplied.current !== requestedWorkspace) {
      lastWorkspaceApplied.current = requestedWorkspace;
      selectWorkspace(requestedWorkspace);
    }
  }, [searchKey, workspaces]);
  useEffect(()=>{
    if(!user)return;
    let lastFetch=0;
    const update=()=>{const nowTs=Date.now();if(nowTs-lastFetch<2000)return;lastFetch=nowTs;loadWorkspaces().catch(()=>{});};
    const visible=()=>{if(document.visibilityState==='visible')update();};
    const timer=setInterval(visible,30000);
    window.addEventListener('focus',update);document.addEventListener('visibilitychange',visible);
    return()=>{clearInterval(timer);window.removeEventListener('focus',update);document.removeEventListener('visibilitychange',visible);};
  },[user,loadWorkspaces]);
  const refresh = useCallback(async (lightChat = false) => {
    if (!wid) return;
    const b = "/workspaces/" + wid;
    if (lightChat) {
      const [a, c, j] = await Promise.all([
        api<Account[]>(b + "/accounts"),
        api<Conversation[]>(b + "/conversations"),
        api<Job[]>(b + "/jobs"),
      ]);
      if (activeWid.current !== wid) return;
      setAccounts(a);
      setConversations(c);
      setJobs(j);
      return;
    }
    const [a, p, s, c, j] = await Promise.all([
      api<Account[]>(b + "/accounts"),
      api<Proposal[]>(b + "/proposals"),
      api<Summary>(b + "/dashboard?month=" + month),
      api<Conversation[]>(b + "/conversations"),
      api<Job[]>(b + "/jobs"),
    ]);
    if (activeWid.current !== wid || activeMonth.current !== month) return;
    setAccounts(a);
    setProposals(p);
    setSummary(s);
    setConversations(c);
    setJobs(j);
  }, [wid, month]);
  useEffect(() => {
    setUnauthorizedHandler(() => {
      try { sessionStorage.removeItem("sf-workspace"); } catch {}
      requestedConsumed.current = '';
      lastWorkspaceApplied.current = '';
      setUser(null);
      setWorkspaces([]);
      setWid("");
      setEditing(null);
    });
    return () => setUnauthorizedHandler(null);
  }, []);
  useEffect(() => {
    api<{ email: string; name?: string }>("/auth/me", undefined, "GET", true)
      .then(async (u) => {
        setUser(u);
        await loadWorkspaces();
      })
      .catch(() => {})
      .finally(() => setReady(true));
  }, [loadWorkspaces]);
  useEffect(() => {
    setCid("");
    setMessages([]);
    setLinkCode("");
    setAccounts([]);
    setProposals([]);
    setSummary(null);
    setConversations([]);
    setJobs([]);
    setEditing(null);
  }, [wid]);
  useEffect(() => {
    refresh().catch((e) => {setError(e.message);loadWorkspaces().catch(()=>{});});
  }, [refresh,loadWorkspaces]);
  async function loadChat(room:string,replace=false,focusOverride?:string){
    const activeFocus=focusOverride!==undefined?focusOverride:focusMessage;
    const context=wid+room+activeFocus;
    if(activeFocus){
      const rows=await api<Message[]>(base+'/conversations/'+room+'/messages?focus_id='+encodeURIComponent(activeFocus));
      if(liveContext.current===context){setMessages(rows);setHasOlder(false);}return;
    }
    const last=!replace?messageRows.current.at(-1)?.id:undefined;
    const data=await api<{items:Message[];has_older:boolean;pending_action?:PendingAction|null;clarification?:ClarificationState|null}>(base+'/conversations/'+room+'/messages/page'+(last?'?after='+last:''));
    if(selectedCid.current!==room||activeWid.current!==wid||liveContext.current!==context)return;
    setPendingAction(data.pending_action||null);
    setClarification(data.clarification||null);
    if(replace||!last){setMessages(data.items);setHasOlder(data.has_older);}else setMessages(old=>{const known=new Set(old.map(m=>m.id));return [...old,...data.items.filter(m=>!known.has(m.id))];});
  }
  async function loadOlder(){
    const first=messageRows.current[0]?.id,room=cid,context=wid+cid+focusMessage;
    if(!first||!hasOlder||olderLock.current||focusMessage)return;
    olderLock.current=true;setLoadingOlder(true);
    try{
      const data=await api<{items:Message[];has_older:boolean}>(base+'/conversations/'+room+'/messages/page?before='+first);
      if(liveContext.current!==context)return;
      const element=document.getElementById('chat-message-'+first);
      if(element)olderAnchor.current={id:first,offset:element.getBoundingClientRect().top,context};
      setHasOlder(data.has_older);
      setMessages(old=>{const known=new Set(old.map(m=>m.id));return [...data.items.filter(m=>!known.has(m.id)),...old];});
    }catch(e){if(liveContext.current===context)setError((e as Error).message);}finally{olderLock.current=false;setLoadingOlder(false);}
  }
  const [pendingAction,setPendingAction]=useState<PendingAction|null>(null);
  const [clarification,setClarification]=useState<ClarificationState|null>(null);
  useEffect(()=>{
    if(skipNextRoomLoad.current && skipNextRoomLoad.current===wid+':'+cid && !focusMessage){
      skipNextRoomLoad.current='';
      return;
    }
    setMessages([]);setHasOlder(false);setPendingAction(null);setClarification(null);followBottom.current=true;
    if(wid&&cid)loadChat(cid,true).catch(e=>{if(selectedCid.current===cid)setError(e.message);});
  },[wid,cid,focusMessage]);
  const liveContext=useRef('');liveContext.current=wid+cid+focusMessage;
  const {draft:liveDraft,completedThoughts,streamNotice,stopPreview,streamConnected}=useChatStream(wid,cid,isChat&&!focusMessage,messages.filter(m=>m.role==='assistant').at(-1)?.id||'',async()=>{await loadChat(cid);await refresh(true);});
  useLayoutEffect(()=>{const el=chatScroll.current;if(el&&liveDraft&&followBottom.current&&!focusMessage)el.scrollTop=el.scrollHeight;},[liveDraft?.text,liveDraft?.thought,focusMessage]);
  const [stoppingJob,setStoppingJob]=useState('');
  const chatJob=jobs.find(j=>j.conversation_id===cid);
  const activeJob=chatJob?.status==='pending'?chatJob.id:liveDraft?.job;
  const chatPending=Boolean(activeJob);
  const stopping=Boolean(activeJob&&(chatJob?.stopping||stoppingJob===wid+':'+cid+':'+activeJob));
  async function stopAI(){
    const job=activeJob,context=wid+':'+cid;if(!job||stopping)return;
    setStoppingJob(context+':'+job);setError('');
    try{const result=await api<{status:string}>(base+'/conversations/'+cid+'/jobs/'+job+'/stop',{});if(activeWid.current+':'+selectedCid.current!==context)return;
      if(result.status==='stopping'||result.status==='cancelled'){stopPreview(job);setJobs(old=>old.map(j=>j.id===job?{...j,stopping:result.status==='stopping',status:result.status==='cancelled'?'cancelled':j.status}:j));}
      if(result.status!=='stopping'){await loadChat(cid);await refresh();}
    }catch(e){if(activeWid.current+':'+selectedCid.current===context)setError((e as Error).message);}
    finally{setStoppingJob(old=>old===context+':'+job?'':old);}
  }
  async function decideAction(actionId:string,decision:'confirm'|'cancel'){
    if(!cid)return;
    await run(async()=>{
      await api(base+'/conversations/'+cid+'/actions/'+actionId+'/'+decision,{});
      await loadChat(cid);
      await refresh();
    });
  }
  async function updateAction(actionId:string,body:DraftPatchBody){
    if(!cid)return;
    const scopeKey=wid+':'+cid;
    setBusy(true);setError('');
    try{
      const result=await api<{pending_action:PendingAction|null}>(base+'/conversations/'+cid+'/actions/'+actionId,body,'PATCH');
      if(activeWid.current+':'+selectedCid.current!==scopeKey)return;
      setPendingAction(result.pending_action||null);
      try { await loadChat(cid); } catch {}
    }finally{
      setBusy(false);
    }
  }
  async function pickChoice(choice:string){
    if(!cid)return;
    await run(async()=>{
      await api(base+'/conversations/'+cid+'/messages',{text:choice});
      await loadChat(cid);
      await refresh();
    });
  }
  const hasPendingJobs = jobs.some((j) => j.status === "pending");
  const hasLiveDraft = Boolean(liveDraft);
  useEffect(() => {
    // If a fast BLPOP worker finished before EventSource connected (e.g. brand-new room),
    // immediately reconcile once SSE reports ready so the UI never misses an early `done` event.
    if (path === "/assistant" && cid && streamConnected && hasPendingJobs) {
      void Promise.all([loadChat(cid), refresh()]).catch(() => {});
    }
  }, [path, cid, streamConnected, hasPendingJobs, refresh]);
  useEffect(() => {
    // Eliminate permanent 2.5s idle polling when no jobs are active!
    // Poll only while jobs/drafts are actively running (2.5s without SSE, 4s safety net with SSE), or on /inbox.
    const needsChatPoll = path === "/assistant" && Boolean(cid) && (hasPendingJobs || (hasLiveDraft && (!streamConnected || Boolean(streamNotice))));
    const needsOtherPoll = (path !== "/assistant" && hasPendingJobs) || path === "/inbox";
    if (!needsChatPoll && !needsOtherPoll) return;
    let cancelled = false;
    const interval = path === "/inbox" && !hasPendingJobs ? 10000 : (streamConnected && path === "/assistant" ? 4000 : 2500);
    const timer = setInterval(async () => {
      try {
        await refresh(path === "/assistant");
        if (cid && path === "/assistant" && !cancelled) await loadChat(cid);
      } catch {}
    }, interval);
    return () => { cancelled = true; clearInterval(timer); };
  }, [hasPendingJobs, hasLiveDraft, streamConnected, streamNotice, refresh, cid, base, path, focusMessage]);
  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : "เกิดข้อผิดพลาด");
    } finally {
      setBusy(false);
    }
  }
  async function login(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    await run(async () => {
      const u = await signInWithPassword({email: String(form.get('email')), password: String(form.get('password')),
        code: String(form.get('code') || '')}).catch(error => {
        setNeedsLoginCode(error instanceof LoginError && error.needsCode);
        throw error;
      });
      setNeedsLoginCode(false);
      setUser(u);
      await loadWorkspaces();
    });
  }
  async function newChat() {
    setFocusMessage("");setRenaming(false);composerRef.current?.clear();
    await run(async () => {
      const c = await api<Conversation>(base + "/conversations", {
        title: "บทสนทนา " + new Date().toLocaleDateString("th-TH"),
        temporary,
      });
      setTemporaryRoom(c.temporary?c:null);
      setCid(c.id);
      setMessages([]);
      if (compact) setHistoryOpen(false);
      composerRef.current?.focus();
      await refresh(true);
    });
  }
  async function sendText(text: string): Promise<boolean> {
    if (busy) return false;
    setFocusMessage("");setRenaming(false);
    if (!text && !chatFile) return false;
    // These commands are handled synchronously by the backend, never by a model.
    // A receipt/chat job elsewhere in the workspace must not lock confirmation.
    const reviewControl = !chatFile && isReviewCommand(text);
    if (chatPending && !reviewControl) {
      setNotice("กำลังเตรียมคำตอบอยู่ แต่ยังพิมพ์ ยืนยัน ยกเลิก หรือ ทวนอีกที ได้ค่ะ");
      return false;
    }
    let ok = false;
    await run(async () => {
      let room = cid||selectedCid.current;
      const requested=new URLSearchParams(window.location.search).get('conversation');
      const reqToken=`${wid}:${window.location.search.replace(/^\?/,'')}`;
      if(!room&&requested&&requestedConsumed.current!==reqToken){
        if(!conversations.some(c=>c.id===requested)){const rooms=await api<Conversation[]>(base+'/conversations');if(!rooms.some(c=>c.id===requested))throw new Error('ไม่พบห้องสนทนานี้ในพื้นที่ที่เลือก');}
        requestedConsumed.current=reqToken;room=requested;
      }
      if (!room) {
        const c = await api<Conversation>(base + "/conversations", { temporary });
        setTemporaryRoom(c.temporary?c:null);
        room = c.id;
      }
      if (chatFile) {
        const upload = new FormData();
        upload.append("file", chatFile);
        upload.append("text", text);
        const queued=await api<{job_id:string|null}>(base + "/conversations/" + room + "/images", upload);
        if(queued.job_id)setJobs(old=>[{id:queued.job_id!,status:"pending",error:null,conversation_id:room},...old.filter(j=>j.id!==queued.job_id)]);
        setChatFile(null);
        setNotice("ส่งรูปแล้ว ผู้ช่วยจะอ่านพร้อมข้อความของคุณ แล้วทวนให้ยืนยันในแชท");
      } else {
        const queued=await api<{job_id:string|null}>(base + "/conversations/" + room + "/messages", { text, review_message_id: messages.filter(m=>m.role==='assistant').at(-1)?.id });
        if(queued.job_id)setJobs(old=>[{id:queued.job_id!,status:"pending",error:null,conversation_id:room},...old.filter(j=>j.id!==queued.job_id)]);
      }
      const switchedRoom = room !== cid;
      if (switchedRoom) skipNextRoomLoad.current = wid + ':' + room;
      setCid(room);
      followBottom.current=true;selectedCid.current=room;
      liveContext.current=wid+room;
      await Promise.all([loadChat(room,switchedRoom,''), refresh(true)]);
      ok = true;
    });
    return ok;
  }
  async function captureInbox(text:string,file:File|null) {
    let success=false;
    await run(async()=>{
      if(file){
        const form=new FormData();form.append("file",file);form.append("text",text);
        const result=await api<{queued:boolean;reused:boolean}>(base+"/attachments",form);
        setNotice(result.reused?"รูปนี้อยู่ในคิวหรือมีร่างแล้ว ไม่เรียก AI ซ้ำ ตรวจรายการด้านล่างได้เลย":result.queued?"ส่งรูปและรายละเอียดแล้ว กำลังเตรียมร่างให้ตรวจ":"รูปนี้เคยตรวจสอบแล้ว ไม่สร้างรายการซ้ำ");
      }else{await api(base+"/capture",{text});setNotice("ส่งเข้าคิวแล้ว ตรวจร่างด้านล่างก่อนยืนยัน");}
      success=true;await refresh();
    });
    return success;
  }
  async function logout() {
    await run(async () => {
      await api("/auth/logout", {});
      clearVault();
      try { sessionStorage.removeItem("sf-workspace"); } catch {}
      requestedConsumed.current = '';
      lastWorkspaceApplied.current = '';
      setWorkspaces([]);
      setUser(null);
      setWid("");
    });
  }
  const pending = proposals.filter((p) => p.status === "pending");
  if (!ready)
    return <main className="loading">กำลังเปิดพื้นที่การเงินของคุณ…</main>;
  if (!user)
    return (
      <main className="auth">
        <div className="auth-card">
          <div className="brand-mark">
            <ChartNoAxesCombined size={26} />
          </div>
          <p className="eyebrow">YOUR MONEY. YOUR SPACE.</p>
          <h1>Smart Finance</h1>
          <p className="muted">เริ่มดูแลการเงิน ในพื้นที่ส่วนตัวของคุณ</p>
          <form onSubmit={login}>
            <label>
              อีเมล
              <input
                name="email"
                type="email"
                autoComplete="username"
                onChange={() => setNeedsLoginCode(false)}
                required
              />
            </label>
            <label>
              รหัสผ่าน
              <input
                name="password"
                type="password"
                autoComplete="current-password"
                required
                maxLength={200}
              />
            </label>
            {needsLoginCode && <SecondFactorInput/>}
            <Button disabled={busy} className="w-full">
              {busy ? "กำลังเข้าสู่ระบบ…" : "เข้าสู่ระบบ"}
              <ArrowUpRight size={17} />
            </Button>
          </form>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <Link className="members-join" href="/forgot-password">ลืมรหัสผ่าน?</Link>
          {allowRegistration&&<Link className="members-join" href="/register">ยังไม่มีบัญชี? สมัครใช้งาน <ArrowUpRight size={16}/></Link>}
          <Link className="members-join" href="/join">มีรหัสเชิญ? สร้างบัญชีหรือเข้าร่วมพื้นที่ <ArrowUpRight size={16}/></Link>
          <p className="privacy-note">
            <ShieldCheck size={16} /> Self-hosted · {allowRegistration?"สร้างพื้นที่ส่วนตัวได้ด้วยตัวเอง":"สมัครผ่านคำเชิญจากผู้ดูแล"}
          </p>
          <p className="muted small">
            {allowRegistration?"แต่ละบัญชีมีพื้นที่การเงินส่วนตัวของตัวเอง":"ครั้งแรก: สร้างผู้ใช้ตามขั้นตอนใน README บนเซิร์ฟเวอร์"}
          </p>
        </div>
      </main>
    );
  return (
    <div className={isChat ? "shell assistant-shell" : "shell finance-shell"}>
      {!isChat && <a className="skip-link" href="#main-content">ข้ามไปเนื้อหาหลัก</a>}
      {!isChat && <aside className="sidebar">
        <Link href="/" className="brand">
          <span className="brand-mark">
            <ChartNoAxesCombined size={22} />
          </span>
          <span>
            Smart Finance<small>พื้นที่การเงินส่วนตัว</small>
          </span>
        </Link>
        <label className="workspace-label">
          WORKSPACE
          <select
            aria-label="เลือก workspace"
            value={wid}
            onChange={(e) => selectWorkspace(e.target.value)}
          >
            {workspaces.map((w) => (
              <option key={w.id} value={w.id}>
                {w.name}
              </option>
            ))}
          </select>
        </label>
        <nav aria-label="เมนูหลัก">
          {[{label:'ใช้ทุกวัน',paths:['/','/transactions','/insights','/assistant','/inbox']},{label:'วางแผนและจัดการ',paths:['/budgets','/goals','/recurring','/accounts','/categories']},{label:'พื้นที่ของคุณ',paths:['/workspaces','/members','/settings']}].map(group=><div className="nav-group" key={group.label}><span>{group.label}</span>{group.paths.map(href=>{const n=nav.find(n=>n.path===href)!;return <Link key={n.path} href={n.path} aria-current={(path===n.path||(n.path==='/settings'&&path==='/ai-settings'))?'page':undefined} className={'nav-item'+((path===n.path||(n.path==='/settings'&&path==='/ai-settings'))?' active':'')}><n.icon size={19}/>{n.label}{n.path==='/inbox'&&pending.length>0&&<span className="count">{pending.length}</span>}</Link>;})}</div>)}
        </nav>
        <div className="sidebar-bottom">
          <Link href="/services" aria-current={path==="/services"?"page":undefined} className={"nav-item pinned-services"+(path==="/services"?" active":"")}><Grid2X2 size={19}/>บริการทั้งหมด</Link>
          <div className="local-badge">
            <ShieldCheck size={16} /> ข้อมูลอยู่บนเซิร์ฟเวอร์ของคุณ
          </div>
          <div className="profile">
            <span className="avatar">{(user.name || user.email)[0].toUpperCase()}</span>
            <span className="profile-name">
              {user.name || user.email}
              <small>บัญชีส่วนตัว</small>
            </span>
            <button aria-label="ออกจากระบบ" onClick={logout}>
              <LogOut size={17} />
            </button>
          </div>
        </div>
      </aside>}
      <main id="main-content" className="main">
        {!isChat && <header className="topbar">
          <Link href="/" className="mobile-brand"><span className="brand-mark"><ChartNoAxesCombined size={20} /></span><strong>Smart Finance</strong></Link>
          <span className="muted">
            พื้นที่ของคุณ <ChevronRight size={14} />{" "}
            <span className="text-slate-700">
              {(path==="/ai-settings"?"ตั้งค่า AI":nav.find((n) => n.path === path)?.label) || "ภาพรวม"}
            </span>
          </span>
          <div className="topbar-actions">
            <select aria-label="เลือก workspace บนมือถือ" className="mobile-workspace" value={wid} onChange={(e) => selectWorkspace(e.target.value)}>{workspaces.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select>
            <span className="status-dot">พื้นที่ส่วนตัว</span>
            <Link href="/settings" className="icon-button" aria-label="ตั้งค่า"><Settings size={21} /></Link>
          </div>
          <button
            className="mobile-logout"
            aria-label="ออกจากระบบ"
            onClick={logout}
          >
            <LogOut size={16} />
          </button>
        </header>}
        <div className={isChat ? "content assistant-content" : "content"}>
          {error && (
            <div className="error" role="alert">
              {error}
              <button aria-label="ปิดข้อผิดพลาด" onClick={() => setError("")}>
                <X size={16} />
              </button>
            </div>
          )}
          {notice && (
            <div className="notice" role="status">
              {notice}
            </div>
          )}
          {!isChat && <div className="page-heading">
            <div>
              <p className="eyebrow">
                {path === "/" ? "YOUR EVERYDAY FINANCES" : "SMART FINANCE"}
              </p>
              <h1>
                {path === "/"
                  ? "การเงินของคุณ"
                  : (path==="/ai-settings"?"ตั้งค่า AI":nav.find((n) => n.path === path)?.label)}
              </h1>
              <p className="muted">
                {path === "/"
                  ? "รู้ว่าเงินอยู่ที่ไหน และใช้ไปกับอะไร"
                  : path === "/insights"
                      ? "ดูว่าเงินไปกับอะไร เปรียบเทียบ และมองแนวโน้มได้ง่าย ๆ"
                    : path === "/services"
                      ? "ทุกบริการของคุณ เลือกใช้งานได้จากที่เดียว"
                    : path === "/accounts"
                      ? "เงินของคุณอยู่ที่ไหน ดูยอดและจัดการบัญชีที่นี่"
                    : path === "/budgets"
                      ? "วางแผนรายเดือน แล้วติดตามยอดใช้จริงตามหมวด"
                    : path === "/members"
                      ? "พื้นที่ร่วมกัน กับสิทธิ์ที่คุณจัดการได้"
                    : path === "/recurring"
                      ? "ให้ระบบช่วยจำ แล้วคุณตรวจสอบก่อนบันทึก"
                    : path === "/goals"
                      ? "ค่อย ๆ เก็บ เพื่อสิ่งที่สำคัญกับคุณ"
                    : path === "/categories"
                      ? "แยกรายรับและรายจ่าย ให้เห็นว่าเงินไปกับอะไร"
                    : path === "/inbox"
                      ? "ทุกข้อเสนอจะรอให้คุณตรวจสอบและยืนยันก่อนบันทึก"
                      : "ข้อมูลจริงจาก workspace ที่คุณเลือก"}
              </p>
            </div>
            {!["/imports","/ai-settings","/insights","/budgets","/goals","/recurring","/members","/workspaces"].includes(path) && <Button onClick={() => {
              if(["/accounts","/categories"].includes(path)) {document.getElementById("management-create")?.scrollIntoView({block:"center"});document.querySelector<HTMLInputElement>("#management-create input")?.focus({preventScroll:true});}
              else setEditing("new");
            }} disabled={!wid}>
              <Plus size={17} />
              {path==="/categories"?"เพิ่มหมวดหมู่":path==="/accounts"?"เพิ่มบัญชี":"เพิ่มรายการ"}
            </Button>}
          </div>}
          {path === "/workspaces" && <WorkspaceManager onChanged={loadWorkspaces} onSelect={id=>{try{sessionStorage.setItem('sf-workspace',id);}catch{}setWid(id);}}/>}
          {!wid&&path!=="/workspaces"&&<section className="panel report-empty"><h2>ยังไม่มีพื้นที่ที่กำลังใช้งาน</h2><p>สร้างพื้นที่ใหม่ หรือกู้คืนพื้นที่จากคลังได้ ข้อมูลบัญชีผู้ใช้ของคุณยังอยู่</p><Link href="/workspaces">ไปจัดการพื้นที่ทำงาน <ArrowUpRight size={16}/></Link></section>}
          {path === "/" && wid && <DashboardView summary={summary?.month===month?summary:null} month={month} onMonthChange={setMonth} />}
          {path === "/imports" && wid && <StatementImportPage key={wid} wid={wid} accounts={accounts} onChanged={refresh}/>}
          {path === "/insights" && wid && <InsightsPage key={wid} wid={wid} accounts={accounts} refreshKey={ledgerVersion}/>}
          {path === "/transactions" && wid && <TransactionsExplorer key={wid} wid={wid} accounts={accounts} refreshKey={ledgerVersion} onChanged={() => { setLedgerVersion(v => v + 1); refresh(); }} />}
          {path === "/budgets" && wid && <BudgetsPage key={wid+month} wid={wid} accounts={accounts} month={month} onMonthChange={setMonth}/>}
          {path === "/members" && wid && <MembersPage key={wid} wid={wid} owner={workspaces.find(w=>w.id===wid)?.role==="owner"} onChanged={loadWorkspaces}/>}
          {path === "/recurring" && wid && <RecurringPage key={wid} wid={wid} accounts={accounts} onGenerated={refresh}/>}
          {path === "/goals" && wid && <GoalsPage key={wid} wid={wid}/>}
          {path === "/services" && wid && <ServicesHub accounts={accounts} pending={pending.length} owner={workspaces.find(w=>w.id===wid)?.role==="owner"} onAdd={()=>setEditing("new")} />}
          {(path === "/accounts" || path === "/categories") && wid && <AccountManager key={path+wid} accounts={accounts} categories={path==="/categories"} busy={busy} onCreate={async data=>{
            let success=false;
            await run(async()=>{await api(base+"/accounts",data); await refresh();setNotice(path==="/categories"?"เพิ่มหมวดหมู่เรียบร้อยแล้ว":"เพิ่มบัญชีเรียบร้อยแล้ว");success=true;});
            return success;
          }}/>}
          {path === "/inbox" && wid && <AIInbox key={wid} base={base} drafts={pending} jobs={jobs} busy={busy} onSubmit={captureInbox} onReview={p=>setEditing(p as Proposal)} onReject={id=>run(async()=>{await api(base+"/proposals/"+id+"/reject",{});await refresh();})} onRefresh={()=>run(refresh)} onManual={()=>setEditing("new")}/>}
          {isChat && wid && (
            <div className={"chat-layout" + (historyOpen ? " history-open" : "")}>
              {historyOpen && compact && <button className="history-scrim" aria-label="ปิดประวัติการสนทนา" onClick={closeHistoryDrawer} />}
              <aside id="chat-history" className="chat-history" aria-label="ประวัติการสนทนา" role={compact ? "dialog" : undefined} aria-modal={compact ? true : undefined} onKeyDown={(e) => {
                if (!compact || e.key !== "Tab") return;
                const items = Array.from(e.currentTarget.querySelectorAll<HTMLElement>('a[href],button:not([disabled]),input:not([disabled]),textarea:not([disabled]),select:not([disabled]),summary,[tabindex="0"]')).filter((el) => el.getClientRects().length);
                const first = items[0], last = items.at(-1);
                if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus(); }
                else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
              }}>
                <div className="history-brand"><span className="brand-mark"><Sparkles size={21} /></span><strong>Finance AI</strong><button ref={historyClose} className="icon-button" aria-label="ปิดประวัติ" onClick={closeHistoryDrawer}><X size={20} /></button></div>
                <Link href="/" className="back-finance"><ArrowLeft size={17} /> กลับหน้าการเงิน</Link>
                <div className="chat-mode-picker"><span>สำหรับบทสนทนาใหม่</span><div role="group" aria-label="ประเภทแชทใหม่"><button type="button" aria-pressed={!temporary} onClick={()=>setTemporary(false)}><MessageSquare size={16}/>เก็บประวัติ</button><button type="button" aria-pressed={temporary} onClick={()=>setTemporary(true)}><Ghost size={16}/>ชั่วคราว</button></div><p>{temporary?'ไม่อยู่ในประวัติ · หมดอายุใน 24 ชม.':'เก็บไว้ในประวัติ สำหรับคุยต่อ'}</p></div>
                <Button className="new-chat" disabled={busy} onClick={newChat}><Plus size={19} /> บทสนทนาใหม่</Button>
                <ChatHistory key={wid} wid={wid} selected={cid} revision={JSON.stringify(conversations.map(c=>[c.id,c.title]))} onSelect={c=>{setTemporaryRoom(null);setRenaming(false);setMessages([]);setFocusMessage(c.message_id||'');setCid(c.id);if(compact)setHistoryOpen(false);}}/>
                <div className="history-settings"><div className="history-utilities"><AssistantHistory key={wid} wid={wid}/><Link href="/ai-settings" className="icon-button" aria-label="ตั้งค่า AI และความเป็นส่วนตัว" title="ตั้งค่า AI"><Settings size={18}/></Link></div>
                  <label>Workspace<select aria-label="เลือก workspace ในแชท" value={wid} onChange={(e) => { selectWorkspace(e.target.value); if (compact) setHistoryOpen(false); }}>{workspaces.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select></label>
                  <div className="history-room-tools">{cid&&!selectedRoom?.temporary&&<button title="เปลี่ยนชื่อบทสนทนา" className="rename-chat" onClick={()=>{setRoomTitle(selectedRoom?.title||'');setRenaming(true);if(compact)setHistoryOpen(false);}}><Pencil size={16}/>เปลี่ยนชื่อบทสนทนา</button>}
                  {cid && <button className="delete-chat" onClick={() => run(async () => { await api(base + "/conversations/" + cid, undefined, "DELETE"); setCid(""); setMessages([]); await refresh(); })}><Trash2 size={16} /> ลบบทสนทนานี้</button>}
                  </div>
                </div>
              </aside>
              <section className={"chat"+(draggingImage?" image-dragging":"")} inert={Boolean(compact && historyOpen) || undefined} onDragEnter={e=>{if(e.dataTransfer.types.includes('Files')){e.preventDefault();imageDragDepth.current++;setDraggingImage(true);}}} onDragOver={e=>{if(e.dataTransfer.types.includes('Files')){e.preventDefault();e.dataTransfer.dropEffect='copy';}}} onDragLeave={e=>{if(e.dataTransfer.types.includes('Files')){imageDragDepth.current=Math.max(0,imageDragDepth.current-1);if(!imageDragDepth.current)setDraggingImage(false);}}} onDrop={dropChatImage}>
                {draggingImage&&<div className="chat-drop-overlay" role="status"><Paperclip size={30}/><strong>วางรูปที่นี่</strong><span>ดูตัวอย่างก่อนส่ง · ครั้งละ 1 รูป</span></div>}
                <header className="chat-topbar">
                  <div><Link href="/" className="icon-button chat-back" aria-label="กลับหน้าการเงิน"><ArrowLeft size={21} /></Link><button ref={historyToggle} className="icon-button" aria-label="เปิดประวัติการสนทนา" aria-expanded={historyOpen} aria-controls="chat-history" onClick={() => setHistoryOpen(!historyOpen)}><Menu size={22} /></button><strong>Finance AI<span>{workspaces.find(w=>w.id===wid)?.name || 'ผู้ช่วยการเงินของคุณ'}</span></strong></div>
                  <div><button type="button" className={"thinking-toggle"+(showThinking?" is-active":"")} aria-pressed={showThinking} aria-label={showThinking?"ซ่อนวิธีคิดของ AI":"แสดงวิธีคิดของ AI"} title={showThinking?"ซ่อนกล่องวิธีคิดของ AI":"แสดงกล่องวิธีคิดของ AI"} onClick={toggleShowThinking}><Brain size={15}/><span>วิธีคิด</span></button><span className={"privacy-pill"+((selectedRoom?.temporary||(!cid&&temporary))?" is-temporary":"")}>{(selectedRoom?.temporary||(!cid&&temporary))?<><Ghost size={15}/>ชั่วคราว</>:<><MessageSquare size={15}/>เก็บประวัติ</>}</span><button className="icon-button" aria-label="เริ่มบทสนทนาใหม่" disabled={busy} onClick={newChat}><Plus size={23} /></button></div>
                </header>
                {renaming&&<form className="chat-rename-form" onSubmit={e=>{e.preventDefault();run(async()=>{await api(base+'/conversations/'+cid+'/rename',{title:roomTitle.trim()});setRenaming(false);await refresh();});}}><label>ชื่อบทสนทนา<input aria-label="ชื่อบทสนทนา" value={roomTitle} onChange={e=>setRoomTitle(e.target.value)} maxLength={100} required autoFocus disabled={busy}/></label><Button type="submit" size="sm" disabled={busy||!roomTitle.trim()}>บันทึกชื่อ</Button><button className="icon-button" aria-label="ยกเลิกเปลี่ยนชื่อแชท" type="button" disabled={busy} onClick={()=>setRenaming(false)}><X size={18}/></button></form>}
                {focusMessage&&<div className="chat-focus-banner"><span>ส่วนของบทสนทนาที่ตรงคำค้น</span><button onClick={()=>setFocusMessage('')}>ดูข้อความล่าสุด</button></div>}
                {selectedRoom?.temporary&&<div className="temporary-banner" role="status"><span>แชทชั่วคราว · หมดอายุใน 24 ชม. แล้วระบบทยอยล้าง รูปที่เข้า Inbox จะยังอยู่</span><button disabled={busy} onClick={()=>run(async()=>{await api(base+'/conversations/'+cid,undefined,'DELETE');setCid('');setMessages([]);setTemporaryRoom(null);await refresh();})}>จบและล้างแชท</button></div>}<div className="messages" role="log" aria-label="ข้อความในบทสนทนา" aria-live="off" ref={chatScroll} onWheel={e=>{if(e.deltaY<0)followBottom.current=false;}} onTouchMove={()=>{followBottom.current=false;}} onScroll={()=>{const el=chatScroll.current;if(el){followBottom.current=el.scrollHeight-el.scrollTop-el.clientHeight<=24;setShowLatest(el.scrollHeight-el.scrollTop-el.clientHeight>180);if(el.scrollTop<64)loadOlder();}}}>
                  <div className={"message-stream"+(!messages.length&&!liveDraft?" welcome-stream":"")}>
                    {hasOlder&&!focusMessage&&<button className="load-older-chat" disabled={loadingOlder} onClick={loadOlder}>{loadingOlder?'กำลังโหลดข้อความเก่า…':'โหลดข้อความก่อนหน้า'}</button>}
                    {messages.length ? messages.map((m) => <div id={"chat-message-"+m.id} className={"message " + m.role+(focusMessage===m.id?" search-focus":"")} key={m.id}>
                      <span className="message-author">{m.role === "user" ? "คุณ" : <><Sparkles size={17} /> Finance AI{m.content&&<button className="copy-chat-answer" type="button" aria-label={copiedMessage===m.id?"คัดลอกคำตอบแล้ว":"คัดลอกคำตอบ"} title="คัดลอกคำตอบ" onClick={()=>void copyAnswer(m)}>{copiedMessage===m.id?<><Check size={15}/><span>คัดลอกแล้ว</span></>:<Copy size={15}/>}</button>}</>}</span>
                      {m.attachment_id && <a href={"/api" + base + "/attachments/" + m.attachment_id} target="_blank" rel="noreferrer"><img className="chat-image" src={"/api" + base + "/attachments/" + m.attachment_id} alt="รูปที่แนบในบทสนทนา" loading="lazy" decoding="async" onLoad={() => { const el = chatScroll.current; if (el && followBottom.current && !focusMessage) el.scrollTop = el.scrollHeight; }} /></a>}
                      {m.role === "assistant" && showThinking && completedThoughts[m.id] && <details className="chat-thinking"><summary><Brain size={14} /> ดูวิธีคิด</summary><pre className="chat-thinking-body">{completedThoughts[m.id]}</pre></details>}
                      {m.content && <ChatMarkdown text={m.role==='assistant'?m.content.replace(/\n\nรหัสทางเลือก:\nยืนยัน [A-F0-9]{8}\n$/,''):m.content}/>}
                      {m.role==='assistant'&&<ChatEvidence wid={wid} items={m.references}/>}
                      {m.role === "assistant" && m.content.includes("AI Inbox") && <Link className="inbox-result" href="/inbox">เปิด AI Inbox เพื่อตรวจสอบ <ArrowUpRight size={16} /></Link>}
                    </div>) : liveDraft ? null : <div className="chat-welcome">
                      <div className="ai-orb"><Sparkles size={32} /></div><p className="eyebrow">ผู้ช่วยการเงินของคุณ</p><h1>วันนี้ อยากคุย<br className="mobile-break" />เรื่องอะไร?</h1><p className="muted">มองภาพรวมเงินของคุณ หรือส่งสลิป<br />ให้ช่วยเตรียมรายการและยืนยันที่นี่</p>
                      <div className="chat-suggestions">{[{icon: Wallet, text: "ตอนนี้ฉันมีเงินเท่าไร?", detail: "ดูยอดสะสมจากบัญชีของคุณ"}, {icon: Paperclip, text: "อยากบันทึกจากสลิป", detail: "แนบรูป แล้วตรวจร่างก่อนยืนยัน"}, {icon: ChartNoAxesCombined, text: "เดือนนี้ใช้กับอะไรเยอะสุด?", detail: "ให้ช่วยอ่านและอธิบายข้อมูล"}, {icon: ArrowLeftRight, text: "เทียบรายจ่ายกับเดือนก่อนให้หน่อย", detail: "ดูว่าอะไรเพิ่มขึ้นหรือลดลง"}].map((prompt) => <button key={prompt.text} onClick={() => composerRef.current?.setText(prompt.text)}><prompt.icon size={22} /><strong>{prompt.text}</strong><span>{prompt.detail}</span><ArrowUpRight size={16} /></button>)}</div>
                    </div>}
                    {!focusMessage&&!liveDraft&&(pendingAction||clarification)&&<ChatDraftCard pendingAction={pendingAction} clarification={clarification} accounts={accounts} busy={busy||chatPending} onDecide={decideAction} onPickChoice={pickChoice} onUpdateAction={updateAction}/>}
                    {(liveDraft?.text || (showThinking && liveDraft?.thought)) && <div className="message assistant live-answer" aria-label="คำตอบที่กำลังทยอยแสดง"><span className="message-author"><Sparkles size={17}/> Finance AI <small>{liveDraft.text ? "กำลังตอบ · ยังไม่สมบูรณ์" : "กำลังคิด…"}</small></span>{showThinking && liveDraft.thought && <details className="chat-thinking"><summary><Brain size={14}/> {liveDraft.text ? "ดูวิธีคิด" : "กำลังคิด… (คลิกดูวิธีคิด)"}</summary><pre className="chat-thinking-body">{liveDraft.thought}</pre></details>}{liveDraft.text && <ChatMarkdown text={liveDraft.text}/>}</div>}
                    {(busy || chatPending || liveDraft) && !liveDraft?.text && messages.length > 0 ? <div className="thinking" role="status"><span className="thinking-dot" /><span className="thinking-dot" /><span className="thinking-dot" /><span className={streamNotice ? "thinking-label stream-notice" : "thinking-label"}>{streamNotice || "กำลังเตรียมคำตอบ"}</span></div> : streamNotice && <p className="stream-notice" role="status">{streamNotice}</p>}
                  </div>
                </div>
                <div className="chat-composer-dock">
                {showLatest&&<button type="button" className="chat-jump-latest" onClick={()=>{followBottom.current=true;setFocusMessage('');setShowLatest(false);chatScroll.current?.scrollTo({top:chatScroll.current.scrollHeight,behavior:'smooth'});}}><ChevronDown size={17}/>ข้อความล่าสุด</button>}
                {chatUploadError&&<div className="chat-upload-error" role="alert"><span>{chatUploadError}</span><button type="button" aria-label="ปิดข้อความแนบรูป" onClick={()=>setChatUploadError('')}><X size={16}/></button></div>}
                <details className="chat-action-help"><summary>ให้ผู้ช่วยจัดการอะไรได้บ้าง?</summary><p>คุยทั่วไป จดจากข้อความหรือรูป ค้นหาแล้วแก้รายการ วิเคราะห์รายเดือนและเสนอปรับงบ สร้าง/เปลี่ยนชื่อบัญชีและหมวด ตั้งงบ สร้างเป้าออม หรือตั้งรายการประจำ สั่งเป็นชุดได้ ฉันจะทวนทั้งชุดก่อนให้พิมพ์ ยืนยัน ดูงานที่ทำแล้วได้ในเมนูแชท → ประวัติงานผู้ช่วย</p><p>เช่น “กาแฟ 75 จากเงินสด” หรือ “รับเงินเดือน 30,000” ถ้าขาดอะไร ฉันจะถามเพิ่ม แล้วทวนให้ตรวจ พิมพ์แค่ ยืนยัน เพื่อบันทึก หรือ ยกเลิก ถ้าไม่เอาค่ะ</p><button type="button" onClick={()=>composerRef.current?.setText("กาแฟ 75 จากเงินสด")}>ใส่ตัวอย่างคำขอบันทึก</button><p>ยังไม่ยืนยันก็แก้ยอดได้ เช่น “จริง ๆ 90 บาท” ถ้าบันทึกไปแล้ว บอก “ค่ากาแฟเมื่อวานที่ลง 90 จริง ๆ 75” ได้เมื่อเชื่อมโมเดล ถ้าเจอหลายรายการฉันจะถามให้เลือกก่อน หรือใช้ “แก้รายการล่าสุดเป็น 90 บาท” / คำขอแก้จากหน้ารายการ</p><p>จดหลายรายการจากข้อความหรือรูปเดียวได้สูงสุด 10 รายการต่อชุด แล้วพิมพ์ ยืนยัน ครั้งเดียว เช่น “จดกาแฟ 75 กับข้าว 80 จากเงินสด” แก้ก่อนบันทึกด้วย “แก้ยอดรายการที่ 2 เป็น 90 บาท” หรือ “ลบรายการที่ 2” ระบบจะเตือนถ้าคล้ายรายการที่ลงแล้ว กรุณาตรวจสอบก่อนยืนยัน</p><small>ข้อเสนอรอยืนยันได้ 15 นาทีในห้องนี้ ถ้าหาข้อความทวนไม่เจอ พิมพ์ ทวนอีกที แนบรูปพร้อมคำอธิบายได้ เมื่อโมเดลแชทรองรับภาพ ฉันจะทวนให้ยืนยันในห้องนี้</small></details>
                {chatPreview && <div className="chat-attachment-preview">
                  <img src={chatPreview} alt="ตัวอย่างรูปก่อนส่ง" />
                  <div><strong>{chatFile?.name}</strong><p className="small muted">{chatFile?`${(chatFile.size/1024/1024).toFixed(2)} MB · `:""}แนบไว้ในเครื่อง ยังไม่ส่งจนกว่าจะกดส่ง</p></div>
                  <Button variant="ghost" type="button" aria-label="นำรูปออก" disabled={busy} onClick={() => {setChatFile(null);setChatUploadError("");}}><X size={20} /></Button>
                </div>}
                {chatJob?.status==='failed'&&chatJob.message&&<p role="alert" className="error">{chatJob.message}</p>}
                <ChatComposer
                  ref={composerRef}
                  busy={busy}
                  compact={compact}
                  chatPending={chatPending}
                  activeJob={activeJob}
                  stopping={stopping}
                  chatFile={chatFile}
                  onAttachFiles={attachChatFiles}
                  onClearFile={() => { setChatFile(null); setChatUploadError(""); }}
                  onStop={() => void stopAI()}
                  onFocusMobile={() => {
                    if (!compact) return;
                    requestAnimationFrame(() => {
                      if (window.scrollY !== 0) window.scrollTo(0, 0);
                      if (chatScroll.current && followBottom.current && !focusMessage) {
                        chatScroll.current.scrollTop = chatScroll.current.scrollHeight;
                      }
                    });
                  }}
                  onSubmitText={sendText}
                />

                  <p className="chat-input-hint">{compact?"แนบหรือวางรูปได้ · ครั้งละ 1 รูป":"วางรูปด้วย ⌘V / Ctrl+V หรือลากมาที่นี่ · Enter ส่ง · Shift+Enter ขึ้นบรรทัดใหม่"}</p>
                  <div className="composer-meta"><CloudAiNotice key={wid} base={base}/><details><summary>เกี่ยวกับรูปและข้อมูล</summary><p>รูปในแชทจะอยู่ในห้องนี้ก่อน เมื่อยืนยันบันทึกแล้ว สมาชิก workspace จะเห็นรายการและรูปหลักฐาน คุณต้องตรวจสอบและยืนยันเองทุกครั้ง AI อาจให้ข้อมูลผิดพลาด ประวัติเก็บบนเซิร์ฟเวอร์ของคุณ โหมดสาธิตยังอ่านยอดจากรูปไม่ได้</p></details></div>
                </div>
              </section>
            </div>
          )}
          {path === "/ai-settings" && wid && <AISettingsPage key={wid} wid={wid} owner={workspaces.find(w=>w.id===wid)?.role==="owner"}/> }
          {path === "/settings" && (
            <div className="settings-grid">
              <AccountSettings user={user} onUpdate={setUser} onSessionsChanged={() => setAccountSessionRevision(value => value + 1)}/>
              <AccountSecurity refreshKey={accountSessionRevision}/>
              {wid&&<PwaSettings key={'offline-'+wid} wid={wid} name={workspaces.find(w=>w.id===wid)?.name||''}/>}
              {wid&&<>
              <ChatRetention key={wid} wid={wid}/>
              <section className="panel" id="workspace-settings">
                <div className="settings-profile"><div><span className="small muted">บัญชีของคุณ</span><strong>{user.email}</strong></div><Button variant="outline" size="sm" onClick={logout}><LogOut size={16} /> ออกจากระบบ</Button></div><hr />
                <h3>
                  <ShieldCheck size={20} /> ความเป็นส่วนตัวและ Workspace
                </h3>
                <p className="muted">
                  แชทใช้ลำดับ AI ของ workspace ที่เลือกอยู่ทุกห้อง
                  เปิดหรือปิด Cloud AI ได้จากศูนย์ตั้งค่า AI ของพื้นที่
                  ไม่ต้องเลือกโหมดเมื่อสร้างห้อง
                </p>
                <p className="muted small">
                  รหัสผ่านและ API key ไม่ถูกเก็บในเบราว์เซอร์ แชทชั่วคราวเลือกได้จากเมนูในหน้าแชท
                </p>
                <Link className="workspace-open" href="/workspaces">จัดการพื้นที่ทำงาน · สร้าง เปลี่ยนชื่อ หรือเก็บเข้าคลัง <ArrowUpRight size={16}/></Link>
                <hr />
                <h3 id="telegram-settings">เชื่อม Telegram</h3>
                <p className="muted small">
                  ข้อความและรูปผ่านเซิร์ฟเวอร์ Telegram
                  คุยกับ AI และส่งรูปพร้อมคำบรรยายได้ บอตจะทวนก่อนให้พิมพ์ ยืนยัน รหัสเชื่อมต่อใช้ครั้งเดียว หมดอายุใน 10 นาที
                </p>
                <div className="flex gap-2 flex-wrap">
                  <Button
                    variant="outline"
                    disabled={busy}
                    onClick={() =>
                      run(async () => {
                        const r = await api<{ code: string }>(
                          base + "/telegram/link-code",
                          {},
                        );
                        setLinkCode("/start " + r.code);
                      })
                    }
                  >
                    สร้างรหัสเชื่อมต่อ
                  </Button>
                  <Button
                    variant="ghost"
                    disabled={busy}
                    onClick={() =>
                      run(async () => {
                        await api(base + "/telegram/link", undefined, "DELETE");
                        setLinkCode("");
                        setAccountSessionRevision((v) => v + 1);
                        setNotice("ยกเลิกการเชื่อมต่อแล้ว");
                      })
                    }
                  >
                    ยกเลิกการเชื่อมต่อ
                  </Button>
                </div>
                {linkCode && <code className="link-code">{linkCode}</code>}
              </section>
                <section className="panel" id="ai-provider-settings"><h3><Sparkles size={20}/> ตั้งค่า AI</h3><p className="muted">จัดการความจำส่วนตัว บัญชีเริ่มต้น และกฎหมวดหมู่ · เจ้าของพื้นที่จัดการโมเดล Cloud AI และงบใช้งานได้ที่นี่</p><Link className="workspace-open" href="/ai-settings">เปิดศูนย์ตั้งค่า AI <ArrowUpRight size={16}/></Link></section>
              </>}
            </div>
          )}
          {!isChat && <footer>
            Smart Finance{" "}
            <span>
              THB · Asia/Bangkok · คุณควบคุมข้อมูลและการยืนยันทุกครั้ง
            </span>
          </footer>}
        </div>
      </main>
      {!isChat && <nav className="bottom-nav" aria-label="เมนูหลักบนมือถือ">
        {['/','/transactions','/assistant','/insights','/services'].map(href=>nav.find(n=>n.path===href)!).map((item) => <Link key={item.path} href={item.path} aria-current={(path === item.path || (item.path==="/services" && ["/imports","/accounts","/categories","/budgets","/goals","/recurring","/members","/workspaces","/settings","/ai-settings","/inbox"].includes(path))) ? "page" : undefined} className={(path === item.path || (item.path==="/services" && ["/imports","/accounts","/categories","/budgets","/goals","/recurring","/members","/workspaces","/settings","/ai-settings","/inbox"].includes(path))) ? "active" : ""}><item.icon size={22} /><span>{item.path === "/services" ? "ทั้งหมด" : item.path === "/transactions" ? "รายการ" : item.path === "/assistant" ? "แชท AI" : item.label}</span>{item.path === "/services" && pending.length > 0 && <i>{pending.length}</i>}</Link>)}
      </nav>}
      {editing && (
        <TransactionDialog
          proposal={editing}
          accounts={accounts}
          wid={wid}
          busy={busy}
          close={() => setEditing(null)}
          submit={async (body) => {
            setBusy(true);
            setError("");
            setNotice("");
            try {
              const endpoint =
                editing === "new"
                  ? "/transactions"
                  : "/proposals/" + editing.id + "/confirm";
              await api(base + endpoint, body);
              setLedgerVersion(v => v + 1);
              try {
                await refresh();
              } catch (refreshErr) {
                setError(refreshErr instanceof Error ? refreshErr.message : "บันทึกรายการแล้ว แต่โหลดข้อมูลล่าสุดไม่สำเร็จ");
              }
              setEditing(null);
              setNotice("บันทึกรายการเรียบร้อยแล้ว");
            } finally {
              setBusy(false);
            }
          }}
        />
      )}
    </div>
  );
}
