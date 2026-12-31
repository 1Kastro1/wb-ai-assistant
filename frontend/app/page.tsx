'use client';
import ClearableSearch from './ClearableSearch';
import dynamic from 'next/dynamic';
import { useEffect, useRef, useState, FormEvent, type CSSProperties } from 'react';
import {api,apiAudio,apiDownload,setCsrf} from './client';
import {createAudioCapture,speechChunks,wavFromAudio} from './voice-utils';
import {createManualVoiceDetector} from './voice-capture.mjs';
import MarketplaceConnection from './MarketplaceConnection';
import AddStorePanel from './AddStorePanel';
import AppSidebar,{WorkspaceSectionPicker} from './AppSidebar';
import WorkspaceCommandPalette from './WorkspaceCommandPalette';
import AppIcon from './AppIcon';
import OperationsCenter from './OperationsCenter';
import {topicLabels} from './operations.mjs';
import HomeWelcome from './HomeWelcome';
import HomeIncoming from './HomeIncoming';
import type {DashboardListTarget} from './GlassStoreOverview';
import {StoreControl} from './CatalogControl';
import ReplyStyleSettings from './ReplyStyleSettings';
import ReviewFilters from './ReviewFilters';
import ReviewAnswerTabs from './ReviewAnswerTabs';
import {emptyReviewFilters,normalizeReviewFilters,negativeProductFilters,reviewFilterParams,reviewFilterCount,legacyReviewFilters,reviewAnswerFilters} from './review-filters.mjs';
import ApprovalDialog from './ApprovalDialog';
import AuthScreen from './AuthScreen';
import StartupScreen from './StartupScreen';
import LogoutButton from './LogoutButton';
import {endSession} from './session-actions.mjs';
import './startup.css';
import './access.css';
import ReviewHeader from './ReviewHeader';
import {QuestionFilters,FeedbackActions} from './FeedbackControls';
import ProductThumbnail from './ProductThumbnail';
import ReviewCard,{GenerationProgress} from './ReviewCard';
import {waitForDraftJob} from './draft-job.mjs';
import './review-ui.css';
import './design.css';
import './activity-history.css';
import './workbench.css';
import './workspace.css';
import './polish.css';
import './navigation-filters.css';
import './workspace-theme.css';
import './workspace-header.css';
import './studio.css';
import './settings-workspace.css';
import SettingsHeader from './SettingsHeader';
import LiveCanaryPanel from './LiveCanaryPanel';
import SettingsEditor,{settingsDirty} from './SettingsEditor';
import './sidebar-controls.css';
import {AnimatedNumber,WorkspaceBackdrop,WorkspaceTransition} from './WorkspaceMotion';
import WorkspaceTopbar from './WorkspaceTopbar';
import AppearanceSettings,{isGlassTheme,useWorkspaceAppearance} from './AppearanceSettings';
import ReviewWorkbench from './ReviewWorkbench';
import {loadNotificationSnapshot} from './notification-read.mjs';
import './workspace-motion.css';
import ActionButton from './ActionButton';
import QuestionCard from './QuestionCard';
import ProductLibrary,{ProductFacts,productArticle,trustedProductFact} from './ProductLibrary';
import SectionSkeleton,{SectionRefreshProvider,SectionRefreshSlot} from './SectionSkeleton';
import BatchDraftPanel from './BatchDraftPanel';
import {workspaceResources,createWorkspaceLoader,readViewPreferences,restoredWorkspacePage,loadWorkspaceSection} from './workspace-data.mjs';
import {createBackgroundPoller,createScrollSaver,needsFastJobPolling} from './background-work.mjs';
import {manualQuestionKey} from './manual-question-buffer.mjs';
import {startSelectedDrafts} from './batch-job.mjs';
import {batchProgressJob} from './batch-progress.mjs';
import './operations.css';
import './reviews-workspace.css';
import './workspace-unified.css';
import './home-incoming.css';
import './experience.css';
import './review-workbench.css';
import './workspace-interaction.css';
import './review-compact.css';
import './appearance-presets.css';
import './studio-shell.css';
import './glass-theme.css';
import './glass-shell.css';
import './glass-dashboard.css';
import './glass-preferences.css';
import StudioChatCanvas from './StudioChatCanvas';
import './penalty-artifacts.css';
import './glass-disclosures.css';
import './glass-selection.css';
import './glass-workspace-sections.css';
import ScopeField from './ScopeField';
import AccessEditor from './AccessEditor';
import {publicationModeText,permissionLabel,scopeLabel} from './presentation.mjs';

// Heavy, infrequently visited panels are loaded on demand, not in the initial workspace bundle.
const CrossCatalogUploads=dynamic(()=>import('./CrossCatalogUploads'),{loading:()=> <SectionSkeleton title="Кросс-каталог"/>});
const ActivityHistory=dynamic(()=>import('./ActivityHistory'),{loading:()=> <SectionSkeleton title="История действий"/>});
const AutomationSettings=dynamic(()=>import('./AutomationSettings'),{loading:()=> <SectionSkeleton title="Автоматизация"/>});
const TeamAccess=dynamic(()=>import('./TeamAccess'),{loading:()=> <SectionSkeleton title="Команда"/>});
const AccountSessions=dynamic(()=>import('./AccountSessions'),{loading:()=> <SectionSkeleton title="Сеансы"/>});
const ServerDiagnostics=dynamic(()=>import('./ServerDiagnostics'),{loading:()=> <SectionSkeleton title="Диагностика"/>});
const MemoryRules=dynamic(()=>import('./MemoryRules'),{loading:()=> <SectionSkeleton title="Правила ответов"/>});
const ReplyLibraryStatus=dynamic(()=>import('./ReplyLibraryStatus'),{loading:()=> <SectionSkeleton title="Библиотека ответов"/>});
const PenaltyArtifacts=dynamic(()=>import('./PenaltyArtifacts'),{loading:()=> <SectionSkeleton title="Финансовые документы"/>});
const MarketplaceOverview=dynamic(()=>import('./MarketplaceOverview'),{loading:()=> <SectionSkeleton title="Аналитика"/>});
const GenerationMetrics=dynamic(()=>import('./GenerationMetrics'),{loading:()=> <SectionSkeleton title="Эффективность генерации"/>});
const AnalyticsStoreSummary=dynamic(()=>import('./AnalyticsStoreSummary'),{loading:()=> <SectionSkeleton title="Статистика магазина"/>});
const NotificationInbox=dynamic(()=>import('./NotificationInbox'),{loading:()=> <SectionSkeleton title="Уведомления"/>});
const ProductFeedbackInsights=dynamic(()=>import('./ProductFeedbackInsights'),{loading:()=> <SectionSkeleton title="Аналитика товаров"/>});
const InternetFitment=dynamic(()=>import('./InternetFitment'),{loading:()=> <SectionSkeleton title="Подбор деталей"/>});
const AiSkills=dynamic(()=>import('./AiSkills'),{loading:()=> <SectionSkeleton title="AI Skills"/>});
const ReviewComplaintsList=dynamic(()=>import('./ReviewComplaintsList'),{loading:()=> <SectionSkeleton title="Жалобы"/>});

type Row = Record<string, any>;
async function syncJob(kind:string, onUpdate?: (job:Row)=>void, initialJob?:Row) {
  let job = initialJob || await api('/jobs/sync/'+kind,'POST');
  onUpdate?.(job);
  for(let attempt=0;attempt<1800;attempt++) {
    if(job.status==='completed') return job.result;
    if(['failed','interrupted'].includes(job.status)) throw new Error(job.result.message);
    await new Promise(resolve=>setTimeout(resolve,2000));
    job=await api('/jobs/'+job.id);
    onUpdate?.(job);
  }
  throw new Error('Синхронизация ещё выполняется. Проверьте состояние позже.');
}
async function singleDraftJob(reviewId:string,instruction:string,onUpdate?: (job:Row)=>void){
  let storage=null;try{storage=window.sessionStorage}catch{}
  return waitForDraftJob({api,reviewId,instruction,storage,onUpdate});
}

const nav = [['◷', 'Главная'], ['◈', 'Ассистент'], ['▤', 'Отзывы'], ['?', 'Вопросы'], ['◇', 'Товары'], ['▥', 'Аналитика'], ['▣', 'Сторнирование штрафов'], ['▣', 'Библиотека ответов'], ['◈', 'AI Skills'], ['◴', 'История действий'], ['🔔', 'Уведомления'], ['⌘', 'Память'], ['⚙', 'Настройки']];
const statusLabel: Row = { unanswered: 'Без ответа', draft_ready: 'Черновик готов', manual_review: 'Ручная проверка', pending_confirmation: 'Ждёт подтверждения', published: 'Опубликован', pending: 'Ждёт подтверждения', queued: 'В очереди', running: 'Выполняется', failed: 'Ошибка', interrupted: 'Прервано', completed: 'Завершено', cancelled: 'Отменено', needs_review: 'Нужна сверка', executing: 'Выполняется' };
const activityLabel: Row = {'/settings/wb-token':'обновил подключение Wildberries','/settings/wb-test':'проверил подключение Wildberries','/settings/assistant':'изменил состояние ассистента','/auto-replies/start':'запустил автоответы','/auto-replies/pause':'поставил автоответы на паузу','/jobs/drafts':'запустил подготовку черновиков','/actions/publish':'подготовил публикацию ответов','/settings/schedule':'изменил расписание','/settings/search':'изменил поиск инструкций','/settings/performance':'изменил режим AI','/memory/propose':'предложил правило памяти','/portable/sync-now':'создал защищённую копию','/settings/portable-sync':'изменил резервное копирование'};
const defaultVoicePrefs = {speaker:'aidar',rate:1,wakeWord:'брат',listenSeconds:25,autoStart:false};


