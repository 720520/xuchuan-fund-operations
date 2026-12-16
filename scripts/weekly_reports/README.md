# 周报第一轮：来源盘点与两版试排

第一轮（历史阶段）只实现本地排版链路，没有注册业务API、任务队列或生产菜单。第二轮已接入系统，见本文末尾。输入为明确标识的合成快照；真实收益口径、产品资料核定与批量任务属于WR-03之后的工作。

## 运行

在仓库根目录执行，Python使用项目`.venv`，前端依赖使用现有`frontend/node_modules`：

```bash
# 只读本地库并核查所选截止点的来源原件哈希
.venv/bin/python scripts/weekly_reports/inventory.py --database runtime/development.db --archive runtime/archive --output outputs/weekly-reports-phase1-20261214

# 合成序列夹具；不会写入业务数据库
PYTHONPATH=backend .venv/bin/python scripts/weekly_reports/make_fixtures.py
frontend/node_modules/.bin/vite build --config frontend/vite.weekly-reports.config.ts

# 本机验收使用的工具位置，可换成部署时锁定的Playwright/Chromium版本
NODE_PATH=/home/yuan/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules \
REPORT_CHROMIUM_PATH=/home/yuan/.cache/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-linux64/chrome-headless-shell \
node scripts/weekly_reports/render.mjs outputs/weekly-reports-phase1-20261214

PYTHONPATH=backend .venv/bin/python scripts/weekly_reports/verify_outputs.py outputs/weekly-reports-phase1-20261214
PYTHONPATH=backend .venv/bin/pytest -q backend/tests/test_weekly_report_preview.py
npm --prefix frontend run typecheck
```

没有设置`REPORT_CHROMIUM_PATH`时，使用Playwright默认浏览器；需要先安装其匹配浏览器。此脚本没有自动下载依赖。字体从构建目录`report-fonts/v1/ReportSansSC-{Regular,Bold}.woff2`读取，常规和粗体随仓库分发。验收清单记录实际浏览器版本、字体哈希、输入与成品哈希、尺寸、耗时及溢出检查。目标部署环境仍须锁定镜像和版本，不能把本机通过视为生产验收。

构建只写`runtime/weekly-report-preview-web`，不覆盖现有主应用构建。渲染服务仅监听127.0.0.1临时端口、浏览器仅访问该源，结束后自动关闭。图片输出2560px宽；PDF采用A4专用紧凑样式，超长文案允许自然分页。图片中曲线为线性连接，不做改变数据极值的平滑。

## 初步输入契约

后端`backend/app/weekly_reports/schemas.py`中的`PreviewSnapshot`与前端`types.ts`定义`weekly-preview/1`，仅接受`layout_demo`与合成来源。它是排版契约，不能作为已核定的正式`ReportSnapshot`使用。

| 字段 | 约定 |
| --- | --- |
| product | 名称、代码、显示份额、成立日期与策略均为图片线索，尚未与正式产品资料版本绑定 |
| report_date / nav_date | 报告日期与净值截止日期分开；净值截止不得晚于报告日期 |
| metrics / benchmark | 计算原值为十进制字符串；展示字符串由上游准备；不可用值为null并显示原因或占位，不能填0 |
| chart_points | 日期有序且唯一；正有限值；末日与nav_date相同，末值与累计净值原值一致 |
| monthly | 每年12格；区间外为null；合成夹具月收益连乘得到年度收益，非展示数字求和 |
| strategy_text / feature_text / terms | 纯文本渲染，特点模块可选，条款按行组织 |
| provenance | 明示synthetic及生成脚本；真实来源ID、版本、收益口径与核定时间将在正式契约中补充 |

模板不读数据库、不查询业务API、不计算收益。图表只将十进制字符串转为坐标。演示计算函数只用于构造测试夹具，不复用为正式金融指标引擎。基准、年化与夏普本轮显示待接入/待核定。

## 验收与限制

- 标准/月度两版均输出PNG、JPG、单页A4 PDF、JSON快照；另有长名称、16组长文案与8年月表的两页压力样本，保存在runtime。
- 源字体、溢出、浏览器错误、快照/成品哈希、A4尺寸、非空页、全文关键内容均有自动检查；PDF还需用`pdftoppm`渲染后逐页人工查看，自动检查不能代替视觉检查。
- 已提供的文本“吉”标识是临时排版标记，不是原始品牌Logo。正式接入前应替换获核定的矢量/高清品牌资产。
- 微信原图发送/压缩效果、手机实机、目标服务器、生产并发和定时任务未验收。资料盘点仅覆盖本地结构化数据与限定原件搜索，没有宣称合同内容已经核定。
- 输出目录忽略Git。保留ZIP或按命令重新生成；真实数据盘点结果依赖核查时的数据库状态。

## 第二轮：系统内在线编辑与导出（2026-12-14）

本轮已接入主应用，入口为 **产品 → 报表中心**。上文“本地排版”描述保留为第一轮历史。当前生产菜单使用`weekly-draft/1`，不读取第一轮合成夹具。

