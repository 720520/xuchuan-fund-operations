import { ArchiveExtractionPanel } from "./components/archive-extraction-panel";
import { ProcessingProgress } from "./components/processing-progress";
import { ProcessingReviews, type ProcessingReviewSelection } from "./components/processing-reviews";
import { PositionImportPanel } from "./components/position-import-panel";
import { BusinessInvestors } from "./components/business-investors";
import { EvidencePreview } from "./components/evidence-preview";
import { NavCandidateCard } from "./components/nav-candidate-card";
import { candidateDocument } from "./nav-evidence";
import { DocumentPreview } from "./components/document-preview";
import { type ReceiptPolicy } from "./receipt-settings";
import { availableSections, sectionForView } from "./navigation";
import { OperationCalendar } from "./operation-calendar";
import { PositionChangePanel } from "./components/position-change-panel";
import { OverviewPage } from "./pages/OverviewPage";
import { ProductsPage } from "./pages/ProductsPage";
import { ExceptionsPage } from "./pages/ExceptionsPage";
import { AuditPage } from "./pages/AuditPage";
import { SettingsPage } from "./pages/SettingsPage";
import { SystemUpdatePage } from "./pages/SystemUpdatePage";
import { MailDetailView } from "./components/mail-detail-view";
import { MailFollowup } from "./components/mail-followup";
import { MaterialReview } from "./components/material-review";
import { lazy, Suspense, useEffect, useState } from "react";
import { HoldingsOverviewPanel } from "./components/holdings-overview";
import { RemoteRecordPicker } from "./components/remote-record-picker";
import {
  Activity,
  ArrowRight,
  Building2,
  BriefcaseBusiness,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  Download,
  FileText,
  FolderOpen,
  Layers3,
  LayoutDashboard,
  LockKeyhole,
  LogOut,
  Mail,
  Menu,
  Plus,
  RefreshCw,
  Search,
  Settings2,
  ShieldCheck,
  Upload,
  X,
} from "lucide-react";
import { Button } from "./components/ui/button";
import { Empty, ErrorNote, PageTitle, Status } from "./components/workspace-primitives";
import {
  InvestorShareWorkspace,
  shareEventLabels,
} from "./components/investor-share-workspace";
import { Input } from "./components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "./components/ui/dialog";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "./components/ui/table";
import {
  api,
  downloadFile,
  lifecycleLabel,
  post,
  put,
  useResource,
  number,
  stageLabel,
  taskLabel,
  timestamp,
  type Audit,
  type BusinessMatter,
  type Candidate,
  type ProductCandidateGroup,
  type Doc,
  type DocPage,
  type History,
  type Investor,
  type InvestorBankAccount,
  type InvestorShareEvent,
  type MailItem,
  type Mailbox,
  type MaterialBasket,
  type MaterialExportResult,
  type MaterialExportSummary,
  type MaterialWorkspaceSummary,
  type Manager,
  type Me,
  type Member,
  type OperationsWorkbench,
  type Product,
  type ProductFiling,
  type Task,
} from "./api";
import {
  ActionForm,
  BusinessMatterForm,
  Field,
  InvestorForm,
  InvestorBankAccountForm,
  InvestorPositionSnapshotForm,
  InvestorShareEventForm,
  LifecycleForm,
  MemberForm,
  NavExportForm,
  NavForm,
  ProductForm,
  ScheduleForm,
  UploadForm,
  val,
} from "./forms";

const sectionIcons = {
  work: LayoutDashboard, products: Layers3, mail: Mail,
  business: BriefcaseBusiness, archive: FolderOpen, settings: Settings2,
};

const ReportCenter = lazy(() => import("./features/weekly-reports/ReportCenter").then(module => ({ default: module.ReportCenter })));
const NavPage = lazy(() => import("./pages/NavPage").then(module => ({ default: module.NavPage })));
const ProductDetailPage = lazy(() => import("./pages/ProductDetailPage").then(module => ({ default: module.ProductDetailPage })));
const ValuationPanel = lazy(() => import("./components/valuation-panel").then(module => ({ default: module.ValuationPanel })));
const AccountOpeningWorkspace = lazy(() => import("./account-opening").then(module => ({ default: module.AccountOpeningWorkspace })));
const MailPage = lazy(() => import("./pages/MailPage").then(module => ({ default: module.MailPage })));
const BusinessMatterWorkspace = lazy(() => import("./business-matters").then(module => ({ default: module.BusinessMatterWorkspace })));
const FileLibrary = lazy(() => import("./features/file-library/FileLibrary"));
const ArchivePage = lazy(() => import("./pages/ArchivePage").then(module => ({ default: module.ArchivePage })));

type Modal =
  | { kind: "processing-review"; selection: ProcessingReviewSelection }
  | { kind: "product"; candidate?: Candidate; documentId?: string }
  | { kind: "filing" }
  | { kind: "nav"; task?: Task }
  | { kind: "nav-export"; productId?: string }
  | { kind: "upload"; productId?: string; investorId?: string }
  | { kind: "business-matter"; matter?: BusinessMatter; businessType?: BusinessMatter["business_type"]; productId?: string; investorId?: string; documentId?: string }
  | { kind: "document-preview"; document: Doc }
  | { kind: "material-review"; document: Doc }
  | { kind: "mail-followup"; mailItemId: string }
  | { kind: "investor"; investor?: Investor }
  | { kind: "bank-account"; investor: Investor; account?: InvestorBankAccount }
  | { kind: "share-event"; investor?: Investor; sourceMail?: MailItem }
  | { kind: "position-snapshot"; investor?: Investor; sourceMail?: MailItem }
  | { kind: "share-event-status"; event: InvestorShareEvent; status: "confirmed" | "archived" | "void" }
  | { kind: "schedule"; product: Product }
  | { kind: "lifecycle"; product: Product }
  | { kind: "member"; member?: Member }
  | { kind: "task"; task: Task }
  | { kind: "task-mail-disposition"; task: Task; disposition: "notification" | "duplicate" | "void" }
  | { kind: "mailbox"; mailbox?: Mailbox }
  | { kind: "mail-action"; item: MailItem }
  | { kind: "mail-classify"; item: MailItem }
  | { kind: "mail-detail"; item: MailItem }
  | { kind: "check" }
  | { kind: "share"; product: Product }
  | { kind: "password" }
  | { kind: "rules" };