export default function App() {
  const [logged, setLogged] = useState(false), [ready, setReady] = useState(false), [initialized, setInitialized] = useState(true), [username, setUsername] = useState(''), [password, setPassword] = useState(''), [confirmation, setConfirmation] = useState('');
  const [registering,setRegistering]=useState(false),[inviteToken,setInviteToken]=useState(''),[invitePosition,setInvitePosition]=useState(''),[registerName,setRegisterName]=useState(''),[createdInvite,setCreatedInvite]=useState('');
  const [currentUser,setCurrentUser]=useState<Row>({}),[users,setUsers]=useState<Row[]>([]),[activities,setActivities]=useState<Row[]>([]),[newUser,setNewUser]=useState<Row>({username:'',display_name:'',password:'',position:'Менеджер WB'});
  const {appearance,changeAppearance,glassPreferences,changeGlass}=useWorkspaceAppearance(currentUser.id);
  const glassTheme=isGlassTheme(appearance)?appearance:undefined;
  const studioLayout=Boolean(glassTheme);
  const [appearanceOpen,setAppearanceOpen]=useState(false);
  const [commandOpen,setCommandOpen]=useState(false);
  const commandTrigger=useRef<HTMLElement|null>(null);
  function openCommand(){commandTrigger.current=document.activeElement instanceof HTMLElement?document.activeElement:null;setCommandOpen(true)}
  function closeCommand(){setCommandOpen(false);requestAnimationFrame(()=>commandTrigger.current?.focus({preventScroll:true}))}
  useEffect(()=>{
    if(!studioLayout||!logged)return;
    const shortcut=(event:KeyboardEvent)=>{
      if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k'&&!event.altKey&&!event.shiftKey&&!document.querySelector('dialog[open]')){
        event.preventDefault();openCommand();
      }
    };
    document.addEventListener('keydown',shortcut);
    return()=>document.removeEventListener('keydown',shortcut);
  },[studioLayout,logged]);

  const appearanceTrigger=useRef<HTMLElement|null>(null);
  function openAppearance(){appearanceTrigger.current=document.activeElement instanceof HTMLElement?document.activeElement:null;setAppearanceOpen(true)}
  function closeAppearance(){setAppearanceOpen(false);requestAnimationFrame(()=>appearanceTrigger.current?.focus({preventScroll:true}))}
  const [currentPassword,setCurrentPassword]=useState(''),[newPassword,setNewPassword]=useState(''),[newPasswordConfirmation,setNewPasswordConfirmation]=useState('');
  const [page, commitPage] = useState('Ассистент'), [error, setError] = useState(''), [notice, setNotice] = useState(''), [busy, setBusy] = useState(false);
  const [approvalOpen,setApprovalOpen]=useState(false);
  const [ruleFocus,setRuleFocus]=useState('');
  const [styleRuleDraft,setStyleRuleDraft]=useState<{text:string;kind:'REVIEW_RULE'|'QUESTION_RULE'}|null>(null);
  const [libraryState,setLibraryState]=useState<Row>({});
  const [startupPhase,setStartupPhase]=useState('account'),[startupError,setStartupError]=useState(''),[loggingOut,setLoggingOut]=useState(false);
  const [registrationReceipt,setRegistrationReceipt]=useState<{username:string;receipt:string;status:string}|null>(null),[registrationRequests,setRegistrationRequests]=useState<Row[]>([]),[registrationError,setRegistrationError]=useState('');
  const isRegistrationApprover=currentUser.role==='owner'&&currentUser.username==='ismailov.kamil';
  const [resourceTimes,setResourceTimes]=useState<Row>({});
  const [sectionLoading,setSectionLoading]=useState(false),[sectionError,setSectionError]=useState(''),[viewReady,setViewReady]=useState(''),[reviewLoading,setReviewLoading]=useState(false),[reviewLoadError,setReviewLoadError]=useState(''),[questionLoading,setQuestionLoading]=useState(false),[questionLoadError,setQuestionLoadError]=useState('');
  const [homeChartRefresh,setHomeChartRefresh]=useState(0);
  const [draftWorking,setDraftWorking]=useState<Row>({}),[reviewOperations,setReviewOperations]=useState<Row>({}),[pendingEdits,setPendingEdits]=useState<Row>({}),[generationMetrics,setGenerationMetrics]=useState<Row|null>(null),[batchJob,setBatchJob]=useState<Row|null>(null),[batchBusy,setBatchBusy]=useState(false);
  type ListScope={kind:'reviews'|'questions';storeId:string;period?:DashboardListTarget['period'];days?:number;product?:{id:string;name:string};ratings?:number[]};
  const [listScope,setListScope]=useState<ListScope|null>(null);
  const homeListTarget=useRef<{id:string;kind:'reviews'|'questions';view:'all'|'answered'|'attention'|'unanswered';scope?:ListScope}|null>(null);
  function listScopeParams(kind:'reviews'|'questions',params:URLSearchParams){
    if(listScope?.kind!==kind||listScope.storeId!==stores.active)return;
    if(listScope.period)params.set('dashboard_period',listScope.period);
    else if(listScope.days)params.set('rolling_days',String(listScope.days));
    if(listScope.product&&!params.has('product_id'))params.set('product_id',listScope.product.id);
  }
  const listScopeKey=JSON.stringify(listScope);

  const draftLocks=useRef(new Set<string>()),operationCount=useRef(0),sectionSequence=useRef(0),scrollReady=useRef(false),restoredScope=useRef(''),viewPreferences=useRef<Row>({scroll:{}}),reviewViews=useRef(new Map<string,Row>()),draftFlushers=useRef(new Map<string,()=>Promise<any>>()),workspaceLoader=useRef<any>(null),visibleScope=useRef('');
  if(!workspaceLoader.current)workspaceLoader.current=createWorkspaceLoader(api);
  const [draftingId, setDraftingId] = useState<string | null>(null), [draftErrors, setDraftErrors] = useState<Row>({});
  const [security, setSecurity] = useState<Row>({test_mode:true,token:'CHECKING'}), [system, setSystem] = useState<Row>({latest:{}}), [stats, setStats] = useState<Row>({}), [ai, setAi] = useState<Row>({available:null});
  const [marketOverview,setMarketOverview]=useState<Row|null>(null),[overviewDays,setOverviewDays]=useState(30);
  const [reviews, setReviews] = useState<Row[]>([]), [questions, setQuestions] = useState<Row[]>([]), [products, setProducts] = useState<Row[]>([]), [actions, setActions] = useState<Row[]>([]), [memories, setMemories] = useState<Row[]>([]);
  const [messages, setMessages] = useState<Row[]>([]), [conversations, setConversations] = useState<Row[]>([]), [conversation, setConversation] = useState<string | null>(null), [input, setInput] = useState('');
  const [reviewFilters,setReviewFilters]=useState(()=>reviewAnswerFilters(emptyReviewFilters()));
  const [query, setQuery] = useState(''), [filter, setFilter] = useState('all'), [selected, setSelected] = useState<string[]>([]), [context, setContext] = useState<Row>({});
  const [showReviewComplaints,setShowReviewComplaints]=useState(false);
  const [performance, setPerformance] = useState('normal');
  const [token, setToken] = useState(''), [connectionConfig,setConnectionConfig]=useState<Row>({}), [memory, setMemory] = useState(''), [brand, setBrand] = useState(''), [brands, setBrands] = useState<Row[]>([]);
  const questionResultsKey=useRef(''),reviewResultsKey=useRef(''),reviewSearchRequest=useRef(0),productSearchRequest=useRef(0),questionSearchRequest=useRef(0),activeJobs=useRef(false);
  const [reviewPage, setReviewPage] = useState<Row>({total:0,offset:0,has_more:false}), [questionPage, setQuestionPage] = useState<Row>({total:0,offset:0,has_more:false}), [jobs, setJobs] = useState<Row[]>([]), [quality, setQuality] = useState<Row>({});
  const [stores, setStores] = useState<Row>({items:[]}), [storeName, setStoreName] = useState(''), [storeProvider,setStoreProvider]=useState('wb'), [schedule, setSchedule] = useState<Row>({enabled:false,reviews_hours:3,questions_hours:3,products_hours:24,backup_hours:24,drafts_enabled:false,question_drafts_enabled:false,drafts_hours:6,drafts_days:7,auto_propose:false,min_quality:96,max_proposals:100});
  activeJobs.current=needsFastJobPolling(jobs,stores.active);
  const notificationPoller=useRef<ReturnType<typeof createBackgroundPoller>|null>(null);
  const [notificationError,setNotificationError]=useState('');
  const [notifications,setNotifications]=useState<Row>({items:[],unread:0}),[teamDashboard,setTeamDashboard]=useState<Row>({members:[],totals:{}}),[telegram,setTelegram]=useState<Row>({enabled:false,chat_id:''}),[telegramToken,setTelegramToken]=useState('');
  const [autoReplies, setAutoReplies] = useState<Row>({});
  const [editingAccess,setEditingAccess]=useState<Row|null>(null);
  const [styleScope, setStyleScope] = useState('brand:'), [styleRule, setStyleRule] = useState('');
  const [styleKind,setStyleKind] = useState<'REVIEW_RULE'|'QUESTION_RULE'>('REVIEW_RULE');
  const [searchCfg, setSearchCfg] = useState<Row>({provider:'duckduckgo'}), [searchKey, setSearchKey] = useState('');
  const [productSort,setProductSort]=useState('name');
  const [productKnowledge,setProductKnowledge]=useState('all'), [productQuery, setProductQuery] = useState(''), [productPage, setProductPage] = useState<Row>({total:0,offset:0,has_more:false});
  const [settingsTab, commitSettingsTab] = useState('connections');
  const [voice, setVoice] = useState<Row>({available:false}), [voiceEnabled, setVoiceEnabled] = useState(false), [recording, setRecording] = useState(false), [voiceBusy, setVoiceBusy] = useState(false), [wakeEnabled,setWakeEnabled]=useState(false), [wakeAwake,setWakeAwake]=useState(false);
  const [voicePrefs,setVoicePrefs]=useState<Row>(defaultVoicePrefs);
  const [manualVoicePhase,setManualVoicePhase]=useState<'idle'|'opening'|'recording'|'recognizing'|'thinking'>('idle'),[micLevel,setMicLevel]=useState(0);
  const manualVoiceRef=useRef<'idle'|'opening'|'recording'|'recognizing'|'thinking'>('idle'),manualVoiceGeneration=useRef(0);
  const [portableSync,setPortableSync]=useState<Row>({enabled:false,directory:'',hours:24}),[syncPassword,setSyncPassword]=useState('');
  const [wbStatus,setWbStatus]=useState<Row>({state:'idle',kind:'',message:''});
  const [syncReport,setSyncReport]=useState<Row>({stores:[]});
  const [assistantEnabled,setAssistantEnabled]=useState(true),[questionQuery,setQuestionQuery]=useState(''),[questionFilter,setQuestionFilter]=useState('unanswered'),[questionKind,setQuestionKind]=useState(''),[selectedQuestions,setSelectedQuestions]=useState<string[]>([]),[questionStats,setQuestionStats]=useState<Row>({});
  const recorder = useRef<Row | null>(null), wakeMonitor=useRef<Row|null>(null), audioPlayer = useRef<HTMLAudioElement | null>(null), audioCompletion=useRef<(()=>void)|null>(null), speechGeneration=useRef(0), voiceEnabledRef=useRef(true), voicePrefsRef=useRef<Row>(defaultVoicePrefs), conversationRef=useRef<string|null>(null), contextRef=useRef<Row>({});
  const jobStatuses = useRef<Record<string,string>>({});
  const dialogResolver=useRef<((value:string|null)=>void)|null>(null);
  const [dialog,setDialog]=useState<Row|null>(null);
  const [portablePassword,setPortablePassword]=useState(''),[portableConfirmation,setPortableConfirmation]=useState(''),[restorePassword,setRestorePassword]=useState(''),[restoreFile,setRestoreFile]=useState<File|null>(null);
  const activeStore:Row=stores.items?.find((store:Row)=>store.id===stores.active)||{id:'',provider:'',name:'Магазин не назначен',config:{}};
  const [settingsChanges,setSettingsChanges]=useState<Record<string,boolean>>({});
  const settingsChangesRef=useRef<Record<string,boolean>>({});
  useEffect(()=>{const changed=(event:Event)=>{const {id,dirty}=(event as CustomEvent).detail;const next={...settingsChangesRef.current,[id]:dirty};settingsChangesRef.current=next;setSettingsChanges(next)};window.addEventListener('settings-dirty',changed);return()=>window.removeEventListener('settings-dirty',changed)},[]);
  useEffect(()=>{settingsDirty('connection',Boolean(token)||Object.entries(connectionConfig).some(([key,value])=>String(value)!==String(activeStore.config?.[key]??'')))},[token,connectionConfig,activeStore.id]);
  useEffect(()=>{settingsDirty('backup-passwords',Boolean(portablePassword||portableConfirmation||restorePassword||restoreFile||syncPassword))},[portablePassword,portableConfirmation,restorePassword,restoreFile,syncPassword]);
  function leaveSettings(){if(page!=='Настройки'||!Object.values(settingsChangesRef.current).some(Boolean))return true;if(!window.confirm('Есть несохранённые изменения. Уйти и отменить их?'))return false;window.dispatchEvent(new Event('settings-discard'));settingsChangesRef.current={};setSettingsChanges({});setToken('');setConnectionConfig({});setPortablePassword('');setPortableConfirmation('');setRestorePassword('');setRestoreFile(null);setSyncPassword('');setStoreName('');return true}
  function setPage(next:string){if(next!==page&&!leaveSettings())return;commitPage(next)}
  function setSettingsTab(next:string){if(next!==settingsTab&&!leaveSettings())return;commitSettingsTab(next)}
  useEffect(()=>{settingsDirty('new-store',Boolean(storeName))},[storeName]);
  const marketName=activeStore.provider==='ozon'?'Ozon':activeStore.provider==='yandex'?'Яндекс Маркет':'Wildberries';
  const canManageStore=Boolean(activeStore.id&&activeStore.can_operate===true);
  const reviewAutomation=autoReplies.account_id===stores.active?autoReplies:{};
  const questionAutomation=reviewAutomation.questions||{};
  const questionBatch=batchProgressJob(jobs,stores.active,null,'question_drafts');
  const feedbackPublication=(kind:'reviews'|'questions')=>reviewAutomation.publication_scope?.[kind]===false?'disabled':!assistantEnabled&&activeStore.publication_state==='enabled'?'paused':activeStore.publication_state;
  const eligibleReviews=reviews.filter(r=>!r.is_answered);
  const eligibleQuestions=questions.filter(q=>!q.is_answered);
  const questionAutoJobs=jobs.filter(job=>job.kind==='question_drafts'&&job.result?.account_id===stores.active&&!job.result?.manual_batch&&!job.cancel_requested&&['running','queued'].includes(job.status));
  const questionAutomationState={...questionAutomation,state:questionAutoJobs.some(job=>job.status==='running')?'running':questionAutoJobs.length?'queued':'active'};

  async function run(fn: () => Promise<void>) {
    operationCount.current++;setBusy(true);setError('');setNotice('');
    try{await fn()}catch(e){setError(e instanceof Error?e.message:'Не удалось выполнить действие')}finally{operationCount.current--;setBusy(operationCount.current>0)}
  }
  async function runWithResult(fn:()=>Promise<void>){let completed=false;await run(async()=>{await fn();completed=true});return completed}
  async function runReview(id:string,fn:()=>Promise<void>){setReviewOperations(current=>({...current,[id]:{busy:true,error:''}}));try{await fn()}catch(e){setReviewOperations(current=>({...current,[id]:{busy:false,error:e instanceof Error?e.message:'Не удалось сохранить изменение'}}))}finally{setReviewOperations(current=>({...current,[id]:{...current[id],busy:false}}))}}
  function registerDraft(id:string,flush:(()=>Promise<any>)|null){if(flush){draftFlushers.current.set(id,flush);return()=>{if(draftFlushers.current.get(id)===flush)draftFlushers.current.delete(id)}}else draftFlushers.current.delete(id)}
  function acceptReviewDraft(reviewId:string,draft:Row){const merge=(item:Row)=>item.id===reviewId&&(!item.draft||item.draft.revision<=draft.revision)?{...item,draft}:item;setReviews(current=>current.map(merge));for(const entry of reviewViews.current.values())entry.items=entry.items.map(merge)}
  async function saveManualQuestionDraft(question:Row,text:string,revision:number|null){const scope=visibleScope.current;const result=await api('/questions/'+encodeURIComponent(question.id)+'/manual-draft','POST',{text,revision},15000);const saved=result.draft;if(scope!==visibleScope.current)return saved;setQuestions(current=>current.map(item=>item.id===question.id&&(!item.draft||item.draft.revision<=saved.revision)?{...item,draft:saved,status:saved.quality?.passed?'draft_ready':'manual_review'}:item));if(result.verification_job){const job=result.verification_job;setJobs(current=>[job,...current.filter(item=>item.id!==job.id)]);jobStatuses.current[job.id]=job.status;activeJobs.current=true}setNotice(result.verification_job?'Ответ сохранён. Проверка перед отправкой поставлена в очередь.':saved.quality?.passed?'Ответ сохранён и уже проверен.':'Ответ сохранён. Требуется проверка.');return saved}
  async function saveQuestionDraft(question:Row,text:string,revision:number){if(currentUser.role==='owner'&&question.marketplace==='wb_question')return saveManualQuestionDraft(question,text,revision);const saved=await api('/drafts/'+question.draft.id,'PATCH',{text,revision},15000);setQuestions(current=>current.map(item=>item.id===question.id&&(!item.draft||item.draft.revision<=saved.revision)?{...item,draft:saved}:item));return saved}
  async function saveReviewDraft(review:Row,text:string,revision:number){const saved=await api('/drafts/'+review.draft.id,'PATCH',{text,revision},15000);acceptReviewDraft(review.id,saved);return saved}

  function askText(title:string,value='',secret=false){return new Promise<string|null>(resolve=>{dialogResolver.current=resolve;setDialog({title,value,secret,confirm:false})})}
  function askConfirm(title:string,description=''){return new Promise<boolean>(resolve=>{dialogResolver.current=value=>resolve(value==='yes');setDialog({title,description,confirm:true})})}
  function closeDialog(value:string|null){dialogResolver.current?.(value);dialogResolver.current=null;setDialog(null)}
  async function toggleAssistant() {
    const result=await api('/settings/assistant','PATCH',{enabled:!assistantEnabled});
    setAssistantEnabled(Boolean(result.enabled));
    if(!result.enabled){stopSpeaking();stopWakeListening();cancelManualRecording();setWakeEnabled(false);}
    await refresh();
    setNotice(result.enabled?'Ассистент включён.':'Ассистент отключён. Генерация, автоответы и голос остановлены.');
  }
  async function refresh(target=page,force=true,actorRole=currentUser.role,isCurrent=()=>true){
    const productRequest=productSearchRequest.current,productScope=visibleScope.current;
    const setters:Row={library:setLibraryState,stores:setStores,actions:setActions,assistant:(value:Row)=>setAssistantEnabled(Boolean(value.enabled)),security:setSecurity,conversations:setConversations,voice:setVoice,ai:setAi,stats:setStats,system:setSystem,quality:setQuality,overview:setMarketOverview,sync:setSyncReport,jobs:(items:Row[])=>{setJobs(items);setBatchJob(current=>batchProgressJob(items,stores.active,current))},auto:setAutoReplies,products:(value:Row)=>{if(productRequest===productSearchRequest.current&&productScope===visibleScope.current){setProducts(value.items);setProductPage(value)}},memory:setMemories,questionStats:setQuestionStats,performance:(value:Row)=>setPerformance(value.mode),search:setSearchCfg,brands:setBrands,metrics:setGenerationMetrics,schedule:setSchedule,portable:setPortableSync,users:setUsers,teamDashboard:setTeamDashboard,telegram:setTelegram};
    const resources=workspaceResources({page:target,settingsTab,owner:actorRole==='owner',days:overviewDays,productQuery,productKnowledge,productSort});
    const results=await workspaceLoader.current.load(resources,(key:string,value:any,meta:Row)=>{if(!isCurrent())return;setters[key]?.(value);if(meta)setResourceTimes(old=>({...old,[key]:meta}))},{force});
    if(!isCurrent())return;
    const failures=results.filter((result:PromiseSettledResult<any>)=>result.status==='rejected');
    const names:Row={stats:'Сводка отзывов',questionStats:'Сводка вопросов',quality:'Качество ответов',overview:'Аналитика маркетплейсов',system:'Состояние сервера',sync:'Синхронизация',actions:'Операции',notifications:'Уведомления',security:'Доступ',stores:'Магазины',assistant:'Настройки ассистента'};
    if(failures.length)setSectionError('Не удалось обновить: '+resources.filter((_:any,i:number)=>results[i].status==='rejected').map(([key]:string[])=>names[key]||key).join(', ')+'. Сохранены последние доступные данные.');else setSectionError('');
    if(results.length&&failures.length===results.length)throw failures[0].reason;
  }
  function chooseWorkspacePage(name:string){setPage(name);setError('')}
  function chooseWorkspaceStore(id:string){if(id&&id!==stores.active)void run(async()=>{if(!leaveSettings())return;await selectStore(id)})}

  async function selectStore(id:string) {
    setListScope(null);
    await api('/stores/'+id+'/activate','POST');
    setToken('');setConnectionConfig({});setWbStatus({state:'idle',kind:'',message:''});
    setFilter('all');setQuestionFilter('unanswered');
    workspaceLoader.current.clear();setResourceTimes({});setStats({});setQuality({});setSystem({});setMarketOverview(null);setGenerationMetrics(null);setAutoReplies({});setQuestionStats({});reviewViews.current.clear();setSelected([]);setSelectedQuestions([]);setReviews([]);setQuestions([]);setProducts([]);setReviewPage({total:0,offset:0,has_more:false});setQuestionPage({total:0,offset:0,has_more:false});await refresh('shell');
  }
  async function setMarketPeriod(days:number) {
    const scope=visibleScope.current;
    const [overview,nextStats,nextQuality]=await Promise.all([
      api('/analytics/marketplaces?days='+days,'GET',undefined,60000),
      api('/analytics?days='+days,'GET',undefined,60000),
      api('/quality-report?days='+days,'GET',undefined,60000)
    ]);
    if(scope!==visibleScope.current)return;
    workspaceLoader.current.clear();
    setMarketOverview(overview);setStats(nextStats);setQuality(nextQuality);setOverviewDays(days);
  }
  async function refreshAi() {
    try { setAi(await api('/ollama')); }
    catch(error) { setAi({available:false,models:[],message:error instanceof Error?error.message:'Не удалось проверить Ollama'}); }
  }
  async function findReviews(offset=0,append=false,view=filter,reuse=false,conditions=reviewFilters,searchQuery=query){
    scrollReady.current=false;const request=++reviewSearchRequest.current,key=currentUser.id+':'+stores.active+':'+view+':'+searchQuery+':'+JSON.stringify(conditions)+':'+listScopeKey,cached=reviewViews.current.get(key);setReviewLoading(true);
    setReviewLoadError('');
    try{
      if(reuse&&cached&&Date.now()-cached.at<15000){reviewResultsKey.current=key;setReviews(cached.items);setReviewPage(cached.page);return}
      if(!append&&reviewResultsKey.current!==key){reviewResultsKey.current=key;setReviews([]);setSelected([]);setReviewPage({total:0,offset:0,limit:30,has_more:false})}
      const limit=append?30:Math.max(30,Math.min(100,cached?.items.length||viewPreferences.current.reviewLimit||30));
      const params=new URLSearchParams({q:searchQuery,unanswered:String(view==='unanswered'),attention:String(view==='attention'),max_rating:String(view==='negative'?3:5),limit:String(limit),offset:String(offset)});
      if(['positive','negative','rating_only','with_text','manual','context'].includes(view))params.set('view',view);
      if(view==='context')params.set('review_ids',(context.last_result_ids||[]).join(','));
      reviewFilterParams(view==='all'||view==='attention'?conditions:emptyReviewFilters()).forEach((value,key)=>params.append(key,value));
      listScopeParams('reviews',params);
      const result=await api('/reviews/page?'+params,'GET',undefined,conditions.sentiment&&conditions.sentiment!=='all'?90000:45000);
      if(request===reviewSearchRequest.current){reviewResultsKey.current=key;const items=append?[...(cached?.items||reviews),...result.items]:result.items;setReviews(items);setReviewPage(result);reviewViews.current.set(key,{items,page:result,at:Date.now()});viewPreferences.current.reviewLimit=Math.min(100,items.length);try{sessionStorage.setItem(viewKey,JSON.stringify(viewPreferences.current))}catch{}}
    }catch(error){if(request===reviewSearchRequest.current)setReviewLoadError(error instanceof Error?error.message:'Не удалось загрузить отзывы');throw error}
    finally{if(request===reviewSearchRequest.current)setReviewLoading(false)}
  }
  async function findProducts(offset=0, append=false, knowledge=productKnowledge,sort=productSort,search=productQuery) {
    const request=++productSearchRequest.current,scope=visibleScope.current;
    const result=await api('/products/page?limit=60&knowledge='+encodeURIComponent(knowledge)+'&offset='+offset+'&q='+encodeURIComponent(search)+'&sort='+encodeURIComponent(sort));
    if(request!==productSearchRequest.current||scope!==visibleScope.current)return;
    setProducts(current=>append?[...current,...result.items]:result.items);setProductPage(result);
  }
  async function findQuestions(offset=0, append=false, answerFilter=questionFilter, topic=questionKind, search=questionQuery) {
    const request=++questionSearchRequest.current,scope=visibleScope.current;
    const key=JSON.stringify([scope,answerFilter,topic,search,listScope]);
    setQuestionLoading(true);setQuestionLoadError('');
    if(!append&&questionResultsKey.current!==key){questionResultsKey.current=key;setQuestions([]);setQuestionPage({total:0,offset:0,has_more:false});setSelectedQuestions([])}
    try {
      const params=new URLSearchParams({q:search,unanswered:String(answerFilter==='unanswered'),status:answerFilter==='draft'||answerFilter==='answered'?answerFilter:'',kind:topic,limit:'30',offset:String(offset)});
      listScopeParams('questions',params);
      const result=await api('/questions/page?'+params.toString(),'GET',undefined,45000);
      if(request!==questionSearchRequest.current||scope!==visibleScope.current)return;
      setQuestions(current=>append?[...current,...result.items]:result.items);setQuestionPage(result);
    } catch(error) {
      if(request===questionSearchRequest.current&&scope===visibleScope.current)setQuestionLoadError(error instanceof Error?error.message:'Не удалось загрузить вопросы');
      throw error;
    } finally {if(request===questionSearchRequest.current)setQuestionLoading(false)}
  }
  async function generateQuestions(selectedOnly:boolean){
    const ids=selectedOnly?selectedQuestions.filter(id=>eligibleQuestions.some(q=>q.id===id)):[];
    if(selectedOnly&&!ids.length)return;
    await Promise.all(questions.filter(q=>(!ids.length||ids.includes(q.id))&&q.draft).map(q=>draftFlushers.current.get(q.draft.id)?.()));
    const job=await api('/jobs/question-drafts','POST',{question_ids:ids});
    setJobs(current=>[job,...current.filter(item=>item.id!==job.id)]);setSelectedQuestions([]);
    setNotice(ids.length?'Подготовка выбранных ответов запущена.':'Подготовка всех новых вопросов запущена.');
  }
  async function saveStoreToken() {
    setWbStatus({state:'working',kind:'token',message:'Шифрую и сохраняю токен…'});
    try {const value=token;await api('/stores/'+activeStore.id+'/connection','POST',{token:value,client_id:connectionConfig.client_id??activeStore.config?.client_id??'',business_id:connectionConfig.business_id??activeStore.config?.business_id??''});setToken('');setConnectionConfig({});await refresh();setWbStatus({state:'success',kind:'token',message:'Подключение '+marketName+' сохранено и защищено.'});setNotice('Подключение '+marketName+' сохранено.');}
    catch(error){const message=error instanceof Error?error.message:'Не удалось сохранить токен';setWbStatus({state:'error',kind:'token',message});throw error}
  }
  async function testStoreConnection() {
    setWbStatus({state:'working',kind:'test',message:'Проверяю соединение с '+marketName+'…'});
    try {await api('/stores/'+activeStore.id+'/test','POST');setWbStatus({state:'success',kind:'test',message:'Соединение работает. '+marketName+' принял токен.'});setNotice('Соединение с '+marketName+' проверено.');}
    catch(error){const message=error instanceof Error?error.message:'Не удалось подключиться к '+marketName;setWbStatus({state:'error',kind:'test',message});throw error}
  }
  async function syncWildberries(kind:'products'|'reviews'|'questions') {
    const label=kind==='products'?'товаров':kind==='questions'?'вопросов':'отзывов';
    const scope=visibleScope.current;
    const job=await api('/jobs/sync/'+kind+'?store_id='+encodeURIComponent(activeStore.id),'POST');
    setJobs(current=>[job,...current.filter(item=>item.id!==job.id)]);
    setWbStatus({state:'working',kind,phase:job.status,progress:job.progress||0,message:'Синхронизация '+label+' поставлена в очередь. Можно продолжать работу.'});
    void syncJob(kind,next=>{
      if(visibleScope.current===scope)setWbStatus({state:'working',kind,phase:next.status,progress:next.progress||0,processed:next.result?.checkpoint?.processed||0,message:next.status==='queued'?'Ожидание запуска синхронизации '+label+'…':kind==='products'?'Обработано карточек: '+Number(next.result?.checkpoint?.processed||0).toLocaleString('ru-RU'):'Синхронизация '+label+': '+(next.progress||0)+'%'});
    },job).then(async result=>{
      if(visibleScope.current!==scope)return;
      setWbStatus({state:'success',kind,progress:100,message:'Синхронизация завершена. Обработано '+label+': '+result.processed+'.'+(result.warning?' '+result.warning:'')});
      setNotice('Обработано '+label+': '+result.processed);
      try{await refresh()}catch{/* The saved sync result remains available in its card. */}
    }).catch(error=>{
      if(visibleScope.current===scope)setWbStatus({state:'error',kind,message:error instanceof Error?error.message:'Синхронизация не завершена'});
    });
  }
  const viewKey='workspace-view:'+currentUser.id+':'+(stores.active||'unassigned');visibleScope.current=viewKey;
  function persistView(){if(!logged||viewReady!==viewKey)return;const value={...viewPreferences.current,page,filter,reviewFilters,query,productQuery,questionQuery,questionFilter,questionKind};viewPreferences.current=value;try{sessionStorage.setItem(viewKey,JSON.stringify(value))}catch{}}
  useEffect(()=>{if(!logged||!ready)return;let storage=null;try{storage=sessionStorage}catch{};const previousScope=restoredScope.current;const saved=readViewPreferences(storage,viewKey);const requested=homeListTarget.current?.id===stores.active?homeListTarget.current:null;if(requested){setListScope(requested.scope||null);if(requested.kind==='reviews'){Object.assign(saved,{page:'Отзывы',filter:requested.view==='attention'?'attention':'all',query:'',reviewFilters:reviewAnswerFilters({...emptyReviewFilters(),ratings:requested.scope?.ratings?.map(String)||[]},requested.view==='answered'?'answered':requested.view==='unanswered'?'unanswered':'all'),scroll:{...saved.scroll,'Отзывы':0}});setShowReviewComplaints(false);}else{Object.assign(saved,{page:'Вопросы',questionQuery:'',questionKind:'',questionFilter:requested.view==='answered'?'answered':requested.view==='unanswered'?'unanswered':'all',scroll:{...saved.scroll,'Вопросы':0}});setSelectedQuestions([]);}homeListTarget.current=null;}viewPreferences.current=saved;if(restoredScope.current&&restoredScope.current!==viewKey){workspaceLoader.current.clear();setResourceTimes({});setStats({});setQuality({});setSystem({});setMarketOverview(null);setGenerationMetrics(null);setAutoReplies({});setQuestionStats({});setQuestions([]);setReviews([]);setQuestionPage({total:0,offset:0,has_more:false});setReviewPage({total:0,offset:0,has_more:false});setSelectedQuestions([]);setQuestionLoading(false);setQuestionLoadError('');setShowReviewComplaints(false);}restoredScope.current=viewKey;reviewViews.current.clear();reviewSearchRequest.current++;productSearchRequest.current++;questionSearchRequest.current++;setReviewFilters(reviewAnswerFilters(saved.reviewFilters));setFilter(saved.filter==='context'?'all':saved.filter);setQuery(saved.query);setProductQuery(saved.productQuery);setQuestionQuery(saved.questionQuery);setQuestionFilter(saved.questionFilter);setQuestionKind(saved.questionKind);setPage(requested?(requested.kind==='reviews'?'Отзывы':'Вопросы'):restoredWorkspacePage(previousScope,page,saved.page,nav.map(([,name])=>name)));setSelected([]);setViewReady(viewKey);},[logged,ready,viewKey]);
  useEffect(()=>{persistView()},[viewReady,page,filter,reviewFilters,query,productQuery,questionQuery,questionFilter,questionKind]);
  useEffect(()=>{
    if(!logged||!ready||viewReady!==viewKey)return;
    const request=++sectionSequence.current;
    const isCurrent=()=>request===sectionSequence.current;
    scrollReady.current=false;setSectionLoading(true);setSectionError('');
    const primary=page==='Отзывы'?()=>findReviews(0,false,filter,true):page==='Вопросы'?()=>findQuestions():undefined;
    const report=(e:unknown)=>{if(isCurrent())setSectionError(e instanceof Error?e.message:'Не удалось загрузить раздел')};
    async function load(){
      try{await loadWorkspaceSection({loadPrimary:primary,loadSupport:()=>refresh(page,false,currentUser.role,isCurrent),onSupportError:report,isCurrent})}
      catch(e){if(!primary)report(e)}
      finally{if(isCurrent())setSectionLoading(false)}
    }
    void load();return()=>{sectionSequence.current++}
  },[logged,ready,page,settingsTab,viewReady,listScopeKey]);
  useEffect(()=>{if(!logged||viewReady!==viewKey)return;const saver=createScrollSaver(()=>{if(!scrollReady.current)return;viewPreferences.current.scroll={...(viewPreferences.current.scroll||{}),[page]:window.scrollY};persistView()});const saveScroll=()=>saver.schedule();window.addEventListener('scroll',saveScroll,{passive:true});return()=>{window.removeEventListener('scroll',saveScroll);saver.flush()}},[logged,viewReady,page,filter,reviewFilters,query,productQuery,questionQuery,questionFilter,questionKind]);
  useEffect(()=>{if(!logged||viewReady!==viewKey||sectionLoading||reviewLoading||questionLoading)return;const target=Number(viewPreferences.current.scroll?.[page])||0;const frame=requestAnimationFrame(()=>{window.scrollTo({top:target,behavior:'instant'});scrollReady.current=true});return()=>cancelAnimationFrame(frame)},[page,viewReady,sectionLoading,reviewLoading,questionLoading]);
  useEffect(()=>{const preventLoss=(event:BeforeUnloadEvent)=>{if(Object.values(pendingEdits).some(Boolean)||Object.values(settingsChangesRef.current).some(Boolean)){event.preventDefault();event.returnValue=''}};window.addEventListener('beforeunload',preventLoss);return()=>window.removeEventListener('beforeunload',preventLoss)},[pendingEdits]);
  useEffect(() => { let stopped=false;async function initialize(){try{let r;try{r=await api('/auth/session','GET',undefined,12000)}catch(e){if((e as {status?:number}).status!==401)throw e;const status=await api('/auth/status','GET',undefined,12000);if(!stopped){setInitialized(status.initialized);setReady(true)}return}if(stopped)return;setCsrf(r.csrf);setCurrentUser(r.user||{});setLogged(true);setStartupPhase('workspace');if(!r.user?.must_change_password){await refresh('shell',false,r.user?.role)}if(!stopped)setReady(true)}catch(e){if(!stopped)setStartupError(e instanceof Error?e.message:'Не удалось подключиться к серверу.')}}void initialize();return()=>{stopped=true}},[]);

  useEffect(()=>{try{const saved=JSON.parse(sessionStorage.getItem('registration-receipt')||'null');if(saved?.receipt&&saved?.username)setRegistrationReceipt(saved)}catch{}if(window.location.hash.startsWith('#invite=')){setUsername('');setRegistering(true)}},[]);
  useEffect(()=>{
    if(!logged||!isRegistrationApprover)return;
    const poller=createBackgroundPoller({load:()=>api('/registration-requests'),onValue:(rows:Row[])=>{setRegistrationRequests(rows);setRegistrationError('')},onError:()=>setRegistrationError('Не удалось обновить заявки. Нажмите «Обновить».'),isVisible:()=>!document.hidden,idleDelay:30000,errorDelay:90000});
    const wake=()=>poller.wake();poller.start();poller.wake();document.addEventListener('visibilitychange',wake);
    return()=>{poller.stop();document.removeEventListener('visibilitychange',wake)};
  },[logged,isRegistrationApprover]);
  async function refreshTeam(){const results=await Promise.all([api('/users'),isRegistrationApprover?api('/registration-requests'):Promise.resolve([])]);setUsers(results[0]);setRegistrationRequests(results[1]);setRegistrationError('')}
  useEffect(()=>{if(logged&&currentUser.role==='owner'&&page==='Настройки'&&settingsTab==='team')void refreshTeam().catch(()=>setRegistrationError('Не удалось загрузить команду. Нажмите «Обновить».'))},[logged,currentUser.role,page,settingsTab]);

  useEffect(()=>{let prefs=defaultVoicePrefs;try{prefs={...defaultVoicePrefs,...JSON.parse(window.localStorage.getItem('wb_voice_prefs')||'{}')}}catch{}setVoicePrefs(prefs);voicePrefsRef.current=prefs;setVoiceEnabled(true);voiceEnabledRef.current=true;window.localStorage.setItem('wb_voice_enabled','true')},[]);
  useEffect(()=>{conversationRef.current=conversation},[conversation]);
  useEffect(()=>{contextRef.current=context},[context]);
  useEffect(()=>()=>{stopWakeListening();cancelManualRecording()},[]);
  useEffect(()=>{if(!logged||!assistantEnabled||page!=='Ассистент'||currentUser.must_change_password)cancelManualRecording()},[logged,assistantEnabled,page,currentUser.must_change_password]);
  useEffect(()=>{if((!assistantEnabled||!voicePrefs.autoStart)&&wakeMonitor.current){stopWakeListening();return}if(assistantEnabled&&logged&&!currentUser.must_change_password&&voice.stt&&voicePrefs.autoStart&&!wakeMonitor.current)void startWakeListening().then(()=>setWakeEnabled(Boolean(wakeMonitor.current))).catch(()=>{setWakeEnabled(false);setNotice('Не удалось включить микрофон. Текстовый чат доступен; для голосового ввода проверьте разрешение браузера.')})},[assistantEnabled,logged,currentUser.must_change_password,voice.stt,voicePrefs.autoStart]);
  useEffect(()=>{setBatchJob(current=>batchProgressJob(jobs,stores.active,current))},[jobs,stores.active]);
  useEffect(()=>{setSelected(current=>{const next=current.filter(id=>reviews.some(r=>r.id===id&&!r.is_answered));return next.length===current.length?current:next})},[reviews]);
  useEffect(()=>{setSelectedQuestions(current=>{const next=current.filter(id=>questions.some(q=>q.id===id&&!q.is_answered));return next.length===current.length?current:next})},[questions]);
  useEffect(()=>{for(const job of jobs)if(!jobStatuses.current[job.id])jobStatuses.current[job.id]=job.status},[jobs]);
  useEffect(() => {
    if (!logged || !['Настройки','Отзывы','Вопросы'].includes(page) || (page==='Настройки'&&!['connections','automation'].includes(settingsTab))) return;
    const poller=createBackgroundPoller({load:()=>Promise.all([api('/jobs?compact=true'),api('/auto-replies/status')]),isVisible:()=>document.visibilityState==='visible',isActive:()=>activeJobs.current,idleDelay:30000,errorDelay:90000,onValue:async([items,status]:[Row[],Row])=>{
      activeJobs.current=needsFastJobPolling(items,stores.active);
      setBatchJob(current=>batchProgressJob(items,stores.active,current));
      const finished=(items as Row[]).filter(job=>job.result?.account_id===stores.active&&['queued','running'].includes(jobStatuses.current[job.id])&&['completed','failed','interrupted','cancelled'].includes(job.status));
      for(const job of items as Row[])jobStatuses.current[job.id]=job.status;
      setJobs(items);setAutoReplies(status);
      if(page==='Отзывы'&&finished.some(job=>['drafts','single_draft','draft_recheck','reviews','scheduled_publication','publication_reconcile','wb_publish_send'].includes(job.kind)))await findReviews();
      if(page==='Вопросы'&&finished.some(job=>['question_drafts','single_question_draft','questions','scheduled_publication','publication_reconcile'].includes(job.kind)||job.kind==='draft_recheck'&&job.result?.manual_question_check)){await findQuestions();const scope=visibleScope.current;const stats=await api('/questions/stats');if(scope===visibleScope.current)setQuestionStats(stats)}
    }});poller.start();poller.wake();const wake=()=>poller.wake();document.addEventListener('visibilitychange',wake);return()=>{poller.stop();document.removeEventListener('visibilitychange',wake)};
  }, [logged,page,settingsTab,filter,reviewFilters,query,questionFilter,questionQuery,questionKind,stores.active,currentUser.id]);
  useEffect(() => {
    // Detailed sync status is only rendered in connection settings.
    if (!logged || page!=='Настройки' || settingsTab!=='connections') return;
    const poller=createBackgroundPoller({load:()=>api('/sync/status'),onValue:setSyncReport,isVisible:()=>document.visibilityState==='visible'});poller.start();const wake=()=>poller.wake();document.addEventListener('visibilitychange',wake);return()=>{poller.stop();document.removeEventListener('visibilitychange',wake)};
  },[logged,page,settingsTab]);
  const viewingNotifications=page==='Уведомления';
  useEffect(()=>{
    if(!logged||!ready||!currentUser.id||currentUser.must_change_password)return;
    let stopped=false;
    const visible=()=>!stopped&&document.visibilityState==='visible';
    const poller=createBackgroundPoller({load:()=>loadNotificationSnapshot(api,{acknowledge:viewingNotifications,includeHistory:viewingNotifications,isCurrent:visible,onSnapshot:value=>{setNotifications(current=>viewingNotifications?value:{...value,history:current.history||[]});setNotificationError('')}}),isVisible:visible,idleDelay:viewingNotifications?15000:45000,errorDelay:90000,onError:()=>setNotificationError('Не удалось обновить уведомления. Повторим автоматически.')});
    notificationPoller.current=poller;poller.start();poller.wake();
    const wake=()=>poller.wake();document.addEventListener('visibilitychange',wake);
    return()=>{stopped=true;poller.stop();if(notificationPoller.current===poller)notificationPoller.current=null;document.removeEventListener('visibilitychange',wake)};
  },[logged,ready,currentUser.id,currentUser.must_change_password,viewingNotifications]);
  async function logoutAccount(){if(!leaveSettings())return;if(loggingOut)return;setLoggingOut(true);setError('');try{await Promise.all(Array.from(draftFlushers.current.values()).map(flush=>flush()));await endSession(api);try{stopWakeListening();stopSpeaking();cancelManualRecording()}catch{}setCsrf('');setCurrentUser({});setLogged(false);try{for(const key of Object.keys(sessionStorage))if(key.startsWith('draft-job:')||key.startsWith('draft-edit:')||key.startsWith('manual-question:')||key==='registration-receipt')sessionStorage.removeItem(key)}catch{}window.location.replace(window.location.pathname);}catch(e){setError(e instanceof Error?e.message:'Не удалось выйти. Повторите попытку.');setLoggingOut(false)}}
  async function login(e: FormEvent) { e.preventDefault(); await run(async () => { if(!initialized && password !== confirmation) throw new Error('Пароли не совпадают'); const path=registering?'/auth/register':initialized?'/auth/login':'/auth/setup';const payload=registering?{username,password}:initialized?{username,password}:{username,password,confirmation,display_name:'Владелец'};const r = await api(path,'POST',payload); if(registering){setRegistrationReceipt(r);try{sessionStorage.setItem('registration-receipt',JSON.stringify(r))}catch{}setPassword('');setConfirmation('');window.history.replaceState(null,'',window.location.pathname);return;} setCsrf(r.csrf); setCurrentUser(r.user||{}); setCurrentPassword(r.user?.must_change_password?password:''); setPassword(''); setConfirmation(''); setInitialized(true); setLogged(true);if(registering){window.history.replaceState(null,'',window.location.pathname);setInviteToken('');} if(!r.user?.must_change_password){await refresh('shell',false,r.user?.role);} }); }
  async function send(value = input, waitForVoice = false) {
    if (!assistantEnabled) { setError('Ассистент отключён владельцем. Включите его в настройках автоматизации.'); return; }
    if (!value.trim()) return;
    setInput(''); setMessages(m => [...m, { role: 'user', text: value }]);
    await run(async () => { const result = await api('/chat', 'POST', { text: value, voice_mode:waitForVoice, conversation_id: conversationRef.current, selection: Object.fromEntries(Object.entries(contextRef.current).filter(([k,v]) => k.startsWith('selected_') && typeof v === 'string')) }); conversationRef.current=result.conversation_id;contextRef.current=result.context;setConversation(result.conversation_id); setContext(result.context); setMessages(m => [...m, { role: 'assistant', text: result.text }]); if (Array.isArray(result.data) && result.data[0]?.rating) { setReviews(result.data); setSelected(result.data.map((r: Row) => r.id)); } if(voiceEnabledRef.current&&voice.tts){const spoken=result.speech_text||result.text;if(waitForVoice)await speakText(spoken);else void speakText(spoken)} await refresh(); });
  }
  async function speakText(text:string) {
    if(!voice.tts||!text.trim())return;const generation=++speechGeneration.current;setVoiceBusy(true);setError('');
    try {
      if(audioPlayer.current){audioPlayer.current.pause();audioCompletion.current?.()}
      for(const chunk of speechChunks(text)){
        if(generation!==speechGeneration.current)break;
        const blob=await apiAudio('/voice/tts',{text:chunk,speaker:voicePrefsRef.current.speaker||voice.default_speaker||'aidar'});if(generation!==speechGeneration.current)break;const player=new Audio(URL.createObjectURL(blob));player.playbackRate=Number(voicePrefsRef.current.rate)||1;audioPlayer.current=player;
        await new Promise<void>((resolve,reject)=>{let done=false;const finish=(failure?:Error)=>{if(done)return;done=true;URL.revokeObjectURL(player.src);if(audioPlayer.current===player)audioPlayer.current=null;if(audioCompletion.current===cancel)audioCompletion.current=null;failure?reject(failure):resolve()};const cancel=()=>finish();audioCompletion.current=cancel;player.onended=()=>finish();player.onerror=()=>finish(new Error('Не удалось воспроизвести голосовой ответ'));player.play().catch(()=>finish(new Error('Браузер не разрешил воспроизвести голосовой ответ')))});
      }
    }
    catch(e){setError(e instanceof Error?e.message:'Не удалось озвучить ответ')}finally{if(generation===speechGeneration.current)setVoiceBusy(false)}
  }
  function stopSpeaking(){speechGeneration.current++;if(audioPlayer.current)audioPlayer.current.pause();audioCompletion.current?.();audioCompletion.current=null;audioPlayer.current=null;setVoiceBusy(false)}
  function updateVoicePrefs(next:Row){const safe={...voicePrefs,...next};safe.rate=Math.max(.75,Math.min(1.3,Number(safe.rate)||1));safe.listenSeconds=Math.max(10,Math.min(60,Number(safe.listenSeconds)||25));safe.wakeWord=String(safe.wakeWord||'брат').trim().toLowerCase().slice(0,30)||'брат';setVoicePrefs(safe);voicePrefsRef.current=safe;window.localStorage.setItem('wb_voice_prefs',JSON.stringify(safe))}
  async function executeVoiceCommand(command:string){
    const normalized=command.toLowerCase();const destinations:Record<string,string>={'открой историю':'История действий','открой отзывы':'Отзывы','покажи отзывы':'Отзывы','открой товары':'Товары','открой аналитику':'Аналитика','открой очередь':'Очередь','открой настройки':'Настройки','открой безопасность':'Безопасность','на главную':'Сегодня'};
    for(const [phrase,destination] of Object.entries(destinations)){if(normalized.includes(phrase)){setPage(destination);await speakText('Открываю раздел '+destination);return true}}
    if(/поставь автоответы на паузу|останови автоответы/.test(normalized)){const status=await api('/auto-replies/pause','POST');setAutoReplies(status);setSchedule(await api('/settings/schedule'));await speakText('Автоответы поставлены на паузу');return true}
    if(/запусти автоответы|включи автоответы/.test(normalized)){const status=await api('/auto-replies/start','POST');setAutoReplies(status);setSchedule(await api('/settings/schedule'));await speakText('Автоответы запущены');return true}
    return false;
  }
  function stopWakeListening(){const current=wakeMonitor.current;if(!current)return;clearInterval(current.timer);current.processor.disconnect();current.source.disconnect();current.stream.getTracks().forEach((track:MediaStreamTrack)=>track.stop());void current.context.close();wakeMonitor.current=null;setWakeEnabled(false);setWakeAwake(false)}
  async function startWakeListening(){
    if(wakeMonitor.current||manualVoiceRef.current!=='idle')return;if(!voice.stt)throw new Error('Локальное распознавание речи не готово. Запустите update.bat.');
    const stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true,noiseSuppression:true,autoGainControl:true}});if(manualVoiceRef.current!=='idle'){stream.getTracks().forEach(track=>track.stop());return}const context=new AudioContext();await context.resume();const source=context.createMediaStreamSource(stream);const monitor:Row={stream,context,source,processor:null,chunks:[],preRoll:[],speechStarted:false,lastVoiceAt:0,speechStartedAt:0,interruptChunks:[],interruptStarted:false,interruptLastVoiceAt:0,interruptStartedAt:0,interruptProcessing:false,phase:'wake',processing:false,listenUntil:0,endRequested:false};
    const processor=await createAudioCapture(context,chunk=>{let energy=0;for(let i=0;i<chunk.length;i+=8)energy+=chunk[i]*chunk[i];const level=Math.sqrt(energy/Math.max(1,Math.ceil(chunk.length/8))),now=Date.now();if(monitor.phase==='speaking'){if(level>.012){if(!monitor.interruptStarted){monitor.interruptStarted=true;monitor.interruptStartedAt=now}monitor.interruptLastVoiceAt=now}if(monitor.interruptStarted)monitor.interruptChunks.push(chunk);return}if(!monitor.speechStarted){monitor.preRoll.push(chunk);if(monitor.preRoll.length>100)monitor.preRoll.shift()}if(level>.009){if(!monitor.speechStarted){monitor.speechStarted=true;monitor.speechStartedAt=now;monitor.chunks.push(...monitor.preRoll);monitor.preRoll=[]}monitor.lastVoiceAt=now}if(monitor.speechStarted)monitor.chunks.push(chunk)});monitor.processor=processor;if(manualVoiceRef.current!=='idle'){await releaseCapture(monitor);return}source.connect(processor);processor.connect(context.destination);
    monitor.timer=window.setInterval(async()=>{
      const now=Date.now();
      if(monitor.phase==='speaking'){
        if(!monitor.interruptStarted||monitor.interruptProcessing||now-monitor.interruptLastVoiceAt<550&&now-monitor.interruptStartedAt<3000)return;
        const interruptChunks=monitor.interruptChunks.splice(0);monitor.interruptStarted=false;monitor.interruptProcessing=true;
        try{const form=new FormData();form.append('audio',wavFromAudio(interruptChunks,context.sampleRate),'interrupt.wav');const result=await api('/voice/stt','POST',form);if(/^(стоп|хватит|подожди|замолчи)$/i.test(String(result.text||'').trim())){monitor.endRequested=true;stopSpeaking();setNotice('Остановился. Чтобы продолжить, скажите «Брат».')}}catch{}finally{monitor.interruptProcessing=false}return;
      }
      if(monitor.processing)return;
      if((monitor.phase==='command'||monitor.phase==='dialogue')&&!monitor.speechStarted&&Date.now()>monitor.listenUntil){monitor.phase='wake';setWakeAwake(false);setNotice('Разговор завершён. Чтобы обратиться снова, скажите «Брат».')}
      if(!monitor.speechStarted||now-monitor.lastVoiceAt<700&&now-monitor.speechStartedAt<12000)return;
      const chunks=monitor.chunks.splice(0);monitor.speechStarted=false;monitor.preRoll=[];if(chunks.reduce((sum:number,item:Float32Array)=>sum+item.length,0)<context.sampleRate/3)return;
      monitor.processing=true;
      try{
        const form=new FormData();form.append('audio',wavFromAudio(chunks,context.sampleRate),'wake.wav');if(monitor.phase==='wake')form.append('wake_word',String(voicePrefsRef.current.wakeWord||'брат'));const result=await api(monitor.phase==='wake'?'/voice/wake':'/voice/stt','POST',form);const heard=String(result.text||'').trim();
        const wakeWord=String(voicePrefsRef.current.wakeWord||'брат').toLowerCase();const normalized=heard.toLowerCase().replace(/[^а-яёa-z0-9\s-]/g,' ').replace(/\s+/g,' ').trim();
        if(monitor.phase==='wake'&&(normalized===wakeWord||normalized.startsWith(wakeWord+' ')||normalized.endsWith(' '+wakeWord))){
          const greetings=['Слушаю вас','Да, я слушаю','Я здесь. Говорите'];monitor.phase='speaking';monitor.endRequested=false;setWakeAwake(true);setNotice('Слушаю вас…');await speakText(greetings[Math.floor(Math.random()*greetings.length)]);monitor.chunks.splice(0);if(monitor.endRequested){monitor.phase='wake';setWakeAwake(false);return}monitor.phase='command';monitor.listenUntil=Date.now()+15000;
        }else if((monitor.phase==='command'||monitor.phase==='dialogue')&&heard){
          const command=heard.trim();
          if(/^(стоп|отмена|отбой|хватит|заверши разговор)$/i.test(command)){monitor.phase='speaking';setNotice('Разговор завершён.');await speakText('Хорошо');monitor.chunks.splice(0);monitor.phase='wake';setWakeAwake(false);return}
          monitor.phase='speaking';monitor.endRequested=false;setNotice('Думаю над ответом…');if(!await executeVoiceCommand(command))await send(command,true);monitor.chunks.splice(0);if(monitor.endRequested){monitor.phase='wake';setWakeAwake(false);return}monitor.phase='dialogue';monitor.listenUntil=Date.now()+Number(voicePrefsRef.current.listenSeconds||25)*1000;setWakeAwake(true);setNotice('Я слушаю продолжение. Можно говорить без ключевого слова.');
        }
      }catch(e){const message=e instanceof Error?e.message:'Ошибка голосовой активации';if(!message.includes('Речь не распознана'))setError(message)}finally{monitor.processing=false}
    },200);wakeMonitor.current=monitor;setWakeEnabled(true);voiceEnabledRef.current=true;setVoiceEnabled(true);window.localStorage.setItem('wb_voice_enabled','true');
  }
  function manualPhase(phase:typeof manualVoiceRef.current){manualVoiceRef.current=phase;setManualVoicePhase(phase);setRecording(phase==='recording')}
  async function releaseCapture(current:Row){
    if(current.timer)clearTimeout(current.timer);
    try{current.processor?.disconnect();current.source?.disconnect()}catch{}
    current.stream?.getTracks().forEach((track:MediaStreamTrack)=>track.stop());
    if(current.context&&current.context.state!=='closed')await current.context.close().catch(()=>{});
  }
  function cancelManualRecording(){
    manualVoiceGeneration.current++;
    const current=recorder.current;recorder.current=null;if(current)void releaseCapture(current);
    manualPhase('idle');setMicLevel(0)
  }
  async function startRecording() {
    if(manualVoiceRef.current!=='idle'||!assistantEnabled||busy||voiceBusy)return;
    setError('');setNotice('');
    if(!voice.stt){setError('Распознавание речи на сервере недоступно. Проверьте раздел голосовых настроек.');return}
    if(!navigator.mediaDevices?.getUserMedia){setError('Браузер не предоставляет доступ к микрофону. Откройте сайт через HTTPS.');return}
    stopWakeListening();
    const generation=++manualVoiceGeneration.current;manualPhase('opening');
    const capture:Row={stream:null,context:null,source:null,processor:null,chunks:[],timer:0,lastMeter:0};
    recorder.current=capture;
    try{
      capture.stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true,noiseSuppression:true,autoGainControl:true}});
      if(generation!==manualVoiceGeneration.current){await releaseCapture(capture);return}
      const audioContext=new AudioContext();capture.context=audioContext;await audioContext.resume();
      if(audioContext.state!=='running')throw new Error('AudioContext suspended');
      if(generation!==manualVoiceGeneration.current){await releaseCapture(capture);return}
      capture.source=audioContext.createMediaStreamSource(capture.stream);
      capture.detector=createManualVoiceDetector(audioContext.sampleRate);
      capture.processor=await createAudioCapture(audioContext,chunk=>{
        if(recorder.current!==capture||manualVoiceRef.current!=='recording')return;
        capture.chunks.push(chunk);
        const state=capture.detector.push(chunk),now=window.performance.now();
        if(now-capture.lastMeter>=80){capture.lastMeter=now;setMicLevel(state.level)}
        if(state.finish==='send')void stopRecording();
        else if(state.finish==='empty'){cancelManualRecording();setError('Не слышу речи. Проверьте выбранный микрофон и громкость, затем повторите.')}
      });
      if(generation!==manualVoiceGeneration.current){await releaseCapture(capture);return}
      capture.source.connect(capture.processor);capture.processor.connect(audioContext.destination);
      // Safety limit also handles a device that produces no audio callbacks at all.
      capture.timer=window.setTimeout(()=>{if(recorder.current===capture){if(capture.detector.hasAudio())void stopRecording();else{cancelManualRecording();setError('Микрофон не передал звук. Проверьте устройство ввода.')}}},27000);
      for(const track of capture.stream.getAudioTracks())track.addEventListener('ended',()=>{if(recorder.current===capture){cancelManualRecording();setError('Микрофон отключён. Подключите устройство и повторите.')}},{once:true});
      manualPhase('recording');
    }catch(e){
      if(recorder.current===capture){recorder.current=null;manualPhase('idle');setMicLevel(0);
        const name=(e as Error)?.name;
        setError(name==='NotAllowedError'?'Нет доступа к микрофону. Разрешите его для этого сайта в браузере.':name==='NotFoundError'?'Микрофон не найден. Подключите или выберите устройство ввода.':'Не удалось начать запись. Проверьте микрофон и обновите страницу.')}
      await releaseCapture(capture)
    }
  }
  async function stopRecording() {
    const current=recorder.current;if(!current||manualVoiceRef.current!=='recording')return;
    const generation=manualVoiceGeneration.current;recorder.current=null;manualPhase('recognizing');setMicLevel(0);
    const sampleRate=current.context.sampleRate,hasAudio=current.detector.hasAudio();
    await releaseCapture(current);
    if(generation!==manualVoiceGeneration.current)return;
    if(!hasAudio){manualPhase('idle');setError('Запись пуста. Проверьте выбранный микрофон и повторите.');return}
    try{
      const form=new FormData();form.append('audio',wavFromAudio(current.chunks,sampleRate),'voice.wav');
      const result=await api('/voice/stt','POST',form,30000);
      if(generation!==manualVoiceGeneration.current)return;
      const text=String(result.text||'').trim();if(!text)throw new Error('Речь не распознана. Повторите команду.');
      manualPhase('thinking');await send(text,true);
    }catch(e){if(generation===manualVoiceGeneration.current)setError(e instanceof Error?e.message:'Не удалось распознать речь')}
    finally{if(generation===manualVoiceGeneration.current)manualPhase('idle')}
  }
  function toggleVoice(){const enabled=!voiceEnabled;voiceEnabledRef.current=enabled;setVoiceEnabled(enabled);window.localStorage.setItem('wb_voice_enabled',String(enabled));if(!enabled)stopSpeaking()}
  async function downloadPortable(){
    if(portablePassword.length<12)throw new Error('Пароль копии должен содержать не менее 12 символов');
    if(portablePassword!==portableConfirmation)throw new Error('Пароли копии не совпадают');
    const result=await apiDownload('/portable/export',{password:portablePassword});const url=URL.createObjectURL(result.blob);const link=document.createElement('a');link.href=url;link.download=result.filename;document.body.appendChild(link);link.click();link.remove();URL.revokeObjectURL(url);setPortablePassword('');setPortableConfirmation('');setNotice('Зашифрованная копия скачана. Сохраните файл и пароль отдельно.');
  }
  async function restorePortable(){
    if(!restoreFile)throw new Error('Выберите файл .wbai');const form=new FormData();form.append('file',restoreFile);form.append('password',restorePassword);await api('/portable/restore','POST',form);setRestoreFile(null);setRestorePassword('');await refresh();setNotice('Данные восстановлены. SAFE MODE и TEST MODE включены. API-ключ при необходимости подключите заново.');
  }
  async function generateDraft(review:Row,instruction=''){
    if(draftLocks.current.has(review.id))return;draftLocks.current.add(review.id);const scope=visibleScope.current;
    setDraftWorking(current=>({...current,[review.id]:{status:'queued'}}));setDraftErrors(current=>({...current,[review.id]:''}));
    try{const draft=await singleDraftJob(review.id,instruction,job=>{setDraftWorking(current=>({...current,[review.id]:job}));setJobs(current=>[job,...current.filter(item=>item.id!==job.id)])});if(scope!==visibleScope.current)return;
      acceptReviewDraft(review.id,draft);setNotice('Ответ подготовлен. Проверьте его перед отправкой.');
    }catch(e){setDraftErrors(current=>({...current,[review.id]:e instanceof Error?e.message:'Не удалось подготовить ответ'}))}
    finally{draftLocks.current.delete(review.id);setDraftWorking(current=>{const next={...current};delete next[review.id];return next})}
  }
  async function generateQuestionDraft(question:Row,instruction=''){
    if(draftLocks.current.has(question.id))return;draftLocks.current.add(question.id);const scope=visibleScope.current;setDraftWorking(current=>({...current,[question.id]:{status:'queued'}}));setDraftErrors(current=>({...current,[question.id]:''}));
    try{if(question.draft)await draftFlushers.current.get(question.draft.id)?.();const draft=await singleDraftJob(question.id,instruction,job=>setDraftWorking(current=>({...current,[question.id]:job})));if(scope!==visibleScope.current)return;setQuestions(current=>current.map(item=>item.id===question.id?{...item,draft,status:'draft_ready'}:item));setNotice('Ответ на вопрос подготовлен.');}
    catch(e){setDraftErrors(current=>({...current,[question.id]:e instanceof Error?e.message:'Не удалось подготовить ответ'}))}
    finally{draftLocks.current.delete(question.id);setDraftWorking(current=>{const next={...current};delete next[question.id];return next})}
  }
  async function generateSelected(){
    if(!selected.length||batchBusy)return;setBatchBusy(true);setError('');
    try{let storage=null;try{storage=sessionStorage}catch{};const job=await startSelectedDrafts({api,reviewIds:selected,userId:currentUser.id,storeId:stores.active,storage});setBatchJob(job);setJobs(current=>[job,...current.filter(item=>item.id!==job.id)]);setNotice('Выбранные отзывы поставлены в очередь. Готовые ответы и Ваши правки сохраняются.')}
    catch(e){setError(e instanceof Error?e.message:'Не удалось запустить подготовку выбранных ответов')}
    finally{setBatchBusy(false)}
  }
  async function deleteMemory(id: string) {
    setBusy(true); setError(''); setNotice('');
    try {
      await api('/memory/' + encodeURIComponent(id), 'DELETE');
      setMemories(current => current.filter(item => item.id !== id));
      setNotice('Правило удалено из памяти ассистента.');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Не удалось удалить правило');
    } finally {
      setBusy(false);
    }
  }
  async function deleteAction(id: string) {
    setBusy(true); setError(''); setNotice('');
    try {
      await api('/actions/' + encodeURIComponent(id), 'DELETE');
      setActions(current => current.filter(item => item.id !== id));
      setNotice('Запись о правиле удалена из истории действий.');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Не удалось удалить запись');
    } finally {
      setBusy(false);
    }
  }
  const pending = actions.filter(a => a.status === 'pending').length;
  const activeSync = syncReport.stores?.find((store:Row)=>store.store_id===activeStore.id)?.kinds || {};
  const lastReviewsAt = activeSync.reviews?.last_success_at ? new Date(activeSync.reviews.last_success_at) : null;
  const syncSummary = (kind:'products'|'reviews'|'questions') => {
    const item=activeSync[kind];
    if(!item||item.state==='never')return {tone:'idle',title:'Ещё не синхронизировались',detail:'Нажмите кнопку синхронизации'};
    if(['queued','running'].includes(item.state))return {tone:'working',state:item.state,progress:item.progress||0,processed:item.processed||0,phase:item.phase||'',updatedAt:item.updated_at||'',title:item.state==='queued'?'В очереди':'Выполняется',detail:'Прогресс '+(item.progress||0)+'%'};
    if(['failed','interrupted','cancelled'].includes(item.state))return {tone:'error',title:statusLabel[item.state]||item.state,detail:item.message||'Откройте историю синхронизаций'};
    return {tone:'success',count:item.last_success_count??item.processed??0,title:item.last_success_at?new Date(item.last_success_at).toLocaleString('ru'):'Синхронизация завершена',detail:'Обработано: '+(item.last_success_count??item.processed??0)};
  };
  const productSync=syncSummary('products'),reviewSync=syncSummary('reviews'),questionSync=syncSummary('questions');
  const reviewsStale = !lastReviewsAt || Date.now() - lastReviewsAt.getTime() > 24 * 3600 * 1000;
  const openReviews = () => { setListScope(null);const view=context.last_result_ids?.length?'context':filter; if(view==='context')setFilter(view);setPage('Отзывы');void run(()=>findReviews(0,false,view)); };
  const openAnalyticsQueue=(negativeText:boolean)=>{
    setListScope(null);
    viewPreferences.current.scroll={...(viewPreferences.current.scroll||{}),'Отзывы':0};
    setShowReviewComplaints(false);setQuery('');setFilter('all');setSelected([]);
    setReviewFilters({...emptyReviewFilters(),answers:['unanswered'],ratings:negativeText?['1','2','3']:[],text:negativeText?['with_text']:[]});
    setPage('Отзывы');
  };
  const openAttention = () => {
    setListScope(null);
    viewPreferences.current.scroll={...(viewPreferences.current.scroll||{}),'Отзывы':0};
    setShowReviewComplaints(false);setQuery('');setFilter('all');
    setReviewFilters({...emptyReviewFilters(),ratings:['1','2','3']});setSelected([]);setPage('Отзывы');
  };
  const openHomeList=(id:string,kind:'reviews'|'questions',view:'all'|'answered'|'attention'|'unanswered',scope?:ListScope)=>void run(async()=>{
    if(id!==stores.active){
      homeListTarget.current={id,kind,view,scope};
      try{await selectStore(id)}catch(error){homeListTarget.current=null;throw error}
      return;
    }
    setListScope(scope||null);
    const target=kind==='reviews'?'Отзывы':'Вопросы';
    viewPreferences.current.scroll={...(viewPreferences.current.scroll||{}),[target]:0};
    setError('');
    if(kind==='reviews'){
      setShowReviewComplaints(false);setQuery('');setFilter(view==='attention'?'attention':'all');
      setReviewFilters(reviewAnswerFilters({...emptyReviewFilters(),ratings:scope?.ratings?.map(String)||[]},view==='answered'?'answered':view==='unanswered'?'unanswered':'all'));
      setSelected([]);setReviews([]);setReviewPage({total:0,offset:0,limit:30,has_more:false});
    }else{
      setQuestionQuery('');setQuestionKind('');setQuestionFilter(view==='answered'?'answered':view==='unanswered'?'unanswered':'all');
      setSelectedQuestions([]);setQuestions([]);setQuestionPage({total:0,offset:0,limit:30,has_more:false});
    }
    setPage(target);
  });

  const openDashboardList=(target:DashboardListTarget)=>openHomeList(target.storeId,target.kind,target.unanswered?'unanswered':'all',{...target});
  const openCatalogList=(kind:'reviews'|'questions',productId?:string,unanswered=false)=>openHomeList(stores.active,kind,unanswered?'unanswered':'all',{kind,storeId:stores.active,days:overviewDays,product:productId?{id:productId,name:products.find(p=>p.id===productId)?.name||'Выбранный товар'}:undefined});
  const listContext=(kind:'reviews'|'questions',items:Row[])=>{
    const current=listScope?.kind===kind&&listScope.storeId===stores.active?listScope:null;
    const productOptions=Array.from(new Map(items.filter(r=>r.product?.id).map(r=>[String(r.product.id),String(r.product.name||'Товар')])).entries());
    const selectedProduct=current?.product||(kind==='reviews'?reviewFilters.product:null);
    if(selectedProduct&&!productOptions.some(([id])=>id===selectedProduct.id))productOptions.unshift([selectedProduct.id,selectedProduct.name]);
    return <div className="glass-list-context">
      <label>Товар <select aria-label="Фильтр по товару" value={selectedProduct?.id||''} onChange={e=>{const id=e.target.value;if(kind==='reviews')setReviewFilters({...reviewFilters,product:null});setListScope({...current,kind,storeId:stores.active,product:id?{id,name:productOptions.find(([value])=>id===value)?.[1]||'Выбранный товар'}:undefined});setSelected([]);setSelectedQuestions([])}}><option value="">Все товары</option>{productOptions.map(([id,name])=><option key={id} value={id}>{name}</option>)}</select></label>
      {current&&(current.period||current.days)?<span>Период: {current.period?{today:'сегодня',week:'неделя',month:'месяц'}[current.period]:current.days+' дн.'} <button type="button" onClick={()=>setListScope({...current,period:undefined,days:undefined})} aria-label="Снять фильтр периода">×</button></span>:null}
    </div>
  };

  if (!ready) return <StartupScreen theme={glassTheme} motion={glassPreferences.motion} phase={startupPhase} error={startupError} onRetry={()=>window.location.reload()}/>;
  if (!logged) return <AuthScreen theme={glassTheme} motion={glassPreferences.motion} registering={registering} initialized={initialized} username={username} password={password} confirmation={confirmation} busy={busy} error={error} receipt={registrationReceipt} onUsername={setUsername} onPassword={setPassword} onConfirmation={setConfirmation} onSubmit={login} onToggle={()=>{setRegistering(!registering);setUsername('');setPassword('');setConfirmation('');setError('')}} onCheck={()=>run(async()=>{if(!registrationReceipt)return;const result=await api('/auth/registration/status','POST',{receipt:registrationReceipt.receipt});const saved={...registrationReceipt,...result};setRegistrationReceipt(saved);try{sessionStorage.setItem('registration-receipt',JSON.stringify(saved))}catch{}})} onLogin={()=>{setUsername(registrationReceipt?.username||username);setRegistrationReceipt(null);setRegistering(false);setPassword('');setError('');try{sessionStorage.removeItem('registration-receipt')}catch{}}}/>;
  if (currentUser.must_change_password) return <main className="login access-login glass-entry" data-glass-theme={glassTheme||'pearl'} data-glass-motion={glassPreferences.motion?'on':'off'}><div className="login-card glass-entry-card"><div className="glass-entry-brand"><span className="glass-entry-mark" aria-hidden="true">М<span>·</span></span><span className="glass-entry-wordmark">Ассистент<strong>маркетплейсов</strong></span></div><LogoutButton pending={loggingOut} onLogout={()=>void logoutAccount()}/><p className="eyebrow">БЕЗОПАСНОСТЬ АККАУНТА</p><h1>Замените временный пароль</h1><p className="muted">{currentUser.display_name}, придумайте личный пароль. После замены потребуется войти ещё раз.</p><form onSubmit={e=>{e.preventDefault();run(async()=>{if(newPassword!==newPasswordConfirmation)throw new Error('Новые пароли не совпадают');await api('/auth/password','POST',{current_password:currentPassword,new_password:newPassword});setCsrf('');setLogged(false);setCurrentUser({});setCurrentPassword('');setNewPassword('');setNewPasswordConfirmation('');});}}><label>Временный пароль<input type="password" minLength={1} autoComplete="current-password" value={currentPassword} onChange={e=>setCurrentPassword(e.target.value)} required autoFocus/></label><label>Новый пароль<input type="password" minLength={12} autoComplete="new-password" value={newPassword} onChange={e=>setNewPassword(e.target.value)} required/></label><label>Повторите новый пароль<input type="password" minLength={12} autoComplete="new-password" value={newPasswordConfirmation} onChange={e=>setNewPasswordConfirmation(e.target.value)} required/></label><button className="primary" disabled={busy||newPassword.length<12}>Сохранить новый пароль →</button></form>{error&&<div className="error">{error}</div>}<small>Пароль должен содержать не менее 12 символов.</small></div></main>;

  return <div className="shell experience-shell workspace-design" data-appearance={appearance} data-layout={studioLayout?'studio':undefined} data-glass-theme={glassTheme} data-glass-lights={glassTheme?(glassPreferences.lights?'on':'off'):undefined} data-glass-motion={glassTheme?(glassPreferences.motion?'on':'off'):undefined} data-glass-sculpture-motion={glassTheme?(glassPreferences.sculptureMotion?'on':'off'):undefined} style={glassTheme?{'--glass-opacity':(100-glassPreferences.transparency)/100,'--glass-blur':glassPreferences.blur+'px','--glass-speed':glassPreferences.speed/100,'--glass-brightness':glassPreferences.brightness/100} as CSSProperties:undefined}><WorkspaceBackdrop/>{appearanceOpen&&<AppearanceSettings value={appearance} onChange={changeAppearance} onClose={closeAppearance} glassPreferences={glassPreferences} changeGlass={changeGlass}/>}<WorkspaceTransition section={page} store={stores.active||''} loading={sectionLoading}/>{commandOpen&&studioLayout&&<WorkspaceCommandPalette nav={nav} role={currentUser.role} section={page} onSelect={chooseWorkspacePage} onClose={closeCommand}/>}
    <AppSidebar glassTheme={glassTheme} lightCount={glassPreferences.lightCount} onCommand={studioLayout?openCommand:undefined} user={currentUser} stores={stores} page={page} nav={nav.filter(([,name])=>name!=='Сторнирование штрафов'||currentUser.role==='owner')} pending={pending} unread={notifications.unread??0} busy={busy} loggingOut={loggingOut} onPage={chooseWorkspacePage} onStore={chooseWorkspaceStore} onLogout={()=>void logoutAccount()}/>
    <SectionRefreshProvider><main className={"main "+(sectionLoading?"is-section-loading":"")}><WorkspaceTopbar page={page} activeStore={stores.active} onAppearance={openAppearance} onCommand={studioLayout?openCommand:undefined} glassAppearance={glassTheme?{theme:glassTheme,onChange:changeAppearance,motion:glassPreferences.motion,onMotion:()=>changeGlass({...glassPreferences,motion:!glassPreferences.motion})}:undefined} reviewTools={page==='Отзывы'?{storePicker:<select aria-label="Выбрать магазин" title={activeStore.name} value={stores.active||''} disabled={busy||!(stores.items||[]).length} onChange={event=>chooseWorkspaceStore(event.target.value)}>{!stores.active&&<option value="">Нет магазина</option>}{(stores.items||[]).map((store:Row)=><option key={store.id} value={store.id}>{store.name}</option>)}</select>,sectionPicker:<WorkspaceSectionPicker nav={nav} role={currentUser.role} page={page} unread={notifications.unread??0} onPage={chooseWorkspacePage}/>,search:activeStore.provider==='wb'&&canManageStore&&showReviewComplaints?undefined:<><ClearableSearch aria-label="Поиск по отзывам" placeholder="Текст, товар или бренд" value={query} onChange={setQuery} clearDisabled={busy} onClear={()=>void run(()=>findReviews(0,false,filter,false,reviewFilters,''))} onKeyDown={e=>{if(e.key==='Enter')run(()=>findReviews())}}/><ActionButton label="Найти" pendingLabel="Ищем…" successLabel="Найдено" disabled={busy} onAction={()=>runWithResult(()=>findReviews())}/></>,state:<ReviewHeader compact publicationState={feedbackPublication('reviews')} automation={reviewAutomation} assistantEnabled={assistantEnabled} canManage={canManageStore} loading={reviewLoading||sectionLoading} count={reviews.length} total={sectionLoading&&!reviews.length?null:reviewPage.total??null}/>,logout:()=>void logoutAccount(),loggingOut}:undefined} reviewSections={page==='Отзывы'&&activeStore.provider==='wb'&&canManageStore?{complaints:showReviewComplaints,onChange:setShowReviewComplaints}:undefined} approver={isRegistrationApprover} requestCount={registrationRequests.length} registrationError={registrationError} pending={pending} assistantEnabled={assistantEnabled} busy={busy} unread={notifications.unread??0} notifications={notifications} stores={stores.items||[]} notificationError={notificationError} testMode={security.test_mode===true} safeMode={security.safe_mode===true} modeKnown={currentUser.role==='owner'&&resourceTimes.security?.stale===false} realPublishEnabled={security.real_publish_enabled===true} onTeam={()=>{setPage('Настройки');setSettingsTab('team')}} onApproval={()=>setApprovalOpen(true)} onPreview={()=>notificationPoller.current?.wake()} onNotifications={()=>setPage('Уведомления')}/>
      <SectionRefreshSlot busy={busy} active={sectionLoading||(page==='Отзывы'&&reviewLoading)||(page==='Вопросы'&&questionLoading)} title={page==='Память'?'Правила ответов':page}/>
      {error && <div className="error alert" role="alert">{error}<button onClick={() => setError('')}>×</button></div>}{notice && <div className="workspace-toast" role="status">{notice}<button aria-label="Закрыть уведомление" onClick={()=>setNotice('')}>×</button></div>}
      <div className="body" data-section={page} data-settings-tab={page==='Настройки'?settingsTab:undefined}>{sectionError&&<div className="generation-notice" role="status">{sectionError}<button onClick={()=>run(()=>refresh())}>Повторить загрузку</button></div>}
      {!assistantEnabled && ['Ассистент','Отзывы','Вопросы'].includes(page) && <section className="card" role="status"><h3>Подготовка ответов выключена</h3><p>Ассистент отключён владельцем. Генерация сейчас не выполняется.</p>{currentUser.role==='owner'?<button className="primary" disabled={busy} aria-busy={busy} onClick={()=>run(toggleAssistant)}>Включить ассистента</button>:<p className="muted">Владелец может включить его в настройках автоматизации.</p>}</section>}

      {page === 'Ассистент' && (() => {
        const studio = studioLayout;
        const newConversation = () => {setConversation(null);setMessages([]);setContext({});};
        const notice = !assistantEnabled&&<div className="notice">
          <b>Ассистент отключён владельцем.</b> Чат, голос и генерация новых ответов приостановлены.
        </div>;
        const intro = <>
          <div className="spark">{studio?<AppIcon name="Ассистент"/>:'✦'}</div>
          <h2>С чего начнём сегодня?</h2>
          <p>Помогу разобраться с отзывами и вопросами покупателей,{studio?' ':<br/>}подготовить точные и дружелюбные ответы.</p>
        </>;
        const prompts = [
          {text:'Что сегодня требует внимания?', icon:studio?'Аналитика':'История действий'},
          {text:'Покажи отзывы без ответа', icon:'Отзывы'},
          {text:'Покажи пять негативных отзывов', icon:'filters'},
          {text:'Какие ответы ждут подтверждения?', icon:studio?'Очередь ответов':'check'},
        ];
        const suggestions = <div className="suggestions">
          {prompts.map(({text,icon})=><button key={text} disabled={busy||!assistantEnabled} onClick={()=>send(text)}>
            <span><AppIcon name={icon}/></span>
            {studio?<span className="suggestion-label">{text}</span>:text}
            <b><AppIcon name="arrow-up-right"/></b>
          </button>)}
        </div>;
        const privacyNote = <div className="private-note">
          {studio?<AppIcon name="shield"/>:'⛨ '}Переписка хранится в общей базе приложения.
        </div>;
        const foundReviews = context.last_result_ids?.length > 0 && <button className="inline-action" onClick={openReviews}>
          Открыть найденные отзывы ({context.last_result_ids.length}) →
        </button>;
        const conversationBody = messages.map((m,i)=><div key={i} className={'message '+m.role}>
          <div className="message-avatar">{m.role==='assistant'?(studio?<AppIcon name="Ассистент"/>:'✦'):'М'}</div>
          <div className="message-content">
            <b>{m.role==='assistant'?'Ассистент':'Вы'}</b><p>{m.text}</p>
            {m.role==='assistant'&&<button className="speak-message" disabled={!assistantEnabled||!voice.tts||voiceBusy} onClick={()=>speakText(m.text)}>
              {studio?<AppIcon name="speaker"/>:'🔊'} Озвучить
            </button>}
          </div>
        </div>);
        const manualActive=manualVoicePhase!=='idle';
        const voiceStatus=!assistantEnabled?'Голосовой режим отключён':manualVoicePhase==='opening'?'Подключаем микрофон…':recording?'Говорите · отправлю после паузы':manualVoicePhase==='recognizing'?'Распознаю речь…':voiceBusy?'Ассистент говорит…':manualVoicePhase==='thinking'?'Готовлю ответ…':wakeAwake?'Диалог активен · я слушаю':wakeEnabled?'Микрофон активен · скажите «'+(voicePrefs.wakeWord||'брат')+'»':voice.stt&&ai.available===true?`${ai.selected} · голос готов`:!voice.stt&&resourceTimes.voice?.stale===false?'Распознавание речи недоступно':ai.available===false?'AI на сервере недоступен':'Проверяем готовность AI…';
        const voiceStatusTone=!assistantEnabled?'unavailable':recording||wakeAwake||wakeEnabled?'ready':manualActive||voiceBusy?'pending':voice.stt&&ai.available===true?'ready':!voice.stt&&resourceTimes.voice?.stale===false||ai.available===false?'unavailable':'pending';
        const composer = <form className="composer" onSubmit={e=>{e.preventDefault();if(!manualActive)send();}}>
          <textarea aria-label="Сообщение ассистенту" disabled={!assistantEnabled}
            placeholder={assistantEnabled?'Напишите, что нужно сделать…':'Ассистент отключён'}
            value={input} onChange={e=>setInput(e.target.value)}
            onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();if(!busy&&!manualActive)send();}}}
          />
          <div>
            <small className="manual-voice-status" data-tone={voiceStatusTone} role="status">{voiceStatus}
              {recording?<span aria-hidden="true" className="manual-voice-meter"><i style={{transform:`scaleX(${micLevel})`}}/></span>:<span className="dot"/>}
            </small>
            <div className="composer-actions">
              <button type="button" className={'voice-toggle '+(voiceEnabled?'active':'')} disabled={!assistantEnabled||!voice.tts}
                onClick={toggleVoice} aria-label={voiceEnabled?'Выключить озвучивание':'Включить озвучивание'}>
                <AppIcon name={voiceEnabled?'speaker':'speaker-off'}/>
              </button>
              <button type="button" className={'microphone '+(recording?'active':'')} disabled={!assistantEnabled||(!recording&&(busy||voiceBusy||manualActive||!voice.stt))}
                onClick={recording?stopRecording:startRecording} aria-label={recording?'Остановить запись':'Говорить с ассистентом'}>
                <AppIcon name={recording?'stop':'microphone'}/>
              </button>
              <button className="send" disabled={!assistantEnabled||busy||manualActive||!input.trim()} aria-label="Отправить сообщение">
                <AppIcon name="arrow-up"/>
              </button>
            </div>
          </div>
        </form>;
        const footer = <small className="composer-note">
          {wakeEnabled?'Скажите «Брат». После ответа продолжайте разговор без повторения ключевого слова.':'Нажмите микрофон, говорите и сделайте паузу. Можно остановить запись повторным нажатием.'}
        </small>;
        const storeContext = <>
          <p className="eyebrow">КОНТЕКСТ МАГАЗИНА</p><h3>На вашем контроле</h3>
          <div className="context-stat"><span>Без ответа</span><b>{stats.unanswered??'—'}</b></div>
          <div className="context-stat"><span>Вопросы без ответа</span><b>{questionStats.unanswered??'—'}</b></div>
          <div className="context-stat"><span>Ручная проверка</span><b className="orange">{stats.manual??'—'}</b></div>
          <div className="context-stat"><span>Черновики</span><b>{stats.drafts??'—'}</b></div>
          <button className="subtle full" onClick={()=>setPage('Главная')}>Открыть обзор →</button>
          <hr/>
          <div className="context-note">
            <span>{studio?<AppIcon name="shield"/>:'⛨'}</span><b>Решения остаются за вами</b>
            <p>{publicationModeText(security,activeStore.publication_state)}</p>
          </div>
          <hr/>
          <details className="conversation-history">
            <summary>История разговоров ({conversations.length})</summary>
            {conversations.length?conversations.map(c=><div className="conversation" key={c.id}>
              <button onClick={()=>run(async()=>{setConversation(c.id);setMessages(await api('/conversations/'+c.id));setContext(c.context);})}>{c.title}</button>
              <button aria-label="Переименовать разговор" onClick={async()=>{const title=await askText('Название разговора',c.title);if(title)run(async()=>{await api('/conversations/'+c.id,'PATCH',{title});await refresh();});}}>✎</button>
              <button aria-label="Удалить разговор" onClick={()=>run(async()=>{await api('/conversations/'+c.id,'DELETE');if(conversation===c.id){setConversation(null);setMessages([]);}await refresh();})}>×</button>
            </div>):<p className="muted">Здесь появятся ваши разговоры.</p>}
          </details>
        </>;

        if(studio)return <StudioChatCanvas
          theme={glassTheme} storeName={activeStore.name} provider={activeStore.provider} empty={messages.length===0} onNewConversation={newConversation}
          storeContext={storeContext} notice={notice} intro={intro} suggestions={suggestions}
          privacyNote={privacyNote} conversation={conversationBody} results={foundReviews} composer={composer} footer={footer}
        />;

        return <div className="assistant-layout">
          <section className="chat">
            <div className="section-title">
              <div><p className="eyebrow">ПОМОЩНИК ВАШЕЙ КОМАНДЫ</p><h1>Ассистент маркетплейсов</h1></div>
              <div className="button-row"><button className="subtle" onClick={newConversation}>＋ Новый разговор</button></div>
            </div>
            <div className="chat-scroll">
              {notice}
              {messages.length===0?<div className="welcome">{intro}{suggestions}{privacyNote}</div>:conversationBody}
              {foundReviews}
            </div>
            {composer}{footer}
          </section>
          <aside className="context-panel">{storeContext}</aside>
        </div>;
      })()}

      {page === 'Главная' && <section className="home-dashboard">
        <HomeWelcome storeName={activeStore.name} glassTheme={glassTheme} studio={studioLayout} busy={busy} onRefresh={()=>runWithResult(async()=>{setHomeChartRefresh(value=>value+1);await refresh()})}/>
        <HomeIncoming key={currentUser.id} refreshToken={homeChartRefresh} busy={busy} studio={studioLayout} glassTheme={glassTheme} storeId={stores.active||''} storeName={activeStore.name} onDashboardList={openDashboardList} onAssistant={()=>chooseWorkspacePage('Ассистент')}
          decision={{count:resourceTimes.actions?(currentUser.role==='owner'||stores.active?pending:null):null,scope:currentUser.role==='owner'?'Все магазины и правила':activeStore.name,owner:currentUser.role==='owner',limited:actions.length>=100,stale:resourceTimes.actions?.stale===true}}
          owner={currentUser.role==='owner'} feedScope={currentUser.id+':'+currentUser.role}
          onApproval={()=>setApprovalOpen(true)} onHistory={()=>setPage('История действий')}
          onOpenStore={(id,kind,answered)=>openHomeList(id,kind,answered?'answered':'all')}/>
      </section>}

      {page === 'Сторнирование штрафов' && (currentUser.role==='owner'&&activeStore.provider==='wb'&&activeStore.id?<PenaltyArtifacts key={activeStore.id} storeId={activeStore.id} storeName={activeStore.name}/>:<section className="card"><h1>Сторнирование штрафов</h1><p>Для подготовки финансовых документов выберите магазин Wildberries. Раздел доступен владельцу.</p></section>)}

      {page === 'Аналитика' && <section className="home-analytics analytics-workspace" id="store-analytics">
        <MarketplaceOverview overview={marketOverview as any} days={overviewDays} activeId={stores.active} busy={busy||sectionLoading} onPeriod={(days)=>run(()=>setMarketPeriod(days))} onSelect={(id)=>run(()=>selectStore(id))}/>
        <AnalyticsStoreSummary name={activeStore.name||marketName} stats={stats} quality={quality} days={overviewDays} storeId={stores.active||''} onOpenQueue={openAnalyticsQueue}/>
        <StoreControl storeId={stores.active||''} name={activeStore.name||marketName} days={overviewDays} onOpen={(kind,id)=>openCatalogList(kind,id,true)}/>
        <ProductFeedbackInsights key={"feedback:"+stores.active} storeId={stores.active} stats={stats.period_days===overviewDays?stats:{period_days:overviewDays}} onAttention={openAttention} onReviews={(product,negative)=>{setListScope(null);viewPreferences.current.scroll={...(viewPreferences.current.scroll||{}),'Отзывы':0};const filters=negativeProductFilters(product,overviewDays);if(!negative)filters.ratings=[];setShowReviewComplaints(false);setReviewFilters(filters);setFilter('all');setQuery('');setSelected([]);setPage('Отзывы');}}/>
        <OperationsCenter key={currentUser.role==='owner'?'all':stores.active} onAttention={busy?undefined:(id)=>openHomeList(id,'reviews','attention')} refreshToken={homeChartRefresh} allMarkets={currentUser.role==='owner'} onConnections={()=>{setSettingsTab('connections');setPage('Настройки')}}/>
        {currentUser.role==='owner'&&<details className="analytics-technical"><summary>Технические показатели и диагностика <span aria-hidden="true">⌄</span></summary><GenerationMetrics key={stores.active||'unassigned'} metrics={generationMetrics}/></details>}
      </section>}


      {page === 'Отзывы' && <section className="reviews-workspace">
        {activeStore.provider==='wb'&&canManageStore&&showReviewComplaints?<ReviewComplaintsList key={stores.active} assistantEnabled={assistantEnabled}/>:<>
        <h1 className="sr-only">Отзывы</h1>
        <BatchDraftPanel jobs={jobs} job={batchJob?.result?.account_id===stores.active?batchJob:null} busy={batchBusy} canManage={canManageStore} publicationState={feedbackPublication('reviews')} onCancel={()=>{if(batchJob)void run(async()=>{setBatchJob(await api('/jobs/'+batchJob.id+'/cancel','POST'))})}} onReview={()=>void run(()=>findReviews())}/>
        {reviewLoadError&&<div role="alert" className="save-error">Не удалось загрузить отзывы по выбранным условиям. {reviewLoadError} <button onClick={()=>void run(()=>findReviews())}>Повторить загрузку отзывов</button></div>}<ReviewWorkbench key={stores.active} externalOwnerStore={process.env.NEXT_PUBLIC_EXTERNAL_REPLY_INTAKE_UI==='1'&&currentUser.role==='owner'?stores.active:undefined} reviews={reviews} selected={selected} canManage={Boolean(canManageStore)} loading={reviewLoading||sectionLoading} hasError={Boolean(reviewLoadError)} controls={<>
        {filter==='context'&&<p className="muted">Показаны отзывы из чата. <button className="link" onClick={()=>{setFilter('all');void run(()=>findReviews(0,false,'all'));}}>Показать все отзывы</button></p>}
        {filter==='attention'&&<div className="review-attention-filter" aria-label="Активный фильтр"><strong>Нужно решение</strong><span>{(reviewPage.total||0).toLocaleString('ru-RU')}</span><button type="button" onClick={()=>{setFilter('all');void run(()=>findReviews(0,false,'all'));}}>Снять фильтр</button></div>}
        {listContext('reviews',reviews)}
        <div className="reviews-filter-bar" role="region" aria-label="Поиск и фильтры отзывов">{filter!=='attention'&&<ReviewAnswerTabs value={filter==='all'?(reviewFilters.answers.length===1?reviewFilters.answers[0]:'all'):filter==='unanswered'?'unanswered':'all'} busy={busy||reviewLoading} onChange={answer=>{const next=reviewAnswerFilters(filter==='all'?reviewFilters:legacyReviewFilters(filter),answer);setReviewFilters(next);setFilter('all');setSelected([]);void run(()=>findReviews(0,false,'all',false,next));}}/>}
        <div className="toolbar review-search-toolbar compact-queue-filters"><ReviewFilters value={filter==='all'||filter==='attention'?reviewFilters:legacyReviewFilters(filter)} scope={viewKey} busy={busy} onApply={value=>{const next=reviewAnswerFilters(value);const view=filter==='attention'?'attention':'all';setReviewFilters(next);setFilter(view);setSelected([]);void run(()=>findReviews(0,false,view,false,next));}}/>
        <FeedbackActions count={selected.length} eligible={eligibleReviews.length} canManage={canManageStore} busy={batchBusy||busy||reviewLoading} canGenerate={assistantEnabled} onSelect={()=>setSelected(eligibleReviews.slice(0,100).map(r=>r.id))} onClear={()=>setSelected([])} onGenerate={()=>void generateSelected()}/></div></div>
        </>} onToggle={id=>setSelected(s=>s.includes(id)?s.filter(item=>item!==id):[...s,id].slice(0,100))} renderDetail={r => <ReviewCard key={r.id} detail review={r} automatic={Boolean(assistantEnabled&&reviewAutomation.enabled)} checked={selected.includes(r.id)} toggle={() => setSelected(s => s.includes(r.id) ? s.filter(id => id !== r.id) : [...s, r.id].slice(0,100))} busy={Boolean(reviewOperations[r.id]?.busy)} operationError={reviewOperations[r.id]?.error||''} ruleCheckJob={r.draft&&jobs.find(job=>job.kind==='draft_recheck'&&['queued','running'].includes(job.status)&&job.result?.retry_draft_id===r.draft?.id&&job.result?.account_id===stores.active)} assistantEnabled={assistantEnabled} generating={Boolean(draftWorking[r.id])} generationPhase={draftWorking[r.id]?.status||'running'} generationError={draftErrors[r.id] || ''} canManage={Boolean(canManageStore)} generate={(instruction) => generateDraft(r, instruction)} recheck={()=>runReview(r.id,async()=>{const job=await api('/drafts/'+r.draft.id+'/recheck-rules','POST');setJobs(current=>[job,...current.filter(item=>item.id!==job.id)]);jobStatuses.current[job.id]=job.status;activeJobs.current=true;setNotice('Повторная проверка поставлена в очередь. Текст ответа сохранён.');})} storageKey={'draft-edit:'+currentUser.id+':'+stores.active+':'+r.draft?.id} onRegister={registerDraft} publish={()=>runReview(r.id,async()=>{await api('/actions/publish','POST',{review_ids:[r.id]});await refresh();setApprovalOpen(true)})} onPending={value=>setPendingEdits(current=>current[r.id]===value?current:{...current,[r.id]:value})} save={(text,revision)=>saveReviewDraft(r,text,revision)} feedback={(rating,reasons)=>runReview(r.id,async()=>{const updated=await api('/drafts/'+r.draft.id+'/feedback','POST',{rating,reasons});const draft=await api('/drafts/'+r.draft.id);acceptReviewDraft(r.id,draft);setNotice('Оценка сохранена.');})}/>} footer={<>
          {reviewPage.has_more && <button className="full" disabled={busy} onClick={()=>run(()=>findReviews(reviewPage.offset+reviewPage.limit,true))}>Показать ещё</button>}
          {!reviews.length && !reviewLoading && !reviewLoadError && !sectionLoading && <Empty text={query.trim() || filter !== 'all' || reviewFilterCount(reviewFilters)>0 ? 'По выбранным условиям отзывы не найдены. Измените запрос или фильтр.' : 'Отзывов пока нет. Подключите активный магазин и выполните синхронизацию в настройках.'}/>}
        </>}/></>}
      </section>}

      {page === 'Вопросы' && <section className="questions-workspace">
        <ReviewHeader kind="questions" automation={questionAutomationState} publicationState={feedbackPublication('questions')} assistantEnabled={assistantEnabled} canManage={canManageStore} loading={questionLoading||sectionLoading} count={questions.length} total={sectionLoading&&!questions.length?null:questionPage.total??null}/>
        <BatchDraftPanel kind="questions" jobs={jobs} job={questionBatch} busy={busy} canManage={canManageStore} publicationState={feedbackPublication('questions')} onCancel={()=>{if(questionBatch)void run(async()=>{const job=await api('/jobs/'+questionBatch.id+'/cancel','POST');setJobs(current=>current.map(item=>item.id===job.id?job:item))})}} onReview={()=>void run(()=>findQuestions())}/>
        {questionLoadError&&<div role="alert" className="save-error">Не удалось загрузить вопросы. {questionLoadError} <button onClick={()=>void run(()=>findQuestions())}>Повторить загрузку</button></div>}
        <ReviewWorkbench key={stores.active} externalOwnerStore={process.env.NEXT_PUBLIC_EXTERNAL_REPLY_INTAKE_UI==='1'&&currentUser.role==='owner'?stores.active:undefined} kind="questions" reviews={questions} selected={selectedQuestions} canManage={Boolean(canManageStore)} loading={questionLoading||sectionLoading} hasError={Boolean(questionLoadError)} controls={<>{listContext('questions',questions)}
        <QuestionFilters stats={questionStats} value={questionFilter} query={questionQuery} topic={questionKind} busy={busy||questionLoading} onChange={value=>{setQuestionFilter(value);setSelectedQuestions([]);void run(()=>findQuestions(0,false,value))}} onQuery={setQuestionQuery} onTopic={value=>{setQuestionKind(value);setSelectedQuestions([]);void run(()=>findQuestions(0,false,questionFilter,value))}} onSearch={()=>runWithResult(()=>findQuestions())} onClearSearch={()=>void run(()=>findQuestions(0,false,questionFilter,questionKind,''))}/>
        <FeedbackActions count={selectedQuestions.length} eligible={eligibleQuestions.length} canManage={canManageStore} busy={busy||questionLoading} canGenerate={assistantEnabled} onSelect={()=>setSelectedQuestions(eligibleQuestions.slice(0,100).map(q=>q.id))} onClear={()=>setSelectedQuestions([])} onGenerate={()=>void run(()=>generateQuestions(true))}><button type="button" disabled={busy||!assistantEnabled} onClick={()=>void run(()=>generateQuestions(false))}>Подготовить новые вопросы</button><button type="button" disabled={busy} onClick={()=>void run(()=>syncWildberries('questions'))}>Обновить с маркетплейса</button></FeedbackActions>
        </>} onToggle={id=>setSelectedQuestions(current=>current.includes(id)?current.filter(x=>x!==id):[...current,id].slice(0,100))} renderDetail={q=><QuestionCard detail key={q.id} question={q} automatic={Boolean(assistantEnabled&&questionAutomation.enabled)} checked={selectedQuestions.includes(q.id)} toggle={()=>setSelectedQuestions(current=>current.includes(q.id)?current.filter(id=>id!==q.id):[...current,q.id].slice(0,100))} busy={busy} assistantEnabled={assistantEnabled} canManage={Boolean(canManageStore)} generating={Boolean(draftWorking[q.id])} generationError={draftErrors[q.id]||''} generate={(instruction)=>generateQuestionDraft(q,instruction)} onEvidenceSaved={saved=>{if(viewKey!==visibleScope.current)return;if(saved.draft)setQuestions(current=>current.map(item=>item.id===q.id?{...item,draft:saved.draft,status:saved.draft.quality?.passed?'draft_ready':'manual_review'}:item));if(saved.verification_job){const job=saved.verification_job;setJobs(current=>[job,...current.filter(item=>item.id!==job.id)]);jobStatuses.current[job.id]=job.status;activeJobs.current=true}setNotice(saved.message||'Подбор сохранён.')}} manualStorageKey={manualQuestionKey(currentUser.id,stores.active,q.id)} manualSave={currentUser.role==='owner'&&q.marketplace==='wb_question'?(text,revision)=>saveManualQuestionDraft(q,text,revision):undefined} manualCheckPending={Boolean(q.draft&&jobs.some(job=>job.kind==='draft_recheck'&&job.result?.manual_question_check&&job.result?.retry_draft_id===q.draft.id&&['queued','running'].includes(job.status)))} recheckManual={()=>run(async()=>{const scope=visibleScope.current;const job=await api('/drafts/'+q.draft.id+'/recheck-rules','POST');if(scope!==visibleScope.current)return;setJobs(current=>[job,...current.filter(item=>item.id!==job.id)]);jobStatuses.current[job.id]=job.status;activeJobs.current=true;setNotice('Проверка сохранённого текста поставлена в очередь.')})} save={(text,revision)=>saveQuestionDraft(q,text,revision)} onRegister={registerDraft} storageKey={'draft-edit:'+currentUser.id+':'+stores.active+':'+q.draft?.id} generationPhase={draftWorking[q.id]?.status||'running'} publish={()=>run(async()=>{await api('/questions/'+q.id+'/publish','POST');await refresh();setApprovalOpen(true);setNotice('Ответ подготовлен к публикации. Проверьте и подтвердите его.');})}/>} footer={<>
          {questionPage.has_more&&<button className="full" disabled={busy} onClick={()=>run(()=>findQuestions(questionPage.offset+questionPage.limit,true))}>Показать ещё</button>}
          {!questions.length&&!questionLoading&&!questionLoadError&&!sectionLoading&&<Empty text={questionQuery.trim()||questionKind||questionFilter!=='all'?'По выбранным условиям вопросы не найдены.':'Вопросов пока нет. Данные поступают по расписанию магазина.'}/>}
        </>}/>
      </section>}



      {page === 'Товары' && <section className="products-workspace"><p className="eyebrow">БАЗА ЗНАНИЙ О ТОВАРАХ</p><h1>Товары</h1><CrossCatalogUploads key={'cross-catalog:'+stores.active} storeId={stores.active} owner={currentUser.role==='owner'}/><p className="muted">Показано {products.length} из {productPage.total||0}</p><ProductLibrary key={'library:'+stores.active} search={<div className="catalog-inline-search"><ClearableSearch aria-label="Поиск товаров, в том числе по артикулу производителя" placeholder="Название, бренд, категория или артикул" value={productQuery} onChange={setProductQuery} clearDisabled={busy} onClear={()=>void run(()=>findProducts(0,false,productKnowledge,productSort,''))} onKeyDown={e=>{if(e.key==='Enter')run(()=>findProducts())}}/><ActionButton label="Найти" pendingLabel="Ищем…" successLabel="Найдено" disabled={busy} onAction={()=>runWithResult(()=>findProducts())}/></div>} serverSort={productSort} onSort={value=>{setProductSort(value);void run(()=>findProducts(0,false,productKnowledge,value))}} days={overviewDays} onOpenProduct={(kind,id)=>openCatalogList(kind,id)} products={products} filter={productKnowledge} onFilter={value=>{setProductKnowledge(value);void run(()=>findProducts(0,false,value))}} busy={busy} error={error} renderCard={p => <ProductKnowledgeCard key={p.id} product={p} busy={busy} owner={currentUser.role==='owner'} canManage={Boolean(canManageStore)} onDiscuss={()=>{setContext({...context,selected_product_id:p.id});setPage('Ассистент');setNotice('Выбран товар: '+p.name);}} onRefresh={refresh} onRun={run}/>}/>{productPage.has_more&&<button className="full" disabled={busy} onClick={()=>run(()=>findProducts(productPage.offset+productPage.limit,true))}>Показать ещё</button>}{!products.length && <Empty text="Синхронизируйте каталог выбранного магазина во вкладке «Настройки → Подключения»."/>}</section>}

      {editingAccess&&<AccessEditor user={editingAccess} stores={stores.items||[]} busy={busy} onClose={()=>setEditingAccess(null)} onSave={async(permissions,store_ids)=>{const saved=await runWithResult(async()=>{await api('/users/'+editingAccess.id,'PATCH',{permissions,store_ids});setUsers(await api('/users'));});if(!saved)throw new Error('Не удалось сохранить права. Проверьте подключение и повторите.');}}/>}
      {approvalOpen&&<ApprovalDialog busy={busy} error={error} onClose={()=>setApprovalOpen(false)}>{activeStore.provider==='wb'&&<button disabled={busy||!canManageStore} onClick={()=>run(async()=>{const result=await api('/publications/reconcile','POST');await refresh();setNotice(result.queued?'Сверка поставлена в очередь. Ожидают подтверждения: '+result.queued+'.':'Неподтверждённых публикаций нет.');})}>Сверить неопределённые публикации с WB</button>}{actions.map(a => <ActionCard key={a.id} action={a} busy={busy||!(a.kind==='memory'?currentUser.role==='owner':canManageStore)} confirm={manual_ack => run(async () => {await api('/actions/' + a.id + '/confirm', 'POST', {manual_ack}); await refresh();})} cancel={() => run(async () => {await api('/actions/' + a.id + '/cancel', 'POST'); await refresh();})} remove={() => deleteAction(a.id)} scope={scope => run(async () => {await api('/actions/' + a.id + '/memory','PATCH',{...a.payload,scope});await refresh();})}/>)}{!actions.length && <Empty text="Сейчас нет операций, требующих вашего решения."/>}</ApprovalDialog>}
      {page==='История действий'&&<ActivityHistory owner={currentUser.role==='owner'} revision={actions.map(a=>a.id+':'+a.status).join('|')+':'+memories.length}/>}

      {page === 'Уведомления' && <NotificationInbox data={notifications} stores={stores.items||[]} busy={busy} loadError={notificationError} onConnections={()=>{setSettingsTab('connections');setPage('Настройки')}} onAutomation={()=>{setSettingsTab('automation');setPage('Настройки')}} onHome={()=>setPage('Главная')}/>}
      {page === 'AI Skills' && currentUser.role==='owner' && <AiSkills/>}
      {page === 'Библиотека ответов' && currentUser.role==='owner' && <ReplyLibraryStatus onRule={(rule)=>{setRuleFocus(rule.text);setPage('Память');setNotice('Открыт проект правила для этого товара.')}} onOpen={(item)=>run(async()=>{await selectStore(item.store_id);setPage('Отзывы');setQuery(item.review_text.slice(0,80));const result=await api('/reviews/page?limit=30&q='+encodeURIComponent(item.review_text.slice(0,80)));setReviews(result.items);setReviewPage(result)})}/>}
      {page === 'Память' && <MemoryRules key={ruleFocus} initialText={styleRuleDraft?.text} initialKind={styleRuleDraft?.kind} onConsumeInitial={()=>setStyleRuleDraft(null)} initialSearch={ruleFocus} items={memories} products={products} owner={currentUser.role==='owner'} onRefresh={refresh} onDelete={deleteMemory} onPropose={async(text,scope,kind)=>{await api('/memory/propose','POST',{text,scope,kind});await refresh();setApprovalOpen(true)}}/>}



      {page === 'Настройки' && <section className="settings-workspace" data-section={settingsTab}><SettingsHeader active={settingsTab} onChange={setSettingsTab} owner={currentUser.role==='owner'} store={activeStore.name} dirty={Object.values(settingsChanges).some(Boolean)}/><div className="settings-personal-appearance"><div><strong>Оформление</strong><small>Личная настройка для этого браузера.</small></div><button type="button" onClick={openAppearance}>Выбрать оформление</button></div>{settingsTab==='automation'&&['queued','running'].includes(libraryState.job?.status)&&<div className="settings-state" role="status"><AppIcon name="История действий"/><div><b>Идёт проверка библиотеки ответов</b><span>Архив проверяется порциями в фоне. Свежие отзывы с текстом обрабатываются в приоритете, если включена подготовка ответов. Перед отправкой ответы проходят проверку.</span></div></div>}{security.safe_mode&&<div className="settings-state" role="status"><AppIcon name="shield"/><div><b>Отправка ответов заблокирована</b><span>Включена блокировка в разделе «Система». Она имеет приоритет над расписанием.</span></div></div>}
      {page === 'Настройки' && settingsTab === 'security' && currentUser.role==='owner' && <section className="settings-system-stack"><SettingsEditor title="Режим отправки" description="Эти ограничения действуют на все магазины и имеют приоритет над расписанием." resource="/settings/modes" initial={{safe_mode:Boolean(security.safe_mode),test_mode:Boolean(security.test_mode)}} onSaved={(_,submitted)=>setSecurity({...security,...submitted})}>{(v,change)=><><label className="check"><input type="checkbox" checked={v.safe_mode} onChange={e=>change({safe_mode:e.target.checked})}/> Блокировать отправку ответов</label><label className="check"><input type="checkbox" checked={v.test_mode} onChange={e=>change({test_mode:e.target.checked})}/> Тестовый режим — без отправки покупателям</label></>}</SettingsEditor><LiveCanaryPanel key={currentUser.id+':'+stores.active}/><details className="settings-advanced"><summary>Хранение и защита данных</summary><div className="metrics">{[['Хранение','На вашем сервере'],['Сторонний AI','Выключен'],['Поиск инструкций','Интернет'],['Ключ Wildberries',security.token==='ENCRYPTED'?'Зашифрован':security.token==='NOT_SET'?'Не подключён':security.token||'Проверяем…'],['Телеметрия','Выключена']].map(([n,v]) => <div className="metric" key={n}><span>{n}</span><b>{v}</b></div>)}</div></details><details className="settings-advanced"><summary>Поиск инструкций к товарам</summary><p className="muted">Если способ применения отсутствует в карточке товара, приложение ищет его в интернете по публичным названию и бренду товара. API-ключ, текст отзыва и данные покупателя в поисковый запрос не передаются.</p></details><details className="settings-advanced settings-backup-options"><summary>Переносимая зашифрованная копия</summary><div className="settings-detail-intro"><p className="muted">Отзывы, черновики, правила и настройки · файл .wbai</p><span className="pill green">AES-256-GCM</span></div><div className="portable-columns"><div><h4>1. Скачать копию</h4><label>Придумайте отдельный пароль<input type="password" minLength={12} autoComplete="new-password" value={portablePassword} onChange={e=>setPortablePassword(e.target.value)} placeholder="Минимум 12 символов"/></label><label>Повторите пароль<input type="password" minLength={12} autoComplete="new-password" value={portableConfirmation} onChange={e=>setPortableConfirmation(e.target.value)}/></label><button className="primary" disabled={busy||portablePassword.length<12||portablePassword!==portableConfirmation} onClick={()=>run(downloadPortable)}>Скачать зашифрованную копию</button><button onClick={()=>window.open('https://drive.google.com/drive/my-drive','_blank','noopener,noreferrer')}>Открыть Google Drive ↗</button><p className="muted">После скачивания загрузите файл .wbai в Google Drive. Пароль храните отдельно.</p></div><div><h4>2. Восстановить данные</h4><label>Файл копии<input type="file" accept=".wbai" onChange={e=>setRestoreFile(e.target.files?.[0]||null)}/></label><label>Пароль копии<input type="password" autoComplete="current-password" value={restorePassword} onChange={e=>setRestorePassword(e.target.value)}/></label><button disabled={busy||!restoreFile||restorePassword.length<12} onClick={()=>run(restorePortable)}>Восстановить из копии</button><p className="muted">Локальный пароль и текущая сессия сохранятся. Токены WB не входят в копию. После восстановления включаются SAFE MODE и TEST MODE.</p></div></div><details className="local-backups"><summary>Копии на сервере</summary><button disabled={busy} onClick={() => run(async () => {const r = await api('/backup','POST');setNotice('Создана копия: '+r.file);await refresh();})}>Создать копию на сервере</button>{security.backups?.map((b:string) => <small key={b}>{b}</small>)}</details></details><details className="settings-advanced"><summary>Диагностика соединений</summary><div className="table-wrap"><table><thead><tr><th>Время</th><th>Сервис</th><th>Операция</th><th>Результат</th></tr></thead><tbody>{security.audit?.map((a:Row) => <tr key={a.id}><td>{new Date(a.timestamp).toLocaleString('ru')}</td><td>{a.host}</td><td>{a.operation}</td><td>{a.status}</td></tr>)}</tbody></table></div></details></section>}
        {settingsTab==='connections'&&<MarketplaceConnection store={activeStore} stores={stores} name={marketName} connected={activeStore.connected} owner={currentUser.role==='owner'} canManage={canManageStore} busy={busy} token={token} setToken={setToken} config={connectionConfig} setConfig={setConnectionConfig} status={wbStatus} onSelect={(id:string)=>run(async()=>{if(!leaveSettings())return;await selectStore(id)})} onSave={()=>run(saveStoreToken)} onTest={()=>run(testStoreConnection)} onSync={(kind:'products'|'reviews'|'questions')=>run(()=>syncWildberries(kind))} productSync={productSync} reviewSync={reviewSync} questionSync={questionSync} addStore={currentUser.role==='owner'?<AddStorePanel provider={storeProvider} name={storeName} busy={busy} onProvider={setStoreProvider} onName={setStoreName} onAdd={()=>run(async()=>{await api('/stores','POST',{name:storeName,provider:storeProvider});setStoreName('');await refresh();})}/>:null}/>}
        {settingsTab==='answers'&&<ReplyStyleSettings onReview={(text,kind)=>{if(!leaveSettings())return;setStyleRuleDraft({text,kind});setRuleFocus('');commitPage('Память')}}/>}
        {settingsTab==='answers'&&<div className="two-columns"><SettingsEditor title="Модель ответов" description="Настройка подготовки черновиков. Проверка правил выполняется отдельно." resource="/settings/performance" initial={{mode:performance}} disabled={currentUser.role!=='owner'} onSaved={value=>setPerformance(value.mode)}>{(v,change)=><><div className="settings-model-state"><b>{ai.selected||security.model||'Модель на сервере'}</b><span className={'pill '+(ai.available===true?'green':ai.available===false?'amber':'')}>{ai.available===true?'Доступна':ai.available===false?'Недоступна':'Не проверена'}</span></div><label>Режим подготовки<select value={v.mode} onChange={e=>change({mode:e.target.value})}><option value="economy">Короткие ответы</option><option value="normal">Обычный</option><option value="quality">Развёрнутые ответы</option></select></label><p className="muted">Развёрнутые ответы могут готовиться дольше. Проверка правил обязательна во всех режимах.</p><button type="button" disabled={busy} onClick={()=>void run(refreshAi)}>Проверить доступность модели</button><details><summary>Технические сведения</summary><p>Установлено: {ai.models?.join(', ')||'Нет данных'}</p></details></>}</SettingsEditor><SettingsEditor title="Поиск сведений о товарах" description="Используется, если подтверждённых данных в карточке товара недостаточно." resource="/settings/search" initial={{provider:searchCfg.provider||'duckduckgo',api_key:''}} disabled={currentUser.role!=='owner'} onSaved={setSearchCfg}>{(v,change)=><><label>Поисковый сервис<select value={v.provider} onChange={e=>change({provider:e.target.value})}><option value="duckduckgo">DuckDuckGo — без ключа</option><option value="tavily">Tavily — по ключу</option></select></label>{v.provider==='tavily'&&<label>API-ключ<input type="password" value={v.api_key} onChange={e=>change({api_key:e.target.value})} placeholder={searchCfg.configured?'Ключ сохранён; оставьте пустым, чтобы сохранить его':'Введите ключ'} /></label>}<p className="muted">{searchCfg.status}</p></>}</SettingsEditor></div>}
        {settingsTab==='answers'&&<div className="card settings-link-card"><div><h3>Стиль и правила ответов</h3><p className="muted">Единое место для правил по товарам, брендам и категориям.</p></div><button onClick={()=>setPage('Память')}>Открыть правила ответов →</button></div>}
        {settingsTab==='answers'&&<details className="settings-advanced"><summary>Голосовой ассистент</summary><p className="muted">Для этого браузера. Изменения голоса сохраняются автоматически.</p><div className="two-columns"><div className="card"><div className="card-heading"><div><h3>Голосовой ассистент</h3><p className="muted">Vosk и Silero работают на сервере приложения. Аудио не передаётся стороннему AI.</p></div><span className={'pill '+(wakeEnabled?'green':'amber')}>{wakeEnabled?'Микрофон активен':'Микрофон выключен'}</span></div><label className="check switch-row"><input type="checkbox" checked={voicePrefs.autoStart||false} onChange={e=>updateVoicePrefs({autoStart:e.target.checked})}/><span><b>Запускать ожидание автоматически</b><small>После входа ожидается ключевое слово</small></span></label><label>Ключевое слово<input value={voicePrefs.wakeWord||'брат'} maxLength={30} onChange={e=>updateVoicePrefs({wakeWord:e.target.value})}/></label><label>Время ожидания продолжения, секунд<input type="number" min="10" max="60" value={voicePrefs.listenSeconds||25} onChange={e=>updateVoicePrefs({listenSeconds:Number(e.target.value)})}/></label><div className="button-row"><button disabled={!assistantEnabled||!voice.stt} onClick={()=>wakeMonitor.current?stopWakeListening():void startWakeListening().catch(()=>setError('Разрешите доступ к микрофону в браузере.'))}>{wakeEnabled?'Выключить микрофон':'Включить микрофон'}</button><button disabled={!assistantEnabled||!voice.tts||voiceBusy} onClick={()=>speakText('Здравствуйте. Голосовой ассистент готов к работе.')}>Проверить голос</button></div></div><div className="card"><h3>Звучание</h3><label>Голос<select value={voicePrefs.speaker||'aidar'} onChange={e=>updateVoicePrefs({speaker:e.target.value})}>{(voice.speakers||['aidar']).map((speaker:string)=><option key={speaker} value={speaker}>{speaker==='aidar'?'Aidar — мужской':speaker}</option>)}</select></label><label>Скорость<select value={voicePrefs.rate||1} onChange={e=>updateVoicePrefs({rate:Number(e.target.value)})}><option value={.85}>Спокойно</option><option value={1}>Обычно</option><option value={1.15}>Быстро</option><option value={1.3}>Очень быстро</option></select></label><p className="muted">Во время ответа скажите «стоп», «хватит», «подожди» или «замолчи», чтобы прервать озвучивание. После ответа можно продолжать разговор без ключевого слова.</p></div></div></details>}
        {settingsTab==='automation'&&currentUser.role==='owner'&&<section className="card assistant-master-settings"><div><h3>Работа ассистента</h3><p className="muted">Общее управление генерацией, автоответами и голосом во всех магазинах.</p></div><button type="button" className={assistantEnabled?'':'primary'} disabled={busy||sectionLoading} onClick={()=>run(toggleAssistant)}>{assistantEnabled?'Приостановить ассистента':'Включить ассистента'}</button></section>}
        {settingsTab==='automation'&&currentUser.role==='owner'&&<AutomationSettings schedule={schedule} busy={busy||sectionLoading} assistantEnabled={assistantEnabled} onComplaintToggle={async(storeId,enabled)=>{
          const saved=await api('/review-complaints/automation','PATCH',{store_id:storeId,enabled});
          if(saved.store_id!==storeId||saved.enabled!==enabled)throw new Error('Сервер не подтвердил настройку выбранного магазина.');
          workspaceLoader.current.clear();
          setSchedule(current=>({...current,complaint_automation:(current.complaint_automation||[]).map((item:Row)=>item.store_id===storeId?saved:item)}));
        }} onSave={async value=>{setSchedule(await api('/settings/schedule','PATCH',value));setAutoReplies(await api('/auto-replies/status'));setStores(await api('/stores'));}}/>}
        {settingsTab==='security'&&currentUser.role==='owner'&&<ServerDiagnostics/>}
        {((settingsTab==='security'&&currentUser.role==='owner')||(settingsTab==='answers'&&currentUser.role!=='owner'))&&<AccountSessions key={currentUser.id}/>}
        {settingsTab==='security'&&currentUser.role==='owner'&&security.database!=='POSTGRESQL'&&<div className="card settings-narrow"><div className="card-heading"><div><h3>Зашифрованная синхронизация</h3><p className="muted">Переносимые копии SQLite сохраняются на устройстве, где работает сервер. Для PostgreSQL используются серверные резервные копии.</p></div><span className={'pill '+(portableSync.enabled?'green':'')}>{portableSync.enabled?'Включена':'Выключена'}</span></div><label className="check switch-row"><input type="checkbox" checked={portableSync.enabled||false} onChange={e=>setPortableSync({...portableSync,enabled:e.target.checked})}/><span><b>Синхронизировать зашифрованные копии</b><small>API-ключи, пароль входа и сессии в копию не входят</small></span></label><label>Папка синхронизации<input value={portableSync.directory||''} onChange={e=>setPortableSync({...portableSync,directory:e.target.value})} placeholder="Путь к папке на сервере"/></label><label>Отдельный пароль копий<input type="password" minLength={12} value={syncPassword} onChange={e=>setSyncPassword(e.target.value)} placeholder={portableSync.configured?'Пароль копий уже сохранён на сервере':'Минимум 12 символов'}/></label><label>Каждые N часов<input type="number" min="1" max="720" value={portableSync.hours||24} onChange={e=>setPortableSync({...portableSync,hours:Number(e.target.value)})}/></label><div className="button-row"><button className="primary" disabled={busy||portableSync.enabled&&(!portableSync.directory||!portableSync.configured&&syncPassword.length<12)} onClick={()=>run(async()=>{const result=await api('/settings/portable-sync','PATCH',{enabled:Boolean(portableSync.enabled),directory:portableSync.directory||'',hours:Number(portableSync.hours||24),password:syncPassword});setSyncPassword('');setPortableSync(result);setNotice('Настройки зашифрованной синхронизации сохранены.');})}>Сохранить синхронизацию</button><button disabled={busy} onClick={()=>run(async()=>{if(!portableSync.directory?.trim())throw new Error('Укажите папку для копий.');if(!portableSync.configured&&syncPassword.length<12)throw new Error('Введите отдельный пароль копии длиной от 12 символов.');await api('/settings/portable-sync','PATCH',{enabled:true,directory:portableSync.directory,hours:Number(portableSync.hours||24),password:syncPassword});setSyncPassword('');const result=await api('/portable/sync-now','POST');await refresh();setNotice('Зашифрованная копия сохранена: '+result.file);})}>Сохранить и создать копию</button><button disabled={busy||!portableSync.last_file} onClick={()=>run(async()=>{const result=await api('/portable/verify','POST');setNotice('Копия проверена: '+result.file+'. Отзывов: '+result.reviews+', черновиков: '+result.drafts);})}>Проверить копию</button></div>{portableSync.last_file&&<p className="muted">Последний файл: {portableSync.last_file}</p>}</div>}
        {settingsTab==='security'&&currentUser.role==='owner'&&security.database==='POSTGRESQL'&&<div className="card settings-narrow"><h3>Серверные резервные копии</h3><p>База PostgreSQL копируется на сервере. Копирование не зависит от открытого браузера.</p>{system.server_backup?<><p>Последняя копия: {new Date(system.server_backup.created_at).toLocaleString('ru-RU')} · {system.server_backup.size_mb} МБ</p><p>{system.server_backup.catalog_verified?'Структура архива проверена.':'Проверка архива не подтверждена.'} {system.server_backup.restore_tested?'Пробное восстановление успешно.':'Пробное восстановление отдельно не подтверждено.'}</p></>:<p className="muted">Сведения о последней серверной копии ещё не получены. Это не означает, что копий нет.</p>}<p className="muted">Ключи и доступы в интерфейсе резервного копирования не отображаются.</p></div>}
        {settingsTab==='team'&&currentUser.role==='owner'&&<TeamAccess onAccess={user=>setEditingAccess(user)} users={users} requests={registrationRequests} approver={isRegistrationApprover} busy={busy} error={registrationError} onRefresh={()=>run(refreshTeam)} onDecision={(id,decision,position)=>run(async()=>{if(decision==='reject'&&!await askConfirm('Отклонить заявку?','Пользователь не получит доступ к приложению.'))return;await api('/registration-requests/'+id+'/decision','POST',{decision,position});await refreshTeam();setNotice(decision==='accept'?'Пользователь принят. Теперь он может войти.':'Заявка отклонена.');})} onDelete={user=>run(async()=>{if(!await askConfirm('Удалить @'+user.username+'?','Пользователь потеряет доступ, все его сеансы будут завершены. История действий, ответы и правила сохранятся.'))return;await api('/users/'+user.id,'DELETE');await refreshTeam();setNotice('Пользователь удалён. Доступ закрыт.');})} onToggle={user=>run(async()=>{await api('/users/'+user.id,'PATCH',{enabled:!user.enabled});await refreshTeam();})} onPosition={(user,position)=>run(async()=>{await api('/users/'+user.id,'PATCH',{position});await refreshTeam();})} onReset={async user=>{const value=await askText('Новый временный пароль','',true);if(value&&value.length>=12)run(async()=>{await api('/users/'+user.id+'/password','POST',{password:value});await refreshTeam();setNotice('Временный пароль задан. Пользователю нужно войти и заменить его.');});}}/>}

        {settingsTab==='security'&&currentUser.role==='owner'&&portableSync.last_verified&&<div className="card settings-narrow"><h3>Проверка восстановления копии</h3><p>Последняя зашифрованная копия расшифрована и проверена {new Date(portableSync.last_verified*1000).toLocaleString('ru')}.</p><p className="muted">В копии: {portableSync.last_verified_counts?.reviews||0} отзывов, {portableSync.last_verified_counts?.drafts||0} черновиков. Рабочая база при проверке не менялась.</p></div>}
        {settingsTab==='notifications'&&currentUser.role==='owner'&&<div className="two-columns settings-notification-grid"><SettingsEditor title="Уведомления в Telegram" description="Только критические сбои, требующие внимания. Повторы и негативные отзывы не отправляются. Ключ хранится зашифрованно." resource="/settings/telegram" initial={{enabled:Boolean(telegram.enabled),chat_id:telegram.chat_id||'',bot_token:''}} onSaved={setTelegram}>{(v,change)=><><label className="check"><input type="checkbox" checked={v.enabled} onChange={e=>change({enabled:e.target.checked})}/> Отправлять уведомления владельцу</label><label>Получатель — Chat ID<input value={v.chat_id} onChange={e=>change({chat_id:e.target.value})}/></label><label>Ключ бота<input type="password" value={v.bot_token} onChange={e=>change({bot_token:e.target.value})} placeholder={telegram.configured?'Ключ сохранён; введите новый только для замены':'Ключ от BotFather'}/></label></>}</SettingsEditor><section className="card settings-notification-actions"><div className="settings-card-title"><span className="settings-card-icon"><AppIcon name="Уведомления"/></span><h3>Доставка уведомлений</h3></div><p className="muted">После сохранения можно отправить тестовое сообщение.</p><div className="button-row"><button disabled={!telegram.configured||busy} onClick={()=>void run(async()=>{await api('/settings/telegram/test','POST');setNotice('Тестовое сообщение отправлено.')})}>Проверить доставку</button><button onClick={()=>setPage('Уведомления')}>Открыть журнал уведомлений →</button></div></section></div>}


      </section>}
      </div>
    </main></SectionRefreshProvider>
    {dialog&&<div className="modal-backdrop" role="presentation" onMouseDown={e=>{if(e.target===e.currentTarget)closeDialog(null)}}><form className="modal-card" role="dialog" aria-modal="true" onSubmit={e=>{e.preventDefault();closeDialog(dialog.confirm?'yes':dialog.value)}}><h3>{dialog.title}</h3>{dialog.description&&<p className="muted">{dialog.description}</p>}{!dialog.confirm&&<input autoFocus type={dialog.secret?'password':'text'} minLength={dialog.secret?12:0} value={dialog.value} onChange={e=>setDialog({...dialog,value:e.target.value})}/>}<div className="button-row"><button type="button" onClick={()=>closeDialog(null)}>Отмена</button><button className="primary" disabled={!dialog.confirm&&dialog.secret&&dialog.value.length<12}>{dialog.confirm?'Продолжить':'Сохранить'}</button></div></form></div>}
  </div>;
}