### 使用

1. 明确选择产品、份额、报告日期及标准/月度版式，点击“新建草稿”。未建档的B/C份额不会被自动替换成总份额。
2. 编辑报告标题、策略介绍、产品特点和产品要素；勾选模块、上移/下移调整顺序。右侧实时更新。产品身份、净值、收益字段和草稿声明由系统控制。
3. 点击“保存草稿”，每次保存形成新版本。切换历史版本可只读查看旧内容；重新打开页面仍可找到草稿。离开有未保存内容的页面会提醒。
4. 点击导出PNG/JPG/PDF，会先保存当前修改，再导出明确的保存版本。需要产品查看和下载权限；操作失败保留草稿，可重试。
5. 来源净值变更后，打开草稿会提示。先保存文案，再点击“更新来源并保存新版本”；旧版内容和数据不改写。

### 数据边界

- 读取指定产品/份额、报告日期之前的有效净值指针，保存记录ID、原件ID和指针版本；撤销、校验异常与缺失累计净值保留断点。
- 报告日期和实际净值日分开。没有净值时显示待补齐，不造数、不外推。当前实际展示单位/累计净值和累计净值曲线；收益、年化、夏普、基准与月度收益统一待核定。
- 标题和文案编辑不会修改产品主档或净值记录。真实收益引擎、分红/复权与基准适配尚未启用；现阶段所有导出保留内部草稿说明。
- 当前支持单品创建及导出。跨产品批量任务、公共文案配置与定时自动生成仍属于后续阶段，不把当前循环渲染当作正式批量任务系统。

### 部署与文件

- 新增迁移0032（基于0031）：`weekly_report_drafts`、`weekly_report_versions`、`weekly_report_exports`。版本及导出记录有只追加数据库保护。部署前备份，执行`PYTHONPATH=backend .venv/bin/alembic -c backend/alembic.ini upgrade head`。
- `npm ci --prefix frontend`后构建`npm --prefix frontend run build`，会同时生成主应用与独立报告入口，并复制仓库内的WOFF2常规/粗体字体。无需系统TTC字体或`REPORT_FONT_DIR`。
- 已锁定Playwright 1.62.1。导出环境需要Node及Chromium：`frontend/node_modules/.bin/playwright install chromium --only-shell`；也可显式配置`REPORT_CHROMIUM_PATH`为经验证浏览器。本机当前启动器使用已验证的Chromium 156.0.8078.4；Playwright默认匹配的151.0.7922.34也已安装并完成导出检查，后续普通重启可直接使用默认版本。`REPORT_NODE`可指定Node路径，`REPORT_WEB_DIR`可指定报告构建路径。
- 导出脚本`export.mjs`接收服务器冻结JSON，使用只监听回环地址的临时服务，阻断外部请求；90秒超时。私有成品保存于`ARCHIVE_DIR/weekly-reports/<export_id>/`，含PNG/JPG/PDF、快照和哈希清单，不挂载为静态公开目录。下载再次校验产品权限、下载权及哈希。
- 本机已备份并应用0032；QA数据库、测试账号与测试周报只位于`runtime/weekly-report-phase2/`，不写入实际业务库。实际业务库新增周报数在升级时为0。
- API：牌照下`GET/POST weekly-reports`；草稿`GET/PUT /weekly-reports/{id}`、`GET versions`、`POST refresh`、`POST exports`；导出下载`GET /weekly-report-exports/{id}/{png|jpg|pdf}`。更新使用revision并发检查。

## 第三轮：单页自由画布（2026-12-15）

进入**产品 → 报表中心**，新建或打开最新草稿，点击**自由画布**。第一次从当前标题、策略、特点及条款生成可编辑页面；此后模板和画布内容分别保留，切换模式不会删除另一种布局。数据卡片与净值图继续引用同一冻结快照，底部产品身份、报告日期、实际净值日和内部草稿说明固定保留。