export default function App() {
  const [me, setMe] = useState<Me | null>(null),
    [loading, setLoading] = useState(true),
    [error, setError] = useState("");
  async function load() {
    setLoading(true);
    try {
      setMe(await api<Me>("/auth/me"));
      setError("");
    } catch (e) {
      if ((e as { status?: number }).status !== 401) setError((e as Error).message);
      setMe(null);
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => {
    void load();
    const expired = () => setMe(null);
    window.addEventListener("session-expired", expired);
    return () => window.removeEventListener("session-expired", expired);
  }, []);
  if (loading)
    return (
      <div className="login-shell">
        <div className="brand">
          <Layers3 />
          序川
        </div>
        <p className="loading-copy">正在连接工作台…</p>
      </div>
    );
  if (!me)
    return (
      <div className="login-shell">
        <section className="login-card">
          <div className="brand">
            <span className="brand-icon">
              <Layers3 size={22} />
            </span>
            <span>
              序川<small className="brand-sub">FUND OPERATIONS</small>
            </span>
          </div>
          <div className="eyebrow">YOUR WORK, IN ORDER</div>
          <h1>让每日运营，井然有序。</h1>
          <p>登录你的机构工作台，继续今天的工作。</p>
          <ErrorNote error={error} />
          <ActionForm
            label="登录工作台"
            done={() => void load()}
            submit={(f) =>
              post("/auth/login", { email: val(f, "email"), password: String(f.get("password")) })
            }
          >
            <Field label="登录邮箱">
              <Input name="email" type="email" required autoComplete="username" />
            </Field>
            <Field label="密码">
              <Input name="password" type="password" required autoComplete="current-password" />
            </Field>
          </ActionForm>
          <div className="login-note">
            <LockKeyhole size={14} />
            <span>内部业务系统，无预设账号。首次使用请由部署管理员初始化。</span>
          </div>
        </section>
        <small className="login-foot">序川 · 基金运营工作台 / 0.1</small>
      </div>
    );
  return (
    <Workspace
      me={me}
      refreshMe={load}
      logout={async () => {
        await post("/auth/logout");
        setMe(null);
      }}
    />
  );
}

function Workspace({
  me,
  refreshMe,
  logout,
}: {
  me: Me;
  refreshMe: () => Promise<void>;
  logout: () => Promise<void>;
}) {
  const [managerId, setManagerId] = useState(me.managers[0]?.id || ""),
    [view, setView] = useState(availableSections(me.managers[0]?.permissions)[0]?.views[0]?.id || "overview"),
    [revision, setRevision] = useState(0),
    [mobile, setMobile] = useState(false),
    [sidebarCollapsed, setSidebarCollapsed] = useState(() => {
      try {
        return window.localStorage.getItem("xuchuan.sidebar.collapsed") === "true";
      } catch {
        return false;
      }
    }),
    [modal, setModal] = useState<Modal | null>(null),
    [mailTarget, setMailTarget] = useState<{ itemId: string; request: number } | null>(null),
    [feedback, setFeedback] = useState(""),
    [search, setSearch] = useState(""),
    [materialProduct, setMaterialProduct] = useState(""),
    [materialInvestor, setMaterialInvestor] = useState(""),
    [showHiddenProducts, setShowHiddenProducts] = useState(false),
    [selectedProduct, setSelectedProduct] = useState(""),
    [selectedShare, setSelectedShare] = useState(""),
    [detailProductId, setDetailProductId] = useState(""),
    [detailReturnView, setDetailReturnView] = useState("overview"),
    [period, setPeriod] = useState("all");
  const [uploadBusy, setUploadBusy] = useState(false);
  const [checkDate, setCheckDate] = useState("");
  const [selectedMatterId, setSelectedMatterId] = useState("");
  const [openingBatchId, setOpeningBatchId] = useState("");

  const manager = me.managers.find((m) => m.id === managerId),
    perm = manager?.permissions;
  const base = manager ? `/managers/${manager.id}` : null;

  useEffect(() => {
    try {
      window.localStorage.setItem("xuchuan.sidebar.collapsed", String(sidebarCollapsed));
    } catch {
      // The layout still works when browser storage is unavailable.
    }
  }, [sidebarCollapsed]);

  // Only load data used by the visible view or an open dialog. The manager
  // overview has its own permission-scoped snapshot and needs no ledger lists.
  const dialog = modal?.kind || "";
  const needsProducts = ["products", "product-detail", "nav", "business", "opening", "library", "upload", "weekly-reports", "settings"].includes(view)
    || ["task", "mail-followup", "material-review", "share-event", "position-snapshot"].includes(dialog);
  const needsInvestors = ["business", "upload"].includes(view)
    || ["business-matter", "mail-followup", "material-review", "share-event", "position-snapshot"].includes(dialog);
  const withHistory = view === "library" || (showHiddenProducts && ["products", "product-detail", "nav"].includes(view));
  const productsState = useResource<Product[]>(
    base && needsProducts && (perm?.read || perm?.admin)
      ? base + (perm?.read ? (withHistory ? "/products?include_hidden=true" : "/products") : "/product-settings")
      : null, revision,
  );
  const filingsState = useResource<ProductFiling[]>(
    base && view === "products" && perm?.member ? base + "/product-filings" : null, revision,
  );
  const sourceInvestor = modal?.kind === "investor" || modal?.kind === "bank-account" ? modal.investor : undefined;
  const docsState = useResource<{ items: Doc[] }>(
    base && perm?.archive && sourceInvestor
      ? base + "/documents?paginated=true&sensitivity=investor_sensitive&limit=50&investor_id=" + encodeURIComponent(sourceInvestor.id)
      : null, revision,
  );
  const productCandidatesState = useResource<{ items: ProductCandidateGroup[] }>(
    base && view === "products" && perm?.archive ? base + "/product-candidates" : null, revision,
  );
  const tasksState = useResource<Task[]>(
    base && perm?.member && ["workbench", "exceptions"].includes(view)
      ? base + (view === "workbench" ? "/tasks?active_only=true" : "/tasks") : null, revision,
  );
  const workbenchState = useResource<OperationsWorkbench>(
    base && view === "workbench" && perm?.read ? base + "/operations-workbench" : null, revision,
  );
  const auditState = useResource<Audit[]>(
    base && (perm?.archive || perm?.admin) && ["audit", "product-detail"].includes(view)
      ? base + (view === "audit" ? "/audit" : "/audit?object_id=" + encodeURIComponent(detailProductId)) : null, revision,
  );
  const membersState = useResource<Member[]>(
    base && view === "settings" && perm?.admin ? base + "/members" : null, revision,
  );
  const boxesState = useResource<Mailbox[]>(
    base && ["mail", "settings"].includes(view) && (perm?.archive || perm?.admin) ? base + "/mailboxes" : null, revision,
  );
  const investorsState = useResource<Investor[]>(
    base && needsInvestors && perm?.investor_read ? base + "/investors" : null, revision,
  );
  const receiptState = useResource<ReceiptPolicy>(
    base && perm?.read && (["workbench", "exceptions", "nav", "settings"].includes(view) || dialog === "task")
      ? base + "/receipt-policy" : null, revision,
  );
  const suggestedDate = receiptState.data?.suggested_valuation_date || "";
  const effectiveCheckDate = checkDate || suggestedDate;
  const summaryState = useResource<{
    expected: number;
    received: number;
    confirmed: number;
    processed_today: number | null;
    archived: number | null;
  }>(base && view === "workbench" && perm?.read && effectiveCheckDate ? base + `/summary?valuation_date=${effectiveCheckDate}` : null, revision);
  const rulesState = useResource<{ max_nav_change: string | null }>(
    base && view === "settings" && perm?.admin ? base + "/rules" : null,
    revision,
  );
  const products = productsState.data || [],
    filings = filingsState.data || [],
    docs = docsState.data?.items || [],
    tasks = tasksState.data || [],
    members = membersState.data || [],
    boxes = boxesState.data || [];
  const investors = investorsState.data || [];
  const p = products.find((p) => p.id === selectedProduct) || products[0],
    share = p?.shares.find((s) => s.id === selectedShare) || p?.shares[0];
  const historyState = useResource<History>(
    view === "nav" && perm?.read && p && share
      ? `/products/${p.id}/nav?share_id=${encodeURIComponent(share.id)}`
      : null,
    revision,
  );
  const history = historyState.data;
  const refresh = () => setRevision((v) => v + 1);
  const done = () => {
    setModal(null);
    setMailTarget(null);
    setFeedback("已保存，业务数据已更新。");
    refresh();
  };
  function switchManager(id: string) {
    const next = me.managers.find(m => m.id === id);
    setManagerId(id);
    setCheckDate("");
    setSelectedMatterId("");
    setOpeningBatchId("");
    setMailTarget(null);
    setSelectedProduct("");
    setSelectedShare("");
    setModal(null);
    setSearch("");
    setMaterialProduct("");
    setMaterialInvestor("");
    setDetailProductId("");
    setShowHiddenProducts(false);
    setFeedback("");
    setView(availableSections(next?.permissions)[0]?.views[0]?.id || "overview");
  }
  useEffect(() => {
    if (!feedback) return;
    const id = setTimeout(() => setFeedback(""), 6000);
    return () => clearTimeout(id);
  }, [feedback]);
  async function action(fn: () => Promise<unknown>) {
    try {
      await fn();
      refresh();
    } catch (e) {
      setFeedback((e as Error).message);
    }
  }
  function go(v: string) {
    if (v !== view && !window.dispatchEvent(new Event("weekly-report-before-leave", { cancelable: true }))) return;
    setView(v);
    if (v !== "mail") setMailTarget(null);
    if (v !== "business") setSelectedMatterId("");
    if (v !== "opening") setOpeningBatchId("");
    setMobile(false);
    setSearch("");
  }
  function openOriginalMail(itemId: string) {
    setModal(null);
    setMailTarget((current) => ({
      itemId,
      request: (current?.request || 0) + 1,
    }));
    go("mail");
  }
  const visibleNav = availableSections(perm);
  const activeSection = sectionForView(view);
  const sectionViews = visibleNav.find(section => section.id === activeSection?.id)?.views || [];
  const pendingProducts = (productCandidatesState.data?.items || []).map(group => ({
    document: group.document, candidate: group.candidate,
    sourceCount: group.source_count, nameVariants: group.name_variants,
  }));
  function openProductId(id: string) {
    setDetailProductId(id);
    setDetailReturnView(view);
    go("product-detail");
  }
  function openProductNav(product: Product, shareId?: string) {
    setSelectedProduct(product.id);
    setSelectedShare(shareId || "");
    go("nav");
  }
  const detailProduct = products.find(product => product.id === detailProductId);
  const allSeries = history?.series || [];
  const cutoff =
    period === "all"
      ? ""
      : new Date(Date.now() - Number(period) * 86400000).toISOString().slice(0, 10);
  const series = allSeries
    .filter((s) => !cutoff || s.date >= cutoff)
    .map((s) => ({
      ...s,
      nav: Number(s.nav),
      nav_change: Number(s.nav_change) * 100,
      nav_drawdown: Number(s.nav_drawdown) * 100,
    }));

  return (
    <div
      className={
        "app-shell " +
        (mobile ? "menu-open " : "") +
        (sidebarCollapsed ? "sidebar-collapsed" : "")
      }
    >
      {mobile && (
        <button
          className="mobile-backdrop"
          aria-label="关闭导航"
          onClick={() => setMobile(false)}
        />
      )}
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-icon">
            <Layers3 size={23} />
          </span>
          <span>
            序川<small className="brand-sub">FUND OPERATIONS</small>
          </span>
        </div>
        <div className="workspace" title={manager?.name || "当前管理人"}>
          <span className="workspace-icon">
            <Building2 size={16} />
          </span>
          <label className="manager-select">
            <small>当前管理人</small>
            <select
              aria-label="切换管理人"
              value={managerId}
              onChange={(e) => { if (window.dispatchEvent(new Event("weekly-report-before-leave", { cancelable: true }))) switchManager(e.target.value); }}
            >
              {me.managers.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="nav-label">工作空间</div>
        <nav aria-label="主导航">
          {visibleNav.map((n) => (
            <button
              key={n.id}
              className={"nav-link " + (activeSection?.id === n.id ? "active" : "")}
              aria-label={n.label}
              title={sidebarCollapsed ? n.label : undefined}
              onClick={() => {
                if (n.id === "archive") {
                  setMaterialProduct("");
                }
                go(n.views[0].id);
              }}
              aria-current={activeSection?.id === n.id ? "page" : undefined}
            >
              {(() => { const Icon = sectionIcons[n.id as keyof typeof sectionIcons]; return <Icon size={17} />; })()}
              <span className="nav-link-label">{n.label}</span>
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="sync-note" title="保存后更新；后台新数据请点击右上角刷新">
            <i />
            <span className="sync-note-label">保存后更新 · 按需刷新</span>
          </div>
          <div className="user">
            <span className="avatar">{me.name.slice(0, 1)}</span>
            <div>
              <strong>{me.name}</strong>
              <small>
                {perm?.write ? "运营工作空间" : perm?.admin ? "系统管理" : "只读工作空间"}
              </small>
            </div>
            <Button
              variant="ghost"
              size="icon"
              title="修改密码"
              aria-label="修改密码"
              onClick={() => setModal({ kind: "password" })}
            >
              <LockKeyhole size={14} />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              title="退出登录"
              aria-label="退出登录"
              onClick={() => void action(logout)}
            >
              <LogOut size={14} />
            </Button>
          </div>
        </div>
      </aside>
      <button
        type="button"
        className="sidebar-toggle"
        aria-label={sidebarCollapsed ? "展开侧边栏" : "收起侧边栏"}
        aria-expanded={!sidebarCollapsed}
        title={sidebarCollapsed ? "展开侧边栏" : "收起侧边栏"}
        onClick={() => setSidebarCollapsed((collapsed) => !collapsed)}
      >
        {sidebarCollapsed ? <ChevronRight size={16} /> : <ChevronLeft size={16} />}
      </button>
      <div className="main-shell">
        <header className="topbar">
          <div className="breadcrumb">
            <button className="mobile-menu" aria-label="打开导航" onClick={() => setMobile(true)}>
              <Menu size={18} />
            </button>
            <span>工作空间</span>
            <ChevronRight size={13} />
            <strong>{view === "product-detail" ? "产品详情" : activeSection?.label}</strong>
          </div>
          <div className="top-actions">
            {!perm?.write && (
              <span className="preview-tag">
                <LockKeyhole size={11} />
                只读业务权限
              </span>
            )}
            <span>
              {new Intl.DateTimeFormat("zh-CN", {
                timeZone: "Asia/Shanghai",
                month: "long",
                day: "numeric",
                weekday: "long",
              }).format(new Date())}
            </span>
            <Button
              variant="ghost"
              size="icon"
              aria-label="刷新数据"
              title="刷新数据"
              onClick={refresh}
            >
              <RefreshCw size={15} />
            </Button>
          </div>
        </header>
        {manager && perm?.archive && perm?.investor_read && <ProcessingProgress key={managerId} managerId={managerId} onOpenReviews={selection => setModal({ kind: "processing-review", selection })} />}
        <main className={`page-content${view === "overview" ? " holdings-page-content" : ""}`} key={managerId + "-" + view}>
          {!manager ? (
            <Empty title="暂未分配牌照权限" text="请联系管理员为此账号分配管理人及角色。" />
          ) : (
            <>
              {!perm?.write && perm?.read && (
                <div className="readonly-strip">
                  <LockKeyhole size={13} />
                  当前牌照可查看，不可操作。切换到你所属的牌照后可进行运营处理。
                </div>
              )}
              {sectionViews.length > 1 && <nav className="view-tabs workspace-section-tabs" aria-label={`${activeSection?.label}分区`}>
                {sectionViews.map(item => <button key={item.id} className={view === item.id || (view === "product-detail" && item.id === "products") ? "current" : ""} aria-current={view === item.id || (view === "product-detail" && item.id === "products") ? "page" : undefined} onClick={() => go(item.id)}>{item.label}</button>)}
              </nav>}
              <ErrorNote error={[productsState.error, filingsState.error, productCandidatesState.error,
                view === "product-detail" && auditState.error, view !== "business" && investorsState.error,
                membersState.error, rulesState.error].filter(Boolean).join("；")} />
              <Suspense fallback={<p role="status">正在加载页面…</p>}>
              {view === "overview" && perm?.read && <HoldingsOverviewPanel managerId={managerId} revision={revision} />}
              {view === "workbench" && (
                <OverviewPage
                  key={managerId} managerId={managerId} revision={revision}
                  canWrite={Boolean(perm?.write)}
                  loading={workbenchState.loading || tasksState.loading} tasks={tasks}
                  summary={summaryState.data} effectiveCheckDate={effectiveCheckDate}
                  progressError={summaryState.error || receiptState.error || receiptState.data?.error || receiptState.data?.calendar_error || undefined}
                  calendarWarning={receiptState.data?.calendar_warning}
                  workbench={workbenchState.data} workbenchError={[workbenchState.error, tasksState.error].filter(Boolean).join("；")} onWorkbenchSaved={refresh}
                  onOpenWorkbench={item => {
                    if (item.target_type === "product" && item.target_id) {
                      openProductId(item.target_id);
                    } else if (item.target_type === "mail") { if (item.target_id) setModal({ kind: "mail-followup", mailItemId: item.target_id }); else go("mail"); }
                    else if (item.target_type === "opening_batch") { setOpeningBatchId(item.target_id || ""); go("opening"); }
                    else if (item.target_type === "business") go("business");
                    else go("upload");
                  }}
                  onUpload={() => setModal({ kind: "upload" })}
                  onCheckDate={setCheckDate} onProducts={() => go("products")}
                  onOpenTask={task => setModal({ kind: "task", task })}
                />
              )}
              {view === "calendar" && <>
                <PageTitle title="运营日历" eyebrow="OPERATIONS CALENDAR" text="按月查看运营事项和产品开放安排。" />
                <OperationCalendar managerId={managerId} revision={revision} onProduct={openProductId} />
              </>}
              {view === "product-detail" && (detailProduct ? <ProductDetailPage key={detailProduct.id}
                product={detailProduct} products={products} managerId={manager.id} managerName={manager.name} isAdmin={Boolean(perm?.admin)} canArchive={Boolean(perm?.archive)} canWrite={Boolean(perm?.write)} revision={revision}
                audits={auditState.data || []} onBack={() => go(detailReturnView)} onSaved={refresh}
                canReadInvestors={Boolean(perm?.investor_read)} canDownload={Boolean(perm?.download)} onOpenMail={openOriginalMail}
                canManageBusiness={Boolean(perm?.investor_write)}
                onAddShare={() => setModal({ kind: "share", product: detailProduct })}
                onSchedule={() => setModal({ kind: "schedule", product: detailProduct })}
                onLifecycle={() => setModal({ kind: "lifecycle", product: detailProduct })}
                onUpload={() => setModal({ kind: "upload", productId: detailProduct.id })}
                onBusiness={() => setModal({ kind: "business-matter", productId: detailProduct.id })}
                onNav={openProductNav} onReviewMaterial={document => setModal({ kind: "material-review", document })}
              /> : <Empty title={productsState.loading ? "正在读取产品…" : "产品不在当前可查看范围"} text="请返回产品列表刷新查看。"><Button onClick={() => go("products")}>返回产品列表</Button></Empty>)}
              {view === "products" && (
                <ProductsPage
                  canWrite={Boolean(perm?.write)}
                  canArchive={Boolean(perm?.archive)}
                  canDownload={Boolean(perm?.download)}
                  loading={productsState.loading}
                  pendingProducts={pendingProducts}
                  filings={filings}
                  products={products}
                  search={search}
                  showHidden={showHiddenProducts}
                  onSearch={setSearch}
                  onShowHidden={setShowHiddenProducts}
                  onCreateFiling={() => setModal({ kind: "filing" })}
                  onCreateProduct={() => setModal({ kind: "product" })}
                  onConfirmCandidate={(candidate, documentId) => setModal({ kind: "product", candidate, documentId })}
                  onCompleteFiling={(id) => void action(() => post(`/product-filings/${id}/complete`))}
                  onSelect={product => openProductId(product.id)}
                  onViewMaterials={(product) => {
                    setMaterialProduct(product.id);
                    setMaterialInvestor("");
                    go("upload");
                  }}

                />
              )}
              {view === "business" && (
                <>
                <BusinessMatterWorkspace
                  key={managerId}
                  managerId={managerId}
                  revision={revision}
                  products={products}
                  investors={investors}
                  canWrite={Boolean(perm?.investor_write)}
                  canDownload={Boolean(perm?.download)}
                  selectedId={selectedMatterId} onSelect={setSelectedMatterId}
                  onCreate={(productId, investorId, businessType) => setModal({ kind: "business-matter", productId, investorId, businessType })}
                  onEdit={(matter) => setModal({ kind: "business-matter", matter })}
                  onChanged={refresh}
                />
                <BusinessInvestors managerId={managerId} investors={investors} products={products} revision={revision}
                  error={investorsState.error} canWrite={Boolean(perm?.investor_write)} canDownload={Boolean(perm?.download)}
                  onBusiness={investor => setModal({ kind: "business-matter", investorId: investor.id })}
                  onEdit={investor => setModal({ kind: "investor", investor })}
                  onAccount={(investor, account) => setModal({ kind: "bank-account", investor, account })}
                  onUpload={investor => setModal({ kind: "upload", investorId: investor.id })}
                  onMaterials={investor => { setMaterialInvestor(investor.id); setMaterialProduct(""); go("upload"); }}
                  onOpenMail={openOriginalMail} />
                </>
              )}
              {view === "opening" && (
                <AccountOpeningWorkspace
                  initialBatchId={openingBatchId} revision={revision}
                  key={managerId}
                  managerId={managerId}
                  products={products}
                  investors={investors}
                  canWrite={Boolean(perm?.write)}
                  canDownload={Boolean(perm?.download)}
                  onChanged={refresh}
                />
              )}
              {view === "nav" && (
                <NavPage
                  canDownload={Boolean(perm?.download)}
                  canDownloadAllProducts={Boolean(perm?.download && perm.all_products)}
                  canWrite={Boolean(perm?.write)}
                  products={products}
                  product={p}
                  share={share}
                  history={history}
                  historyLoading={historyState.loading}
                  historyError={historyState.error}
                  series={series}
                  period={period}
                  onPeriod={setPeriod}
                  onSelectProduct={(productId) => {
                    setSelectedProduct(productId);
                    setSelectedShare("");
                  }}
                  onSelectShare={setSelectedShare}
                  onExport={() => setModal({ kind: "nav-export", productId: p?.id })}
                  onManual={() => setModal({ kind: "nav" })}
                />
              )}
              {view === "mail" && base && (
                <MailPage
                  managerId={managerId}
                  base={base}
                  mailboxes={boxes}
                  mailboxesError={boxesState.error}
                  revision={revision}
                  canWrite={Boolean(perm?.write)}
                  canManageShares={Boolean(perm?.investor_write)}
                  canReviewIntake={Boolean(perm?.investor_read)}
                  onOpenProduct={(id) => { setDetailProductId(id); setDetailReturnView("mail"); go("product-detail"); }}
                  onOpenResults={() => go("nav")}
                  onOpenExceptions={() => go("exceptions")}
                  target={mailTarget}
                  renderDetail={(item) => (
                    <MailDetailView
                      key={item.id}
                      item={item}
                      canDownload={Boolean(perm?.download)}
                      canWrite={Boolean(perm?.write)}
                      revision={revision}
                      onChanged={refresh}
                      onOpenProduct={(id) => { setDetailProductId(id); setDetailReturnView("mail"); go("product-detail"); }}
                    />
                  )}
                  onUpload={() => setModal({ kind: "upload" })}
                  onAction={(item) => setModal({ kind: "mail-followup", mailItemId: item.id })}
                  onClassify={(item) => setModal({ kind: "mail-classify", item })}
                  onShareEvent={(item) => setModal({ kind: "share-event", sourceMail: item })}
                  onPositionSnapshot={(item) =>
                    setModal({ kind: "position-snapshot", sourceMail: item })
                  }
                  onChanged={refresh}
                  onOpenMail={openOriginalMail}
                />
              )}
              {view === "library" && perm?.archive && <FileLibrary
                managerId={managerId} products={products} revision={revision}
                canWrite={perm.write} canDownload={perm.download}
              />}
              {view === "upload" && <ArchivePage
                key={managerId} managerId={managerId} revision={revision} products={products} investors={investors}
                productId={materialProduct} onProduct={setMaterialProduct}
                investorId={materialInvestor} onInvestor={setMaterialInvestor}
                canWrite={Boolean(perm?.write)} canManageInvestors={Boolean(perm?.investor_write)} canDownload={Boolean(perm?.download)}
                onUpload={productId => setModal({ kind: "upload", productId })}
                onPreview={document => setModal({ kind: "document-preview", document })}
                onReview={document => setModal({ kind: "material-review", document })}
              />}
              {view === "exceptions" && (
                <ExceptionsPage
                  key={managerId}
                  managerId={managerId}
                  revision={revision}
                  canRetryExtraction={Boolean(perm?.archive && perm?.investor_read && perm?.write && perm?.investor_write)}
                  onUpdated={refresh}
                  canWrite={Boolean(perm?.write)}
                  canArchive={Boolean(perm?.archive)}
                  canReadInvestors={Boolean(perm?.investor_read)}
                  managerName={manager.name}
                  tasks={tasks}
                  tasksError={tasksState.error}
                  receipt={receiptState.data}
                  receiptError={receiptState.error}
                  showResolved={search === "resolved"}
                  onShowResolved={(showResolved) => setSearch(showResolved ? "resolved" : "")}
                  onCheckReceipts={() => setModal({ kind: "check" })}
                  onOpenMail={openOriginalMail}
                  onOpenTask={(task) => setModal({ kind: "task", task })}
                />
              )}
              {view === "audit" && (
                <AuditPage records={auditState.data} error={auditState.error} />
              )}
              {view === "weekly-reports" && perm?.read && <ReportCenter key={managerId} managerId={managerId} products={products} canWrite={!!perm?.write} canDownload={!!perm?.download} />}
              {view === "system-update" && perm?.admin && <SystemUpdatePage key={managerId} managerId={managerId} />}
              {view === "settings" && (
                <SettingsPage
                  isAdmin={Boolean(perm?.admin)}
                  managerId={managerId}
                  managerName={manager.name}
                  members={members}
                  membersError={membersState.error}
                  receipt={receiptState.data}
                  receiptError={receiptState.error}
                  maxNavChange={rulesState.data?.max_nav_change}
                  mailboxes={boxes}
                  onDone={done}
                  onCreateMember={() => setModal({ kind: "member" })}
                  onEditMember={(member) => setModal({ kind: "member", member })}
                  onConfigureRules={() => setModal({ kind: "rules" })}
                  onCreateMailbox={() => setModal({ kind: "mailbox" })}
                  onEditMailbox={(mailbox) => setModal({ kind: "mailbox", mailbox })}
                  onTestMailbox={async (mailbox) => {
                    try {
                      const result = await post<{ folders: string[] }>(
                        `${base}/mailboxes/${mailbox.id}/test`,
                      );
                      setFeedback(`连接成功，可读取 ${result.folders.length} 个文件夹。`);
                    } catch (error) {
                      setFeedback((error as Error).message);
                    }
                  }}
                  onToggleMailbox={async (mailbox) => {
                    try {
                      await put(`${base}/mailboxes/${mailbox.id}`, {
                        label: mailbox.label,
                        host: mailbox.host,
                        port: mailbox.port,
                        tls: mailbox.tls,
                        username: mailbox.username,
                        password: null,
                        since: mailbox.since,
                        all_folders: mailbox.all_folders,
                        send_id: mailbox.send_id,
                        enabled: !mailbox.enabled,
                      });
                      setFeedback(
                        mailbox.enabled ? "邮箱已停用，历史归档仍保留。" : "邮箱已启用。",
                      );
                      refresh();
                    } catch (error) {
                      setFeedback((error as Error).message);
                    }
                  }}
                />
              )}
              </Suspense>
            </>
          )}
          <footer className="live-footer">
            <span>序川 · 基金运营工作台</span>
            <span>可独立部署 / 数据保留在本系统</span>
          </footer>
        </main>
      </div>
      {feedback && (
        <div className="toast" role="status">
          {feedback}
          <button aria-label="关闭提示" onClick={() => setFeedback("")}>
            <X size={14} />
          </button>
        </div>
      )}
      <Dialog
        open={!!modal}
        onOpenChange={(open) => {
          if (!open && !uploadBusy) setModal(null);
        }}
      >
        <DialogContent showCloseButton={!uploadBusy} className={`live-dialog ${modal?.kind === "task" && ["parse", "validation", "conflict"].includes(modal.task.kind) ? "nav-review-dialog" : ""} ${["mail-detail", "mail-followup", "material-review"].includes(modal?.kind || "") ? "mail-detail-dialog" : ""} ${modal?.kind === "document-preview" ? "document-preview-dialog" : ""}`}>
          <DialogHeader>
            <DialogTitle>
              {
                {
                  product: "产品建档",
                  filing: "新建产品备案",
                  nav: modal?.kind === "nav" && modal.task ? "人工补齐材料" : "人工补录净值",
                  "nav-export": "导出产品净值",
                  upload: modal?.kind === "upload" && modal.productId
                    ? "上传到产品"
                    : modal?.kind === "upload" && modal.investorId
                      ? "上传到投资者"
                      : "上传资料",
                  "business-matter": modal?.kind === "business-matter" && modal.matter ? "编辑业务事项" : "新建业务事项",
                  "document-preview": "查看归档原件",
                  "material-review": "资料归属与核验",
                  "mail-followup": "处理跟进事项",
                  investor: modal?.kind === "investor" && modal.investor ? "整理投资者" : "建立投资者",
                  "bank-account": modal?.kind === "bank-account" && modal.account ? "编辑银行账户" : "新增银行账户",
                  "share-event": "整理份额信息",
                  "position-snapshot": "登记持仓快照",
                  "share-event-status": modal?.kind === "share-event-status"
                    ? { confirmed: "确认份额入账", archived: "仅归档份额信息", void: "作废份额信息" }[modal.status]
                    : "处理份额信息",
                  schedule: "应收配置",
                  lifecycle: "产品生命周期",
                  member: "成员授权",
                  task: "异常详情",
                  "processing-review": "后台处理 · 核对清单",
                  "task-mail-disposition": modal?.kind === "task-mail-disposition"
                    ? { notification: "设为仅作通知", duplicate: "标记重复邮件", void: "标记误发或作废" }[modal.disposition]
                    : "处理邮件异常",
                  mailbox: modal?.kind === "mailbox" && modal.mailbox ? "编辑邮箱" : "登记邮箱",
                  "mail-action": "处理邮件待办",
                  "mail-classify": "确认邮件分类",
                  "mail-detail": "邮件详情",
                  check: "检查应收材料",
                  share: "新增份额类别",
                  password: "修改登录密码",
                  rules: "净值校验阈值",
                }[modal?.kind || "product"]
              }
            </DialogTitle>
            <DialogDescription>
              {modal?.kind === "mail-detail"
                ? "完整正文与附件 · HTML 隔离展示并提供纯文本备用"
                : modal?.kind === "document-preview"
                  ? "只读预览 · 查看行为留痕"
                : `${manager?.name || "账号设置"} · 所有操作均会留痕`}
            </DialogDescription>
          </DialogHeader>
          {modal?.kind === "processing-review" && <ProcessingReviews key={`${managerId}:${modal.selection.day}:${modal.selection.stage}`} managerId={managerId} selection={modal.selection} revision={revision} canDownload={Boolean(perm?.download)} canWrite={Boolean(perm?.write && perm?.investor_write)} onOpenTask={task => setModal({ kind: "task", task })} onOpenExceptions={() => { setModal(null); go("exceptions"); }} />}
          {modal?.kind === "mail-detail" && (
            <MailDetailView key={modal.item.id} item={modal.item} canDownload={Boolean(perm?.download)} canWrite={Boolean(perm?.write)} revision={revision} onChanged={refresh} />
          )}
          {modal?.kind === "material-review" && <MaterialReview document={modal.document} products={products} investors={investors} canDownload={Boolean(perm?.download)} done={done} />}
          {modal?.kind === "mail-followup" && <MailFollowup key={`${managerId}:${modal.mailItemId}`} managerId={managerId} mailItemId={modal.mailItemId} revision={revision} products={products} investors={investors} canWrite={Boolean(perm?.write)} canManageInvestors={Boolean(perm?.investor_write)} canDownload={Boolean(perm?.download)} onSaved={refresh} onOpenMail={() => openOriginalMail(modal.mailItemId)} />}
          {modal?.kind === "document-preview" && (
            <div className="document-preview">
              <div className="document-preview-head">
                <div>
                  <strong>{modal.document.canonical_name || modal.document.title || modal.document.metadata_json.subject || modal.document.filename}</strong>
                  <span>{modal.document.filename} · {(modal.document.size / 1024).toFixed(1)} KB</span>
                </div>
                {perm?.download && (
                  <a className="icon-link" aria-label={`下载 ${modal.document.filename}`} href={`/api/documents/${modal.document.id}/download`}>
                    <Download size={15} />
                  </a>
                )}
              </div>
              <DocumentPreview document={modal.document} title={`预览 ${modal.document.filename}`} />
            </div>
          )}
          {modal?.kind === "product" && (
            <ProductForm
              managerId={managerId}
              candidate={modal.candidate}
              documentId={modal.documentId}
              done={done}
            />
          )}
          {modal?.kind === "filing" && (
            <ProductForm managerId={managerId} filing done={done} />
          )}
          {modal?.kind === "nav" && (
            <NavForm initialProductId={p?.id} initialShareId={share?.id} managerId={managerId} products={products} task={modal.task} suggestedDate={suggestedDate} done={done} />
          )}
          {modal?.kind === "nav-export" && (
            <NavExportForm
              managerId={managerId}
              products={products}
              initialProductId={modal.productId}
              suggestedDate={share?.latest?.valuation_date || suggestedDate}
              done={() => {
                setModal(null);
                setFeedback("Excel 已生成并开始下载。");
              }}
            />
          )}
          {modal?.kind === "upload" && (
            <UploadForm
              managerId={managerId}
              products={products}
              investors={investors}
              initialProductId={modal.productId}
              initialInvestorId={modal.investorId}
              onSaved={refresh}
              onBusyChange={setUploadBusy}
              done={() => setModal(null)}
            />
          )}
          {modal?.kind === "business-matter" && (
            <BusinessMatterForm
              managerId={managerId}
              products={products}
              investors={investors}
              matter={modal.matter}
              initialProductId={modal.productId}
              initialInvestorId={modal.investorId}
              sourceDocumentId={modal.documentId}
              initialBusinessType={modal.businessType}
              onCreated={id => { setSelectedMatterId(id); go("business"); }}
              done={done}
            />
          )}
          {docsState.error && <ErrorNote error={docsState.error} />}
          {modal?.kind === "investor" && (
            <InvestorForm managerId={managerId} investor={modal.investor} products={products} documents={docs} done={done} />
          )}
          {modal?.kind === "bank-account" && (
            <InvestorBankAccountForm investor={modal.investor} account={modal.account} products={products} documents={docs} done={done} />
          )}
          {modal?.kind === "share-event" && (
            <InvestorShareEventForm investor={modal.investor} investors={investors} products={products} sourceMail={modal.sourceMail} done={done} />
          )}
          {modal?.kind === "position-snapshot" && (
            <InvestorPositionSnapshotForm investor={modal.investor} investors={investors} products={products} sourceMail={modal.sourceMail} done={done} />
          )}
          {modal?.kind === "share-event-status" && (
            <ActionForm
              done={done}
              label={{ confirmed: "确认入账", archived: "仅归档", void: "确认作废" }[modal.status]}
              submit={(form) => put(`/investor-share-events/${modal.event.id}/status`, {
                revision: modal.event.revision,
                status: modal.status,
                reason: val(form, "reason"),
              })}
            >
              <p className="inline-note">
                <strong>{modal.event.product_name} · {modal.event.share_name || "未细分份额"}</strong><br />
                {modal.status === "confirmed"
                  ? "确认后，这条份额变动将计入持仓汇总。"
                  : modal.status === "archived"
                    ? "记录和来源依据会保留，但不会计入持仓。"
                    : "记录会标记作废，原始邮件和附件仍然保留。"}
              </p>
              <Field label="处理依据"><textarea name="reason" required maxLength={2000} rows={4} /></Field>
            </ActionForm>
          )}
          {modal?.kind === "schedule" && <ScheduleForm product={modal.product} done={done} />}
          {modal?.kind === "lifecycle" && <LifecycleForm product={modal.product} done={done} />}
          {modal?.kind === "member" && (
            <MemberForm
              managerId={managerId}
              member={modal.member}
              products={products}
              done={() => {
                done();
                void refreshMe();
              }}
            />
          )}
          {modal?.kind === "share" && (
            <ActionForm
              done={done}
              submit={(f) => post(`/products/${modal.product.id}/shares`, { name: val(f, "name") })}
            >
              <Field label="份额名称" hint="请与托管材料中的名称保持一致">
                <Input name="name" required maxLength={80} />
              </Field>
            </ActionForm>
          )}
          {modal?.kind === "check" && (
            <ActionForm
              done={done}
              label="检查所选估值日"
              submit={(f) => post(`${base}/check-missing?valuation_date=${val(f, "date")}`)}
            >
              <Field label="应收材料对应的估值日">
                <Input name="date" type="date" required defaultValue={suggestedDate} />
              </Field>
              <p className="inline-note">
                按交易日历检查指定估值日，下一交易日为应收日；日频 15:00 截止，当前覆盖 2025–2026 年。历史检查按当前产品配置，请先核对适用范围。
              </p>
            </ActionForm>
          )}
          {modal?.kind === "mailbox" && (
            <ActionForm
              done={done}
              label={modal.mailbox ? "测试并保存" : "测试、保存并启用"}
              submit={(f) => {
                const payload = {
                  label: val(f, "label"),
                  host: val(f, "host"),
                  port: Number(val(f, "port")),
                  tls: val(f, "tls"),
                  username: val(f, "username"),
                  password: String(f.get("password") || "") || null,
                  since: val(f, "since"),
                  all_folders: f.get("all_folders") === "on",
                  send_id: f.get("send_id") === "on",
                  enabled: f.get("enabled") === "on",
                };
                return modal.mailbox
                  ? put(`${base}/mailboxes/${modal.mailbox.id}`, payload)
                  : post(`${base}/mailboxes`, { ...payload, password: String(f.get("password")) });
              }}
            >
              <Field label="邮箱名称">
                <Input name="label" required maxLength={100} defaultValue={modal.mailbox?.label} placeholder="例如：吉余运营邮箱" />
              </Field>
              <div className="field-pair">
                <Field label="IMAP 服务器">
                  <Input name="host" required maxLength={253} defaultValue={modal.mailbox?.host || "imap.163.com"} />
                </Field>
                <Field label="端口">
                  <Input name="port" type="number" required min={1} max={65535} defaultValue={modal.mailbox?.port || 993} />
                </Field>
              </div>
              <Field label="加密方式">
                <select name="tls" defaultValue={modal.mailbox?.tls || "ssl"}>
                  <option value="ssl">SSL/TLS（通常端口 993）</option>
                  <option value="starttls">STARTTLS（通常端口 143）</option>
                </select>
              </Field>
              <Field label="邮箱账号">
                <Input name="username" type="email" required maxLength={254} autoComplete="off" defaultValue={modal.mailbox?.username} />
              </Field>
              <Field
                label={modal.mailbox ? "客户端授权码（留空表示不更换）" : "客户端授权码"}
                hint="不是网页登录密码；保存后不会再显示。"
              >
                <Input name="password" type="password" required={!modal.mailbox} maxLength={512} autoComplete="new-password" />
              </Field>
              <Field label="从哪一天开始同步">
                <Input name="since" type="date" required defaultValue={modal.mailbox?.since || "2000-01-01"} />
              </Field>
              <label className="check-line">
                <input name="all_folders" type="checkbox" defaultChecked={modal.mailbox?.all_folders ?? true} />
                同步全部业务文件夹（自动排除已发送、草稿、垃圾邮件和已删除）
              </label>
              <label className="check-line">
                <input name="send_id" type="checkbox" defaultChecked={modal.mailbox?.send_id ?? modal.mailbox?.host?.endsWith("163.com") ?? true} />
                登录后发送客户端标识（163 邮箱建议开启）
              </label>
              <label className="check-line">
                <input name="enabled" type="checkbox" defaultChecked={modal.mailbox?.enabled ?? true} />
                保存后启用后台只读同步
              </label>
              <p className="inline-note">保存前会测试连接。系统使用只读 IMAP，不设置已读、不移动或删除邮件；不同邮箱独立同步。</p>
            </ActionForm>
          )}
          {modal?.kind === "mail-action" && modal.item.action && (
            <ActionForm
              done={done}
              label="记录处理完成"
              submit={(f) =>
                post(`/mail-actions/${modal.item.action!.id}/complete`, {
                  revision: modal.item.action!.revision,
                  reason: val(f, "reason"),
                })
              }
            >
              <p className="inline-note">
                <strong>{modal.item.action.suggested_action}</strong>
                <br />
                {modal.item.title}
              </p>
              <Field label="备注（选填）" hint="操作人和处理时间会自动记录。">
                <textarea name="reason" maxLength={2000} rows={5} />
              </Field>
              {perm?.download && (
                <a className="text-link" href={`/api/documents/${modal.item.document_id}/download`}>
                  先查看邮件原件
                </a>
              )}
            </ActionForm>
          )}
          {modal?.kind === "mail-classify" && (
            <ActionForm
              done={done}
              label="保存分类"
              submit={(f) =>
                put(`/mail-items/${modal.item.id}/classification`, {
                  revision: modal.item.revision,
                  category: val(f, "category"),
                  handling_mode: val(f, "handling_mode"),
                  suggested_action: val(f, "suggested_action") || null,
                })
              }
            >
              <p className="inline-note">{modal.item.title}</p>
              <Field label="邮件类型">
                <select name="category" defaultValue="other">
                  <option value="nav_valuation">净值 / 估值</option>
                  <option value="futures_settlement">期货结算</option>
                  <option value="virtual_nav">虚拟净值 / 业绩报酬估算</option>
                  <option value="reconciliation_data">对账 / 数据包</option>
                  <option value="risk_monitoring">风险 / 投监</option>
                  <option value="contract_seal">合同 / 用印</option>
                  <option value="investor_redemption">申赎 / 投资者</option>
                  <option value="security">安全提醒</option>
                  <option value="action_required">业务待办</option>
                  <option value="completion_receipt">完成通知</option>
                  <option value="marketing">营销信息</option>
                  <option value="other">其他</option>
                </select>
              </Field>
              <Field label="处理方式">
                <select name="handling_mode" defaultValue="receipt">
                  <option value="receipt">作为接收记录</option>
                  <option value="task">生成业务待办</option>
                  <option value="archive">仅归档</option>
                </select>
              </Field>
              <Field label="待办建议（选择生成待办时填写）">
                <Input name="suggested_action" maxLength={500} placeholder="例如：核对并回复托管通知" />
              </Field>
              <p className="inline-note">选择净值 / 估值后，受支持的附件才会进入净值解析。</p>
            </ActionForm>
          )}
          {modal?.kind === "task-mail-disposition" && (
            <ActionForm
              done={done}
              label="确认处理"
              submit={(form) =>
                post(`/tasks/${modal.task.id}/mail-disposition`, {
                  revision: modal.task.revision,
                  disposition: modal.disposition,
                  reason: val(form, "reason"),
                })
              }
            >
              <p className="inline-note">
                {{
                  notification: "邮件将改为仅归档，停止未完成的解析并关闭关联的解析异常。",
                  duplicate: "本次邮件将标记为重复，停止未完成的解析；已有有效业务数据不会被覆盖。",
                  void: "本次邮件将标记为误发或作废，不再参与后续解析。",
                }[modal.disposition]}
                邮件原件和附件仍会完整保留。
              </p>
              <Field label="处理依据" hint="说明判断依据，处理结论会写入业务留痕。">
                <textarea name="reason" required maxLength={2000} rows={5} />
              </Field>
            </ActionForm>
          )}
          {modal?.kind === "rules" && (
            <ActionForm
              done={done}
              submit={(f) => put(`${base}/rules`, { max_nav_change: val(f, "threshold") || null })}
            >
              <Field label="单位净值变化比率阈值" hint="输入 0.05 表示 5%；留空停用此条异常提醒。">
                <Input
                  name="threshold"
                  inputMode="decimal"
                  defaultValue={rulesState.data?.max_nav_change || ""}
                />
              </Field>
              <p className="inline-note">
                超过阈值会进入异常队列，运营人员填写原因后可接受真实波动。此规则不替代强制完整性校验，不回溯改动已确认历史。
              </p>
            </ActionForm>
          )}
          {modal?.kind === "password" && (
            <ActionForm
              label="修改并重新登录"
              done={() => void refreshMe()}
              submit={(f) =>
                post("/auth/password", {
                  old_password: String(f.get("old_password")),
                  new_password: String(f.get("new_password")),
                })
              }
            >
              <Field label="当前密码">
                <Input
                  name="old_password"
                  type="password"
                  required
                  autoComplete="current-password"
                />
              </Field>
              <Field label="新密码（12–128 位）">
                <Input
                  name="new_password"
                  type="password"
                  required
                  minLength={12}
                  maxLength={128}
                  autoComplete="new-password"
                />
              </Field>
            </ActionForm>
          )}
          {modal?.kind === "task" && manager && (
            <Suspense fallback={<p role="status">正在加载核对材料…</p>}>
            <TaskDetail
              key={modal.task.id + modal.task.revision}
              task={tasks.find((t) => t.id === modal.task.id && t.revision >= modal.task.revision) || modal.task}
              manager={manager}
              done={done}
              products={products}
              suggestedDate={suggestedDate}
              onUpload={() => setModal({ kind: "upload" })}
              onOpenMail={openOriginalMail}
              onMailDisposition={(task, disposition) =>
                setModal({ kind: "task-mail-disposition", task, disposition })
              }
              onConfirmCandidate={(candidate, documentId) => setModal({ kind: "product", candidate, documentId })}
            />
            </Suspense>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}

function TaskDetail({
  task,
  manager,
  done,
  products,
  suggestedDate,
  onUpload,
  onOpenMail,
  onMailDisposition,
  onConfirmCandidate,
}: {
  task: Task;
  manager: Manager;
  done: () => void;
  products: Product[];
  suggestedDate?: string;
  onUpload: () => void;
  onOpenMail: (itemId: string) => void;
  onMailDisposition: (task: Task, disposition: "notification" | "duplicate" | "void") => void;
  onConfirmCandidate: (candidate: Candidate, documentId: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const evidence = task.candidates.flatMap(candidate => candidate.evidence || []);
  const sourceIds = [...new Set([task.payload.document_id, ...task.candidates.map(candidate => candidate.document_id), ...evidence.map(source => source.document_id)].filter((id): id is string => Boolean(id)))];
  const sourceDocuments = sourceIds.map(id => ({ id, filename: evidence.find(source => source.document_id === id)?.filename || (task.source_document?.id === id ? task.source_document.filename : null) || "来源材料" }));
  const [previewDocument, setPreviewDocument] = useState("");
  const isNavReview = ["parse", "validation", "conflict"].includes(task.kind);
  const isValuationReview = task.material_kind === "valuation";
  const [error, setError] = useState(""),
    [selected, setSelected] = useState(""),
    [reversal, setReversal] = useState(false);
  const canProcess = manager.permissions.member,
    canWrite = manager.permissions.write;
  const registrationCandidate = task.payload.next_action === "register_product"
    ? task.payload.errors?.find(error => error.candidate)?.candidate : undefined;
  if (task.payload.valuation_product_id) return <ValuationPanel productId={task.payload.valuation_product_id} initialDate={task.valuation_date || undefined} revision={task.revision} canWrite={canWrite} onOpenMail={onOpenMail} onSaved={done} />;
  if (task.kind === "archive_extraction" && task.payload.extraction_job_id) return <ArchiveExtractionPanel jobId={task.payload.extraction_job_id} canWrite={manager.permissions.write && manager.permissions.investor_write} canDownload={manager.permissions.download} onUpdated={done} />;
  if (task.payload.position_change_id) return <PositionChangePanel managerId={manager.id} changeId={task.payload.position_change_id} revision={task.revision} canWrite={manager.permissions.investor_write && manager.permissions.write} canDownload={manager.permissions.download} onOpenMail={onOpenMail} onCompleted={done} />;
  return (
    <div className="task-detail">
      <div className="task-context">
        <Status state={task.status} />
        <strong>{isValuationReview ? "估值表待核对" : taskLabel(task.kind, task.payload)}</strong>
        <span>
          {task.product_name} · {task.valuation_date || "待核对日期"}
        </span>
        <small>当前牌照成员均可直接处理，提交时记录实际账号。</small>
      </div>
      <div className={isNavReview ? "nav-review-layout" : ""}>
      {isNavReview && <EvidencePreview documents={selected && !previewDocument && !candidateDocument(task.candidates.find(r => r.id === selected)) ? [] : sourceDocuments} documentId={previewDocument} onDocumentChange={setPreviewDocument} canDownload={manager.permissions.archive && manager.permissions.download} />}
      <div className="nav-review-controls">
      <ErrorNote error={error} />
      {task.payload.errors?.map((e, i) => (
        <p key={i} className="parse-error">
          {e.reason || e.message}
        </p>
      ))}
      {task.payload.error && <p className="parse-error">{task.payload.error}</p>}
      {task.payload.message && <p className="parse-error">{task.payload.message}</p>}
      {registrationCandidate && task.status !== "resolved" && (
        <div className="candidate-card">
          <strong>{registrationCandidate.product_name}</strong>
          <p>{registrationCandidate.product_code} · 份额：{registrationCandidate.share_class || "待核对"}</p>
          <p className="inline-note">已收到估值表，产品尚未建档。核对后加入产品，同产品历史材料将自动继续解析。</p>
          {canWrite && manager.permissions.archive && task.payload.document_id && (
            <Button onClick={() => onConfirmCandidate(registrationCandidate, task.payload.document_id!)}>核对并加入产品</Button>
          )}
        </div>
      )}
      {task.mail_item_id && manager.permissions.archive &&
        (task.mail_item_category !== "investor_redemption" || manager.permissions.investor_read) && (
          <Button variant="outline" onClick={() => onOpenMail(task.mail_item_id!)}>
            <Mail />
            {evidence.length ? "查看异常关联邮件" : "查看原始邮件"}
          </Button>
        )}
      {task.status !== "resolved" && task.kind !== "investor_share" && task.mail_item_id && canWrite &&
        (task.mail_item_category !== "investor_redemption" || manager.permissions.investor_write) && (
          <div className="mail-disposition-actions">
            <span>这封邮件无需继续形成异常时：</span>
            <div className="row-actions">
              <Button variant="outline" onClick={() => onMailDisposition(task, "notification")}>仅作通知</Button>
              <Button variant="outline" onClick={() => onMailDisposition(task, "duplicate")}>重复邮件</Button>
              <Button variant="outline" onClick={() => onMailDisposition(task, "void")}>误发 / 作废</Button>
            </div>
          </div>
        )}
      {task.payload.document_id && manager.permissions.download && (
        <a className="text-link" href={`/api/documents/${task.payload.document_id}/download`}>
          下载原始材料核对
        </a>
      )}
      {task.status === "resolved" ? (
        <>
          <p className="inline-note">此事项已经解决，原始依据和处理结论保留。</p>
          <pre>{JSON.stringify(task.resolution, null, 2)}</pre>
        </>
      ) : (
        <>
          {(task.kind === "conflict" || task.kind === "validation") && (
            <>
              <p className="inline-note">请核对份额类别、估值日期及来源邮件的更正说明。标题中的更新提示仅供核对，收到较晚或字段齐全均不代表已经确认有效。选择候选后，左侧切换到对应原件。</p>
              <div className="candidate-list">
                {task.candidates.map(r => <NavCandidateCard key={r.id} candidate={r}
                  selected={selected === r.id} disabled={!canProcess}
                  canArchive={manager.permissions.archive} canDownload={manager.permissions.download}
                  canReadInvestors={manager.permissions.investor_read}
                  onSelect={() => { setSelected(r.id); setPreviewDocument(candidateDocument(r) || ""); }}
                  onPreview={setPreviewDocument} onOpenMail={onOpenMail} />)}
              </div>
              {canProcess && (
                <ActionForm
                  done={done}
                  label="确认有效版本"
                  disabled={!selected}
                  submit={(f) =>
                    post(`/tasks/${task.id}/resolve`, {
                      revision: task.revision,
                      record_id: selected,
                      reversal,
                      reason: val(f, "reason"),
                    })
                  }
                >
                  <label className="check-line">
                    <input
                      type="checkbox"
                      checked={reversal}
                      onChange={(e) => setReversal(e.target.checked)}
                    />
                    将本次确认标注为反账后
                  </label>
                  <Field label={reversal ? "反账原因（必填）" : "处理说明"}>
                    <textarea
                      name="reason"
                      rows={3}
                      maxLength={2000}
                      required={reversal || task.kind === "validation"}
                    />
                  </Field>
                  <p className="inline-note">
                    确认后，该估值日按选定版本展示并计算曲线；原记录不覆盖。收到时间保留为实际材料收到日期。
                  </p>
                </ActionForm>
              )}
            </>
          )}
          {task.kind === "investor_share" && (
            <div className="investor-share-task">
              {task.payload.document_id && <PositionImportPanel key={task.payload.document_id} managerId={manager.id} documentId={task.payload.document_id} revision={task.revision} canWrite={manager.permissions.investor_write && manager.permissions.write} canDownload={manager.permissions.download} onOpenMail={onOpenMail} />}
              <div className="investor-share-task-grid">
                <div><span>投资者</span><strong>{task.investor_name || "待识别"}</strong></div>
                <div><span>产品</span><strong>{task.product_name}</strong></div>
                <div><span>异常原因</span><strong>{task.payload.message || (task.payload.reason === "position_difference" ? "托管快照差异" : task.payload.missing_mail ? "缺少邮件依据" : "确认字段不完整")}</strong></div>
                <div><span>业务日期</span><strong>{task.valuation_date || task.payload.as_of_date || "待补充"}</strong></div>
              </div>
              {task.investor_share_event && (
                <div className="investor-share-task-record">
                  <strong>{shareEventLabels[task.investor_share_event.event_type]} · {task.investor_share_event.share_name || "总份额"}</strong>
                  <span>份额变动 {task.investor_share_event.units_delta === null ? "未提供" : number(task.investor_share_event.units_delta)}</span>
                  <span>确认后份额 {task.investor_share_event.balance_after === null ? "未提供" : number(task.investor_share_event.balance_after)}</span>
                </div>
              )}
              {task.investor_position_snapshot && (
                <div className="investor-share-task-record">
                  <strong>托管快照 · {task.investor_position_snapshot.share_name || "总份额"}</strong>
                  <span>托管份额 {number(task.investor_position_snapshot.units)}</span>
                  <span>差异 {number(task.payload.difference)}</span>
                </div>
              )}
              {task.investor_share_event?.status === "pending" && manager.permissions.investor_write && (
                <ActionForm
                  label="保存处理结论"
                  done={done}
                  submit={(form) => put(`/investor-share-events/${task.investor_share_event!.id}/status`, {
                    revision: task.investor_share_event!.revision,
                    status: val(form, "status"),
                    reason: val(form, "reason"),
                  })}
                >
                  <Field label="处理方式">
                    <select name="status" defaultValue="archived">
                      <option value="archived">仅保留来源，不计入份额</option>
                      <option value="void">误发或错误记录，作废</option>
                    </select>
                  </Field>
                  <Field label="处理说明"><textarea name="reason" required maxLength={2000} /></Field>
                  <p className="inline-note">需要计入份额时，请从原始邮件重新整理完整记录；旧记录和本次结论都会保留。</p>
                </ActionForm>
              )}
              {task.investor_position_snapshot && (
                <p className="inline-note">收到更新后的托管快照并登记后，旧差异会自动关闭；当前记录不会被直接改写。</p>
              )}
            </div>
          )}
          {canProcess && !registrationCandidate && ["parse", "validation"].includes(task.kind) && (
            <>
            {isValuationReview && <p className="inline-note">这是估值表核对事项。请向托管方取得包含缺失汇总项或明细的完整估值表，再上传补充材料；如果原件已完整，可重新解析。补录净值不能补齐估值表，也不能解除此异常。</p>}
            <div className="row-actions">
              {isValuationReview ? canWrite && <Button variant="outline" onClick={onUpload}>上传完整估值表</Button> :
              <Button variant="outline" onClick={() => setEditing(value => !value)}>
                {editing ? "收起补录" : "在此补齐净值"}
              </Button>}
              {task.payload.document_id && (
                <Button
                  variant="ghost"
                  onClick={async () => {
                    try {
                      await post(`/documents/${task.payload.document_id}/reparse`);
                      done();
                    } catch (e) {
                      setError((e as Error).message);
                    }
                  }}
                >
                  重新解析
                </Button>
              )}
            </div>
            </>
          )}
          {editing && canProcess && !isValuationReview && <NavForm key={task.id + task.revision} managerId={manager.id} products={products} task={task} suggestedDate={suggestedDate} done={done} />}
          {task.kind === "missing" && (
            <>
              <p className="inline-note">
                应收日 {task.payload.due_date || "待核对"}，截止 {task.payload.cutoff || "15:00"}。
                {task.payload.stage === "followup" ? "已跨交易日仍未收到，请核查并按需在托管平台补发。" : "已超过接收截止时间。"}
                材料匹配后解除缺件；解析和校验异常继续保留。
              </p>
              {task.payload.last_resend && <p className="inline-note">最近托管补发：{timestamp(task.payload.last_resend.at)} · {task.payload.last_resend.reason}。仍在等待材料。</p>}
              {canProcess && <ActionForm label="记录已在托管平台补发" done={done} submit={f => post(`/tasks/${task.id}/custodian-resend`, {revision: task.revision, reason: val(f, "reason")})}>
                <Field label="补发操作说明"><textarea name="reason" required maxLength={2000} placeholder="记录已完成的托管平台操作或回执信息" /></Field>
                <p className="inline-note">只记录你已完成的补发操作，不会替你发送邮件，也不会关闭缺件。</p>
              </ActionForm>}
              {manager.permissions.archive && <ActionForm label="确认对应净值材料已收到" done={done} submit={f => post(`/tasks/${task.id}/material-received`, {revision: task.revision, document_id: val(f, "document_id"), reason: val(f, "reason")})}>
                <RemoteRecordPicker<Doc> path={`/managers/${manager.id}/documents?receipt_product_id=${encodeURIComponent(task.product_id || "")}`}
                  label="已核对的净值附件" name="document_id" revision={task.revision}
                  format={d => `${d.filename} · ${timestamp(d.received_at)}`} />
                <Field label="材料对应关系说明"><textarea name="reason" required maxLength={2000} placeholder="确认材料对应本事项的产品、份额和估值日" /></Field>
                <p className="inline-note">适用于原件已到但解析未成功；仅解除缺件，不自动确认净值，不关闭解析异常。</p>
              </ActionForm>}
              {canWrite && (
                <Button onClick={onUpload}>
                  <Upload />
                  上传补充材料
                </Button>
              )}
            </>
          )}
          {task.kind === "mailbox" && (
            <p className="inline-note">
              需部署管理员检查服务器配置或网络。邮箱同步恢复后自动解决，不能手动忽略。
            </p>
          )}
        </>
      )}
      </div></div>
    </div>
  );
}