function ProductKnowledgeCard({product,busy,owner,canManage,onDiscuss,onRefresh,onRun}:{product:Row,busy:boolean,owner:boolean,canManage:boolean,onDiscuss:()=>void,onRefresh:()=>Promise<void>,onRun:(fn:()=>Promise<void>)=>Promise<void>}) {
  const [adding,setAdding]=useState(false),[fact,setFact]=useState(''),[source,setSource]=useState('Карточка товара'),[researchMessage,setResearchMessage]=useState(''),[officialDomain,setOfficialDomain]=useState(product.official_domain||'');
  useEffect(()=>setOfficialDomain(product.official_domain||''),[product.official_domain]);
  async function perform(action:()=>Promise<void>){let completed=false;await onRun(async()=>{await action();completed=true});return completed}
  async function saveDomain(){await api('/products/'+product.id+'/official-domain','POST',{domain:officialDomain.trim()});await onRefresh()}
  async function save(){if(!fact.trim()||!source.trim())return;await api('/products/'+product.id+'/facts','POST',{text:fact.trim(),source:source.trim()});setFact('');setAdding(false);await onRefresh()}
  async function remove(index:number){await api('/products/'+product.id+'/facts/'+index,'DELETE');await onRefresh()}
  async function research(){const result=await api('/products/'+product.id+'/research','POST');setResearchMessage([result.verified_instructions?'Проверенная инструкция доступна в разделе «Применение».':'',result.found?'Найдено интернет-источников: '+result.found+'. Они отмечены для проверки. Сверьте товар и официальный адрес.':'Новые интернет-источники не найдены. Сохранённые характеристики и инструкции доступны.',result.message||''].filter(Boolean).join(' '));await onRefresh()}
  async function verify(index:number){await api('/products/'+product.id+'/facts/'+index+'/verify','POST');await onRefresh()}
  function trustedFact(item:Row){return trustedProductFact(product,item)}

  return <article className="card product-knowledge"><div className="card-heading"><span className="pill">{product.brand||'Без бренда'}</span><button className="subtle" onClick={onDiscuss}>Обсудить →</button></div><div className="product-identity"><ProductThumbnail product={product}/><h3>{product.name}</h3></div><p className="muted">{product.marketplace==='ozon'?'Ozon':product.marketplace==='yandex'?'Яндекс Маркет':'Wildberries'} {product.id} · {product.category||'Категория не указана'}</p><small>Артикул производителя: {productArticle(product)||'Не подтверждён'}</small>{owner&&<details className="product-source-settings"><summary>Настройки официального источника</summary><div className="fact-editor"><label>Официальный домен производителя<input value={officialDomain} onChange={e=>setOfficialDomain(e.target.value)} placeholder="manufacturer.ru"/></label><ActionButton label="Сохранить домен" pendingLabel="Сохраняем…" disabled={busy||!officialDomain.trim()||officialDomain.trim()===product.official_domain} onAction={()=>perform(saveDomain)}/><small>Проверьте адрес производителя самостоятельно. Только страницы этого домена можно подтвердить для ответов.</small></div></details>}<ProductFacts product={product} trusted={trustedFact} owner={owner} canManage={canManage} busy={busy} onVerify={index=>onRun(()=>verify(index))} onRemove={index=>onRun(()=>remove(index))}/>{researchMessage&&<p className="muted">{researchMessage}</p>}<div className="button-row"><ActionButton label="Найти сведения в интернете" pendingLabel="Ищем источники…" disabled={busy||!canManage} onAction={()=>perform(research)}/>{owner&&!adding&&<button onClick={()=>setAdding(true)}>＋ Добавить проверенный факт</button>}</div>{adding&&<div className="fact-editor"><label>Факт<textarea value={fact} onChange={e=>setFact(e.target.value)} placeholder="Например: наносить на сухую поверхность на 30–60 секунд"/></label><label>Источник<input value={source} onChange={e=>setSource(e.target.value)} placeholder="Карточка товара или ссылка на официальный сайт"/></label><div className="button-row"><ActionButton className="primary" label="Сохранить факт" pendingLabel="Сохраняем…" disabled={busy||fact.trim().length<3||source.trim().length<2} onAction={()=>perform(save)}/><button disabled={busy} onClick={()=>setAdding(false)}>Отмена</button></div></div>}</article>
}