- 单击选中；拖动移动；拖拽四角缩放；双击文字直接编辑，Ctrl/Cmd+Enter结束编辑、Esc取消当前输入。侧栏可设置坐标、尺寸、字号、字重、对齐、文字/曲线色、填充、边框和圆角。
- 工具栏添加文字、矩形、圆形、图片/Logo、数据卡片与净值图。数据字段支持产品名称、报告日期、单位净值、累计净值、年化及夏普；未核定指标仍显示待核定。
- 数据卡片侧栏的“显示字段名称”可独立切换名称与数值/仅数值。`show_label`默认true，兼容旧草稿；设置随草稿版本保存，预览及PNG/JPG/PDF共用渲染，不改变绑定数值。
- 支持图层选择、上下移动、锁定/解锁、复制与删除；方向键微调，Shift+方向键10像素；Delete删除；Ctrl/Cmd+Z撤销，Shift+Ctrl/Cmd+Z或Ctrl/Cmd+Y重做。撤销最多保留40次当前编辑操作；保存/切换版本后使用历史版本回看。
- 可适应宽度或选择50%/75%/100%；“展开编辑区”提供大画布，“收起编辑区”后使用原有保存及导出按钮。历史版本只读。
- 图片接受10MB以内PNG/JPG/WebP，浏览器转为最长边1600px的内嵌PNG；单图编码不超过160万字符，总图编码不超过300万字符。服务端仅接收受限PNG数据，拒绝远程URL、SVG及任意HTML/CSS。单页最多60个元素。
- 页面固定1280×1810，默认下方110px保留来源说明。侧栏可取消“显示底部来源说明”，释放全部页面用于排版；`show_source_footer`随版本保存，旧草稿默认true。重新开启前须移开底部元素，避免遮挡；不改变系统内的来源记录和核定状态。元素位置被限制在页面可编辑区域。文字溢出会提示；导出服务再次检查，溢出拒绝导出且保留草稿。图片与字体加载完成后才输出。
- 画布PNG/JPG按2倍像素导出；PDF使用相同画布尺寸、单页输出，不套用旧模板的A4压缩/分页样式。三种成品使用同一个CanvasDocument渲染组件，不包含选择框和编辑控件。
- 新字段为`EditorialContent.layout_mode`和`canvas`，布局契约为version=1；保存在原有不可变版本JSON中，无新增数据库迁移。旧草稿缺少新字段时继续使用模板模式。

本轮不包括多页、可编辑表格、自由旋转、组合/吸附、模板库、批量生成或可编辑PPTX导出。原有收益核定边界不变。验收证据位于`runtime/weekly-report-canvas/`，测试账户、测试净值、图片和周报均在隔离QA库。


## Firefox字体兼容修复（2026-12-16）

Firefox 161实测拒绝旧TTC字体二进制，返回`SyntaxError: Invalid source buffer`。此前Chromium加载与网络重试验证不能覆盖此问题。现统一使用仓库内`frontend/public/report-fonts/v1/`的WOFF2字体，单独封装简体中文face并保留完整字形；正常构建不需要Python字体工具或系统Noto安装。字体许可、来源与输出哈希随文件分发。旧`REPORT_FONT_DIR`不再用于当前导出。

主应用、独立预览及两个导出脚本使用同一版本字体；导出清单记录实际WOFF2哈希。若需要重新生成字体，可在独立环境安装`fonttools[woff]==4.61.1`后执行`scripts/weekly_reports/build_web_fonts.py`，不要在用户正在编辑时替换同一版本字体。

验收：Firefox真实解码两种字重、画布无字体警告，中文编辑/保存、从Firefox发起导出与三种成品下载；Chromium图片/PDF字体及溢出检查。前端回归检查加载URL为WOFF2、文件头与版本清单哈希，防止再次误发TTC。证据在`runtime/weekly-report-font-compat/`。


## 第四轮：先设计、后绑定与批量生成（2026-12-16）

- 新入口“新建空白画布 / 使用模板”；原按产品新建入口保留折叠显示。画布可在未选择产品时编辑，以字段占位和空图提示预览，不虚构示例收益。
- 系统提供标准产品周报、简洁净值周报两套可编辑布局。个人模板按管理人及当前账号隔离，可保存新版本、回看历史、另存新模板；已有周报不会跟随模板更新。模板只存CanvasLayout，不存产品快照。普通文字、图片仍是固定内容，复制旧报告后需要把产品相关文字改为绑定卡片。
- 扩展绑定字段：产品代码、份额、成立日期、管理机构、策略介绍、产品要素。当前策略和产品要素沿用系统已有资料；缺失资料待补充，未接入的收益指标仍待核定。
- “选择产品查看实际效果”不创建草稿；按产品/份额/报告日期只读构建快照。生成时重新从选定产品读取来源，并冻结到独立周报版本，之后可在原编辑器逐份修改。
- 一批最多50份，明确选择份额；检查阶段加载真实数据、字体、图片并按1280px导出尺寸检测文字溢出。数据警告逐份展示，溢出/读取失败项不生成；正常项可继续。生成失败可重试，request_id记录保证响应丢失后的重试不重复创建草稿。
- PNG/JPG/PDF逐份生成，成功结果可以单独下载PDF或按选定格式ZIP打包；失败项保留并可重试。打包再次检查产品可见性、下载权限及文件SHA256，最多50个导出记录/100MB，文件名包含唯一导出ID以区分同产品不同份额。
- 当前批次在页面内执行，不是后台调度任务；切换/离开页面有未保存或运行中保护，已成功生成的周报保留在草稿列表。定时任务、多页、可编辑表格和指标计算不包含在本轮。
- 迁移0033新增weekly_report_templates、weekly_report_template_versions、weekly_report_creations。模板版本和请求记录只追加；正式升级前备份数据库，再迁移head。无旧业务表重建。
- 验收：模板持久化/版本/账号隔离、跨产品绑定、来源冻结、重复请求去重、ZIP权限和哈希校验、迁移回归；浏览器完整操作及导出证据在runtime/weekly-report-designer/。