function reviewIntent(review:Row) {
  const value = `${review.draft?.quality?.intent_label || ''} ${review.text || ''}`.toLowerCase();
  if (/(не тот|другой товар|перепутал|wrong)/.test(value)) return 'wrong_item';
  if (/(нет результата|не помог|не работает|не отмыл|эффект)/.test(value)) return 'no_effect';
  if (/(запах|воняет|аромат|пахнет)/.test(value)) return 'odor';
  return 'other';
}
function describeActivity(path:string) {
  if(activityLabel[path]) return activityLabel[path];
  if(path.startsWith('/jobs/sync/')) return 'запустил синхронизацию '+(path.endsWith('reviews')?'отзывов':path.endsWith('questions')?'вопросов':'товаров');
  if(path.startsWith('/reviews/')&&path.endsWith('/draft')) return 'подготовил ответ на отзыв';
  if(path.startsWith('/questions/')&&path.endsWith('/draft')) return 'подготовил ответ на вопрос';
  if(path.startsWith('/drafts/')) return 'изменил или оценил черновик';
  if(path.startsWith('/users/')) return 'изменил учётную запись сотрудника';
  if(path==='/users') return 'добавил сотрудника';
  if(path.startsWith('/actions/')) return 'обработал действие';
  return 'выполнил изменение';
}
function Empty({text,title='Пока здесь пусто',action,label}:{text:string;title?:string;action?:()=>void;label?:string}) {return <div className="empty"><span>◇</span><h3>{title}</h3><p>{text}</p>{action&&label&&<button onClick={action}>{label}</button>}</div>}
function SyncStatus({summary,onRefresh}:{summary:Row;onRefresh:()=>void}) {
  const labels:Row={products:'Товары',reviews:'Отзывы',questions:'Вопросы'};
  const states:Row={never:'Ещё не синхронизировались',queued:'В очереди',running:'Синхронизация',completed:'Завершено',failed:'Ошибка',interrupted:'Прервано'};
  return <div className="card"><div className="card-heading"><div><h3>Синхронизация магазинов</h3><p className="muted">Состояние сохраняется после перезапуска сервера.</p></div><button onClick={onRefresh}>Обновить</button></div>{summary.stores?.map((store:Row)=><div key={store.store_id} className="sync-store"><b>{store.store_name}</b><div className="sync-kinds">{Object.entries(store.kinds||{}).map(([kind,raw])=>{const item=raw as Row;return <div key={kind} className="sync-kind"><small>{labels[kind]}</small><strong className={item.state==='failed'?'orange':''}>{states[item.state]||item.state}{item.state==='running'?(kind==='products'?' · обработано '+Number(item.processed||0).toLocaleString('ru-RU'):' '+item.progress+'%'):''}</strong><span>{item.last_success_at?'Последняя успешная: '+new Date(item.last_success_at).toLocaleString('ru-RU')+' · '+item.last_success_count:'Успешных загрузок ещё нет'}</span>{item.state==='failed'&&item.message&&<span className="orange">{item.message}</span>}</div>})}</div></div>)}{!summary.stores?.length&&<p className="muted">Магазины ещё не добавлены.</p>}</div>;
}
function ActionCard({action:a,busy,confirm,cancel,remove,scope}:{action:Row;busy:boolean;confirm:(manual:boolean)=>void;cancel:()=>void;remove:()=>void;scope:(value:string)=>void}) {
  const [ack,setAck]=useState(false);
  const [customScope,setCustomScope]=useState('');
  const hasQuestions=a.kind==='publish'&&a.payload.items?.some((i:Row)=>i.kind==='question');
  return <article className="card"><div className="section-title"><h3>{a.kind==='publish'?(hasQuestions?'Публикация ответа на вопрос':'Публикация ответов'):'Сохранение правила'}</h3><span className="pill">{statusLabel[a.status] || a.status}</span></div>{a.kind==='publish'?<><p>{a.payload.test_mode?'TEST MODE: имитация, отправки нет':'Реальная публикация в маркетплейс'}</p>{a.payload.items.map((i:Row) => <div className="action-preview" key={i.review_id}><small>{i.kind==='question'?'Вопрос':'Отзыв'} {i.review_id}{i.kind==='question'?'':' · '+i.rating+'★'} · версия {i.revision}</small><p>{i.text}</p></div>)}{a.payload.excluded.length>0 && <p>Исключено из массовой операции: {a.payload.excluded.length} отзывов.</p>}{a.payload.items.some((i:Row)=>i.manual) && <label className="check"><input type="checkbox" checked={ack} onChange={e=>setAck(e.target.checked)}/> Я лично проверил опасный отзыв и текст ответа</label>}</>:<><p className="pill">{a.payload.kind==='QUESTION_RULE'?'Для вопросов':a.payload.kind==='REVIEW_RULE'?'Для отзывов':'Для отзывов и вопросов (старое правило)'}</p><p>{a.payload.text}</p><label>Область правила<select value={customScope?'custom':a.payload.scope} disabled={a.status!=='pending'||busy} onChange={e=>{if(e.target.value==='custom')setCustomScope('brand:');else{setCustomScope('');scope(e.target.value)}}}><option value="global">Глобально</option>{a.payload.scope!=='global'&&<option value={a.payload.scope}>{scopeLabel(a.payload.scope)}</option>}<option value="custom">Для категории, бренда или товара…</option></select></label>{customScope&&<div className="inline-editor"><ScopeField value={customScope} onChange={setCustomScope} disabled={busy}/><button disabled={!/^(product|brand|category):.+/.test(customScope)} onClick={()=>scope(customScope)}>Применить область</button></div>}<small>Чтобы правило действовало только сейчас, отмените его сохранение.</small></>}{a.status==='pending'?<div className="action-buttons"><button className="primary" disabled={busy} onClick={()=>confirm(ack)}>Подтвердить {a.kind==='publish'?'публикацию':'сохранение'}</button><button disabled={busy} onClick={cancel}>Отмена</button></div>:<div>{a.result.items?.map((item:Row)=><p key={item.review_id}>{item.review_id}: {item.status === 'SIMULATED' ? 'Проверка завершена. Ответ в маркетплейс не отправлен.' : item.status === 'published' ? 'Ответ опубликован.' : 'Нужна ручная сверка с маркетплейсом.'}</p>)}{a.result.saved && <p>Правило сохранено.</p>}{a.result.message && <p>{a.result.message}</p>}{a.kind==='memory'&&<button disabled={busy} onClick={remove}>Удалить из истории</button>}</div>}</article>;
}
