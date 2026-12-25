"use strict";

function readStored(key) {
  try {
    return window.localStorage.getItem(key);
  } catch (_error) {
    return null;
  }
}

function writeStored(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch (_error) {
    // localStorage can be unavailable in privacy modes; the toggle still works for this page.
  }
}

const SAVED_THEME = readStored("flowwright.console.theme");
const SAVED_LANG = readStored("flowwright.console.lang");
const INITIAL_THEME = ["system", "light", "dark"].includes(SAVED_THEME) ? SAVED_THEME : "system";
const INITIAL_LANG = ["zh", "en"].includes(SAVED_LANG)
  ? SAVED_LANG
  : (String(navigator.language || "en").toLowerCase().startsWith("zh") ? "zh" : "en");

const state = {
  overview: null,
  flows: [],
  collections: [],
  collectionsIndex: { byFlow: new Map() },
  actions: null,
  runs: [],
  flowDetails: new Map(),
  flowPromises: new Map(),
  filter: "",
  activeFlow: null,
  activeRun: null,
  view: "explore",
  historyTab: "runs",
  executions: null,
  activeExecution: null,
  completedExecution: null,
  selectedFlows: new Set(),
  tagFilter: new Set(),
  collectionFilter: null,
  groupBy: "namespace",
  collapsedTree: new Set(),
  showSelectedOnly: false,
  runnableOnly: false,
  approveDestructive: false,
  runnerTimer: null,
  onFilterChanged: null,
  themePref: INITIAL_THEME,
  lang: INITIAL_LANG,
  historyDetail: null,
};

const NS = "http://www.w3.org/2000/svg";
const VIEW_TITLES = {
  explore: "Explore",
  run: "Run",
  history: "History",
  actions: "Actions",
};

const ZH = {
  "Skip to workspace": "跳到工作区",
  "Primary": "主导航",
  "Local workspace console": "本地工作区控制台",
  "Explore": "探索",
  "Flows, groups & preview": "Flow、分组与预览",
  "Run": "运行",
  "Select & monitor batch": "选择并监控批次",
  "History": "历史",
  "Runs & test plans": "运行与测试计划",
  "Actions": "动作",
  "Action registry": "Action 注册表",
  "Workspace": "工作区",
  "loading…": "加载中…",
  "Display options": "显示选项",
  "Switch theme": "切换主题",
  "Switch language": "切换语言",
  "System": "跟随系统",
  "Light": "浅色",
  "Dark": "深色",
  "Theme: {name}": "主题：{name}",
  "Console": "控制台",
  "Flowwright Console": "Flowwright 控制台",
  "Flow start": "Flow 起始",
  "empty": "空",
  "cells": "单元格",
  "entries": "条目",
  "setup": "setup",
  "teardown": "teardown",
  "recording": "录制",
  "1 test plan": "1 个测试计划",
  "{count} test plans": "{count} 个测试计划",
  "Test plan": "测试计划",
  "Test plans": "测试计划",
  "legacy matrix": "旧 matrix",
  "Legacy matrix": "旧 matrix",
  "Test plan (suite)": "测试计划（Suite）",
  "Plan": "计划",
  "OTel {count}": "OTel {count}",
  "no artifact_root configured": "未配置 artifact_root",
  "evidence · {path}": "证据 · {path}",
  "Loading the workspace…": "正在加载工作区…",
  "Console error": "Console 错误",
  "The console could not read this view. Check the server terminal for details.": "Console 无法读取此视图，请查看服务端终端了解详情。",
  "Error": "错误",
  "unknown": "未知",
  "unavailable": "不可用",
  "unknown reason": "未知原因",
  "passed": "通过",
  "failed": "失败",
  "error": "错误",
  "running": "运行中",
  "completed": "已完成",
  "pending": "等待中",
  "cancelled": "已取消",
  "skipped": "跳过",
  "xpassed": "意外通过",
  "xfailed": "预期失败",
  "quarantined": "已隔离",
  "flaky": "不稳定",
  "ok": "成功",
  "unset": "未设置",
  "none": "无",
  "reusable": "可复用",
  "runnable": "可运行",
  "guarded": "受保护",
  "destructive": "破坏性",
  "read": "读取",
  "write": "写入",
  "mutate": "变更",
  "external": "外部",
  "call": "调用",
  "call_flow": "调用 Flow",
  "flow_ref": "Flow 引用",
  "select": "选择",
  "if": "条件",
  "foreach": "遍历",
  "parallel": "并行",
  "All matching flows": "所有匹配 Flow",
  "Untagged": "无标签",
  "Unclassified": "未分类",
  "Flows that belong to no suite or test plan": "不属于任何 Suite 或测试计划的 Flow",
  "Matrix": "矩阵",
  "Suite": "Suite",
  "Tags": "标签",
  "all match": "需全部匹配",
  "Filter by collection": "按 Collection 过滤",
  "Collection": "集合",
  "Namespace": "命名空间",
  "Tag": "标签",
  "Group by": "分组",
  "Group flows in the tree": "按此方式对 Flow 分组",
  "Runnable only": "仅可运行",
  "Selected only": "仅已选",
  "No Flows match the current filters.": "没有 Flow 匹配当前过滤条件。",
  "Select {id}": "选择 {id}",
  "Select all shown Flows": "选择所有显示的 Flow",
  "Select group {label}": "选择分组 {label}",
  "Expand {label}": "展开 {label}",
  "Collapse {label}": "收起 {label}",
  "Select shown": "选择显示项",
  "Invert shown": "反选显示项",
  "Clear": "清除",
  "Review in Run": "前往运行",
  "{selected} selected · {shown} of {total} shown": "已选 {selected} · 显示 {shown}/{total}",
  "no provider": "无 Provider",
  "All flows ({count})": "所有 Flow（{count}）",
  "Loading executions…": "正在加载执行记录…",
  "Explore flows": "探索 Flow",
  "See how many Flows exist, group them by namespace, tag or test plan, then preview a Flow's design.": "查看 Flow 数量，按命名空间、标签或测试计划分组，并预览 Flow 的设计。",
  "Refresh": "刷新",
  "Flows": "Flow",
  "Collections": "集合",
  "available as tree groups and filters": "可用于树分组与过滤",
  "Runs": "运行记录",
  "{runnable} runnable · {reusable} reusable": "{runnable} 可运行 · {reusable} 可复用",
  "Filter by id, title, tag or path": "按 id、标题、tag 或路径过滤",
  "Filter flows": "过滤 Flow",
  "Filter flows for the batch": "过滤批次 Flow",
  "Flow tree": "Flow 树",
  "Group by namespace, tag or collection": "可按命名空间、标签或 Collection 分组",
  "Select a Flow to preview": "选择一个 Flow 查看预览",
  "Its graph, steps, tags and collection membership will appear here.": "这里会显示它的图、步骤、标签与 Collection 归属。",
  "Loading Flow preview…": "正在加载 Flow 预览…",
  "Run this Flow": "运行此 Flow",
  "Selected for batch": "已加入批次",
  "Steps": "步骤",
  "Calls": "调用",
  "Covers": "覆盖",
  "Flow graph": "Flow 图",
  "{count} step node(s) · top to bottom execution": "{count} 个步骤节点 · 自上而下执行",
  "execution order": "执行顺序",
  "Details": "详情",
  "Flow id": "Flow ID",
  "Path": "路径",
  "Provider": "Provider",
  "Context": "上下文",
  "Contexts": "上下文",
  "context {name}": "上下文 {name}",
  "context {name} · {provider}": "上下文 {name} · {provider}",
  "{count} context(s)": "{count} 个上下文",
  "Artifacts": "产物",
  "Requirements": "要求",
  "Danger closure": "危险闭包",
  "Flow document": "Flow 文档",
  "{count} Actions": "{count} 个 Action",
  "provider {name}": "Provider {name}",
  "suite {name}": "Suite {name}",
  "destructive: {list}": "破坏性：{list}",
  "unclassified": "未分类",
  "Unreachable Flows": "不可达 Flow",
  "Duplicate ids": "重复 id",
  "Cycles": "循环引用",
  "Required, uncovered Actions": "必需但未覆盖的 Action",
  "Expired coverage waivers": "过期的覆盖豁免",
  "Required patterns matching no Action": "未匹配任何 Action 的必需 pattern",
  "No coverage or declaration gaps detected.": "未发现覆盖或声明缺口。",
  "Coverage and declaration checks · all clear": "覆盖与声明检查 · 全部通过",
  "Coverage and declaration checks · {count} item(s) need attention": "覆盖与声明检查 · {count} 项需要关注",
  "Select Flows": "选择 Flow",
  "Group, filter, then check the runnable leaves": "分组过滤后勾选可运行的 Flow",
  "Start batch": "开始批次",
  "Start batch ({count})": "开始批次（{count}）",
  "Batch queue": "批次队列",
  "serial · one Flow at a time": "串行 · 每次一个 Flow",
  "Approved destructive Actions apply to this batch only.": "已批准的破坏性 Action 仅对本次批次生效。",
  "Run a batch": "运行批次",
  "Select runnable Flows here; the queue runs them one at a time through the flowwright CLI.": "选择可运行的 Flow，队列会通过 flowwright CLI 逐个串行执行。",
  "execution ready": "执行可用",
  "execution unavailable": "执行不可用",
  "Open history": "打开历史",
  "Execution unavailable: {reason}": "执行不可用：{reason}",
  "No Flows selected yet. Check leaves in the tree to build the batch.": "尚未选择 Flow，请在树中勾选 Flow 来组成批次。",
  "Remove": "移除",
  "Remove {id} from the batch": "从批次移除 {id}",
  "Approve destructive Actions: {list}": "批准破坏性 Action：{list}",
  "Approve destructive Actions: {list}?": "批准破坏性 Action：{list}？",
  "Check \"Approve destructive Actions\" before starting: {list}": "开始前请勾选批准破坏性 Action：{list}",
  "Select at least one runnable Flow.": "至少选择一个可运行的 Flow。",
  "Starting the Flow process…": "正在启动 Flow 进程…",
  "Waiting for the first progress event.": "等待首个进度事件。",
  "Phase: {phase}…": "阶段：{phase}…",
  "Phase: {phase} · {finished} step(s) finished · {started} started": "阶段：{phase} · 已完成 {finished} 步 · 已开始 {started} 步",
  "starting": "启动中",
  "preparing": "准备中",
  "checking requirements": "检查运行要求",
  "building provider": "构建 Provider",
  "setting up provider": "设置 Provider",
  "opening provider": "打开 Provider",
  "running steps": "执行步骤",
  "cleanup": "清理",
  "capturing failure": "采集失败信息",
  "closing provider": "关闭 Provider",
  "finished": "已完成",
  "Currently running": "当前运行",
  "Current Flow": "当前 Flow",
  "No Flow is active right now.": "当前没有正在运行的 Flow。",
  "Waiting for the step to finish": "等待该步骤完成",
  "This step has been active for {elapsed} — it may be waiting or stuck.": "该步骤已运行 {elapsed}，可能正在等待或已卡住。",
  "Last event: {event}": "最近事件：{event}",
  "running {elapsed}": "运行 {elapsed}",
  "{count} other active step(s):": "另有 {count} 个进行中步骤：",
  "Live execution": "实时执行",
  "Batch {id} · serial queue through the flowwright CLI": "批次 {id} · 通过 flowwright CLI 串行执行",
  "{finished}/{total} finished": "{finished}/{total} 已完成",
  "{count} failed": "{count} 失败",
  "{count} cancelled": "{count} 已取消",
  "{count} error": "{count} 错误",
  "Batch progress": "批次进度",
  "{finished} of {total} Flows finished": "{finished}/{total} 个 Flow 已完成",
  "{finished} of {total} Flows finished · {failed} need attention": "{finished}/{total} 个 Flow 已完成 · {failed} 个需关注",
  "Stop batch": "停止批次",
  "Queued — waiting for earlier Flows in the batch.": "排队中 — 等待批次内之前的 Flow 完成。",
  "Batch items": "批次项",
  "{count} Flow(s) · live state every 0.4s": "{count} 个 Flow · 每 0.4 秒刷新状态",
  "Starting…": "启动中…",
  "View run": "查看记录",
  "Batch finished": "批次完成",
  "Batch cancelled": "批次已取消",
  "Start another batch": "开始新批次",
  "Open run history": "打开运行历史",
  "Batch result": "批次结果",
  "No destructive Actions were approved for this batch.": "本批次未批准任何破坏性 Action。",
  "Approved destructive Actions: {list}": "已批准的破坏性 Action：{list}",
  "Results": "结果",
  "{count} Flow(s)": "{count} 个 Flow",
  "Status": "状态",
  "Exit": "退出码",
  "Time": "耗时",
  "Evidence": "证据",
  "Detail": "详情",
  "Runs": "运行记录",
  "Test plan results": "测试计划结果",
  "Test plan result": "测试计划结果",
  "History sections": "历史分区",
  "Loading history…": "正在加载历史…",
  "Evidence runs and test plan summaries under artifact_root.": "artifact_root 下的运行证据与测试计划摘要。",
  "{count} run(s)": "{count} 条记录",
  "{count} result(s)": "{count} 条结果",
  "newest first": "最新优先",
  "Declared suites": "已声明 Suite",
  "{count} declared": "已声明 {count} 个",
  "Lifecycle": "生命周期",
  "no evidence yet": "暂无证据",
  "No runs under artifact_root.": "artifact_root 下没有运行记录。",
  "Flow hash": "Flow 哈希",
  "No test plan results under artifact_root.": "artifact_root 下没有测试计划结果。",
  "Exit": "退出码",
  "Result": "结果",
  "Matrix": "矩阵",
  "Cells": "单元格",
  "Totals": "汇总",
  "Shard": "分片",
  "No suite results under artifact_root.": "artifact_root 下没有 Suite 结果。",
  "Title": "标题",
  "Entries": "条目",
  "all": "全部",
  "exit {code}": "退出 {code}",
  "Action": "Action",
  "Pointer": "Pointer",
  "args ": "参数 ",
  "required ": "必填 ",
  "Grouped by Action namespace; expand a group or search to inspect arguments, effects and providers.": "按 Action 命名空间分组；展开分组或搜索以查看参数、effects 与 providers。",
  "{count} registered": "已注册 {count} 个",
  "version {version}": "版本 {version}",
  "This workspace has no Action manifest.": "此工作区没有 Action manifest。",
  "Filter Actions by name, argument, effect or provider": "按名称、参数、effect 或 provider 过滤 Action",
  "Filter Actions": "过滤 Action",
  "Expand all": "全部展开",
  "Collapse all": "全部折叠",
  "{matched} / {total} actions": "{matched} / {total} 个 Action",
  "{count} actions": "{count} 个 Action",
  "providers {list}": "provider：{list}",
  "{count} guarded/destructive": "{count} 个受保护/破坏性",
  "{count} mutate": "{count} 个变更",
  "(root)": "(顶层)",
  "(other)": "(其他)",
  "No Actions match this filter.": "没有 Action 匹配当前过滤。",
  "{matches} of {total} Actions shown": "显示 {matches}/{total} 个 Action",
  "{groups} groups · {total} Actions": "{groups} 个分组 · {total} 个 Action",
  "Loading {name}…": "正在加载 {name}…",
  "Test plan result (legacy matrix)": "测试计划结果（旧 matrix）",
  "Legacy matrix summary JSON": "旧 matrix 摘要 JSON",
  "matrix {hash}": "matrix {hash}",
  "shard {index}/{count}": "分片 {index}/{count}",
  "Reload": "刷新",
  "Back": "返回",
  "Flake rate": "抖动率",
  "budget {count}": "预算 {count}",
  "{count} cell(s)": "{count} 个单元格",
  "Cell": "单元格",
  "Category": "类别",
  "Inputs": "输入",
  "Attempts": "尝试次数",
  "Matrix summary JSON": "矩阵摘要 JSON",
  "Suite result": "Suite 结果",
  "suite {id}": "suite {id}",
  "Setup / Teardown": "Setup / Teardown",
  "Env keys": "环境变量字段",
  "{count} entry/entries": "{count} 个条目",
  "{count} soft failure(s)": "{count} 个软失败",
  "Role": "角色",
  "Modifier": "修正项",
  "Suite summary JSON": "Suite 摘要 JSON",
  "Compare with run": "与记录比较",
  "Compare with another run": "与另一条记录比较",
  "diff verdict, trace kinds and artifact files": "对比结论、trace 类型与产物文件",
  "Compare": "比较",
  "Recording": "录制",
  "Recording has no Actions.": "录制中没有 Action。",
  "{count} action(s) · {source}": "{count} 个 Action · {source}",
  "Result / error": "结果 / 错误",
  "Raw OTLP/JSON": "原始 OTLP/JSON",
  "{count} validation problem(s)": "{count} 个校验问题",
  "valid OTLP structure": "OTLP 结构有效",
  "Span": "Span",
  "Events": "事件",
  "Duration": "耗时",
  "This trace has no spans.": "该 trace 没有 span。",
  "OTel": "OTel",
  "{source} · {spans} span(s) · {events} event(s)": "{source} · {spans} 个 span · {events} 个事件",
  "Back to runs": "返回运行记录",
  "canonical AST + referenced Flows": "规范化 AST 与引用的 Flow",
  "Registry hash": "注册表 hash",
  "Files": "文件",
  "Outcome": "结果",
  "Exit code": "退出码",
  "Soft failures": "软失败",
  "Cleanup": "清理",
  "Failure capture": "失败采集",
  "Close": "关闭",
  "Close detail": "关闭详情",
  "Trace": "Trace",
  "Manifest and outcome JSON": "manifest 与 outcome JSON",
  "Comparing runs…": "正在比较记录…",
  "Run comparison": "运行对比",
  "same flow": "同一 Flow",
  "different flow": "不同 Flow",
  "same flow hash": "Flow hash 相同",
  "flow hash changed": "Flow hash 已变化",
  "same registry": "注册表相同",
  "registry changed": "注册表已变化",
  "Left run": "左侧记录",
  "Right run": "右侧记录",
  "Back to history": "返回历史",
  "Cleanup error": "清理错误",
  "Cleanup category": "清理类别",
  "exit {code} · {events} event(s) · {files} file(s)": "退出 {code} · {events} 个事件 · {files} 个文件",
  "Verdict and identity": "结论与标识",
  "verdict changed": "结论不同",
  "verdict identical": "结论相同",
  "Field": "字段",
  "Left": "左侧",
  "Right": "右侧",
  "Delta": "差异",
  "Kind": "类型",
  "First event difference at index {index}": "首个差异事件索引 {index}",
  "{left} → {right} event(s), different": "{left} → {right} 个事件，不同",
  "{left} event(s), identical": "{left} 个事件，相同",
  "Only left": "仅左侧",
  "Only right": "仅右侧",
  "Changed size": "大小变化",
  "Artifact files": "产物文件",
  "file set changed": "文件集合不同",
  "file set identical": "文件集合相同",
  "This run wrote no files.": "该记录没有写入文件。",
  "No trace events.": "没有 trace 事件。",
  "Showing {shown} of {total} events.": "显示 {shown}/{total} 个事件。",
  "clean": "正常",
  "flow {id}": "Flow {id}",
  "call_flow {id}": "调用 Flow {id}",
  "Call flow {id}": "调用 Flow {id}",
  "Flow {id}": "Flow {id}",
  "entry point": "入口",
  "bind {name}": "绑定 {name}",
  "[{count} items]": "[{count} 项]",
  "{count} keys": "{count} 个键",
  "+{count} more": "+{count} 项",
  "Screenshots": "截图",
  "step-attached visuals": "附在步骤上的视觉信息",
  "{count} screenshot(s) · attached to steps": "{count} 张截图 · 附在步骤上",
  "History cleanup": "历史记录清理",
  "preview first, then delete": "先预览，再删除",
  "Cleanup rule": "清理规则",
  "runs, suites and matrix results under artifact_root": "artifact_root 下的 run、suite 与 matrix 结果",
  "Combined rules keep the newest N per kind and only remove entries older than the age threshold. Nothing outside artifact_root is touched.": "组合规则会按类型保留最新的 N 条，并且只删除超过天数阈值的记录。不会触碰 artifact_root 之外的任何文件。",
  "Older than days": "超过天数",
  "Keep newest per kind": "每类保留最新数量",
  "Kinds": "类型",
  "run": "run",
  "suite": "suite",
  "matrix": "matrix",
  "Preview cleanup": "预览清理",
  "Artifact root": "产物根目录",
  "Stored results": "已存结果",
  "Stored size": "占用空间",
  "By kind": "按类型",
  "Name": "名称",
  "Age": "时间",
  "Size": "大小",
  "Modified": "修改时间",
  "{days} d": "{days} 天",
  "Would delete {count} result(s) ({bytes})": "将删除 {count} 条结果（{bytes}）",
  "Delete {count} result(s)": "删除 {count} 条结果",
  "Delete stored results {rule}? This cannot be undone.": "确认删除{rule}的已存结果？此操作不可撤销。",
  "Deleted {count} result(s), freed {bytes}.": "已删除 {count} 条结果，释放 {bytes}。",
  "No result directories match these filters.": "没有符合条件的结果目录。",
  "Older than days must be a positive number.": "超过天数必须是正数。",
  "Keep newest per kind must be a non-negative integer.": "每类保留数量必须是非负整数。",
  "Set an age or keep count.": "请设置超过天数或保留数量。",
  "Select at least one result kind.": "至少选择一种结果类型。",
  "older than {days} day(s)": "超过 {days} 天",
  "outside the newest {keep} per kind": "不在每类最新 {keep} 条内",
  "No description": "暂无说明",
};


function t(text, vars) {
  if (text == null) return "";
  let value = String(text);
  if (state.lang === "zh") value = Object.prototype.hasOwnProperty.call(ZH, value) ? ZH[value] : value;
  if (vars) {
    value = value.replace(/\{(\w+)\}/g, (match, key) => (Object.prototype.hasOwnProperty.call(vars, key) ? String(vars[key]) : match));
  }
  return value;
}

function localizeText(value) {
  if (value == null) return "";
  if (typeof value === "string") return value;
  if (typeof value === "object" && !Array.isArray(value)) {
    const entries = Object.entries(value)
      .filter((item) => typeof item[1] === "string")
      .map((item) => [String(item[0]).replace(/_/g, "-").toLowerCase(), item[1]]);
    if (!entries.length) return "";
    const wanted = String(state.lang || "zh").toLowerCase();
    const exact = entries.find((item) => item[0] === wanted);
    if (exact && exact[1].trim()) return exact[1];
    const base = wanted.split("-")[0];
    const baseExact = entries.find((item) => item[0] === base);
    if (baseExact && baseExact[1].trim()) return baseExact[1];
    const prefixed = entries.find((item) => item[0].split("-")[0] === base && item[1]);
    if (prefixed && prefixed[1].trim()) return prefixed[1];
    const fallback = entries.find((item) => item[0] === "default");
    if (fallback && fallback[1].trim()) return fallback[1];
    const any = entries.find((item) => item[1]);
    return any && any[1].trim() ? any[1] : "";
  }
  return String(value);
}

function localizedSearchText(value) {
  if (value == null) return "";
  if (typeof value === "string") return value;
  if (typeof value === "object" && !Array.isArray(value)) {
    return Object.values(value).filter((item) => typeof item === "string").join(" ");
  }
  return String(value);
}

function applyStaticI18n() {
  document.documentElement.lang = state.lang === "zh" ? "zh-CN" : "en";
  document.querySelectorAll("[data-i18n]").forEach((node) => {
    node.textContent = t(node.dataset.i18n);
  });
  document.querySelectorAll("[data-i18n-aria]").forEach((node) => {
    node.setAttribute("aria-label", t(node.dataset.i18nAria));
  });
  document.querySelectorAll("[data-i18n-title]").forEach((node) => {
    node.setAttribute("title", t(node.dataset.i18nTitle));
  });
}

const THEME_CYCLE = ["system", "light", "dark"];

function resolvedTheme() {
  if (state.themePref === "light" || state.themePref === "dark") return state.themePref;
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function applyTheme() {
  const resolved = resolvedTheme();
  document.documentElement.dataset.theme = resolved;
  document.documentElement.style.colorScheme = resolved;
  writeStored("flowwright.console.theme", state.themePref);
  updateTopbarControls();
}

function updateTopbarControls() {
  const themeButton = document.getElementById("theme-toggle");
  const themeLabel = document.getElementById("theme-label");
  const langButton = document.getElementById("lang-toggle");
  const langLabel = document.getElementById("lang-label");
  const themeName = t(state.themePref === "system" ? "System" : state.themePref === "light" ? "Light" : "Dark");
  if (themeLabel) themeLabel.textContent = themeName;
  if (themeButton) {
    themeButton.setAttribute("aria-label", t("Theme: {name}", { name: themeName }));
    themeButton.title = t("Switch theme");
  }
  if (langLabel) langLabel.textContent = state.lang === "zh" ? "EN" : "中文";
  if (langButton) {
    langButton.setAttribute("aria-label", t("Switch language"));
    langButton.title = t("Switch language");
  }
}

function setLanguage(lang) {
  if (lang !== "zh" && lang !== "en") return;
  state.lang = lang;
  writeStored("flowwright.console.lang", lang);
  applyStaticI18n();
  updateTopbarControls();
  if (state.overview) rerenderCurrentView();
  else if (state.view) setNav(state.view);
}

function rerenderCurrentView() {
  if (state.view === "explore") {
    if (state.overview) showExplore();
  } else if (state.view === "run") {
    if (state.executions) renderRunnerView();
    else showRunner(false);
  } else if (state.view === "history") {
    const detail = state.historyDetail;
    if (detail && detail.kind === "run") showRun(detail.name);
    else if (detail && detail.kind === "matrix") showMatrix(detail.name);
    else if (detail && detail.kind === "suite") showSuiteResult(detail.name);
    else if (detail && detail.kind === "compare") showCompare(detail.left, detail.right);
    else showHistory(state.historyTab);
  } else if (state.view === "actions") {
    showActions();
  }
}

function h(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (key === "class") node.className = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key === "checked") node.checked = Boolean(value);
    else if (key === "indeterminate") node.indeterminate = Boolean(value);
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (value === true) node.setAttribute(key, "");
    else if (value !== false && value != null) node.setAttribute(key, String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function svg(tag, attrs, ...children) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value != null) node.setAttribute(key, String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child != null) node.append(child);
  }
  return node;
}

function $(selector) {
  return document.querySelector(selector);
}

async function api(path, options) {
  const request = Object.assign({}, options || {});
  request.headers = Object.assign({ Accept: "application/json" }, request.headers || {});
  const response = await fetch(path, request);
  const text = await response.text();
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    throw new Error(`${path}: ${response.status} ${text.slice(0, 200)}`);
  }
  if (!response.ok) throw new Error(data.error || `${path}: ${response.status}`);
  return data;
}

function postJson(path, body) {
  return api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

function viewRoot() {
  return $("#view");
}

function toast(message, tone) {
  const stack = $("#toast-stack");
  if (!stack) return;
  const node = h("div", { class: `toast${tone === "error" ? " error" : ""}` }, message);
  node.setAttribute("role", tone === "error" ? "alert" : "status");
  stack.append(node);
  setTimeout(() => node.remove(), 7000);
}

function pageHead(title, sub, ...badges) {
  return h(
    "div",
    { class: "page-head" },
    h("div", {}, h("h1", {}, title), sub ? h("div", { class: "sub" }, sub) : null),
    h("div", { class: "badges" }, ...badges)
  );
}

function pill(text, tone, extra) {
  return h("span", { class: `pill ${tone || ""} ${extra || ""}`.trim() }, t(text));
}

function statusTone(status) {
  if (status === "passed" || status === "completed") return "green";
  if (status === "failed" || status === "xpassed") return "red";
  if (status === "error") return "yellow";
  if (status === "running") return "blue";
  if (status === "skipped" || status === "xfailed" || status === "quarantined" || status === "cancelled") return "purple";
  return "";
}

function statusPill(status) {
  return pill(status || "unknown", statusTone(status));
}

function durationText(seconds) {
  if (seconds == null) return "—";
  const value = Number(seconds);
  if (!Number.isFinite(value)) return "—";
  if (value < 1) return `${Math.round(value * 1000)} ms`;
  return `${value.toFixed(2)} s`;
}

function formatElapsed(seconds) {
  if (seconds == null) return "—";
  const value = Number(seconds);
  if (!Number.isFinite(value)) return "—";
  if (value < 60) return `${value.toFixed(1)} s`;
  const minutes = Math.floor(value / 60);
  return `${minutes}m ${Math.round(value - minutes * 60)}s`;
}

function totalsText(totals) {
  if (!totals) return "";
  return Object.entries(totals)
    .filter(([, count]) => count)
    .map(([key, count]) => `${count} ${t(key)}`)
    .join(" · ") || t("empty");
}

function stat(label, value, note) {
  return h(
    "div",
    { class: "stat compact" },
    h("div", { class: "label" }, t(label)),
    h("div", { class: "value" }, value),
    note ? h("div", { class: "note", title: note }, t(note)) : null
  );
}

function panel(title, hint, body, flush) {
  return h(
    "section",
    { class: "panel" },
    h("div", { class: "panel-head" }, h("h2", {}, t(title)), hint ? h("span", { class: "hint" }, t(hint)) : null),
    h("div", { class: `panel-body ${flush ? "flush" : ""}`.trim() }, body)
  );
}

function chip(text, className) {
  return h("span", { class: `chip ${className || ""}`.trim() }, text);
}

function chipList(values, className) {
  if (!values || values.length === 0) return chip(t("none"), "blank");
  return h("div", { class: "chips" }, values.map((value) => chip(value, className)));
}

function kv(rows) {
  const list = h("dl", { class: "kv" });
  for (const row of rows || []) {
    if (!Array.isArray(row)) continue;
    const [key, value] = row;
    if (value == null) continue;
    list.append(h("dt", {}, key), h("dd", {}, value));
  }
  return list;
}

function shortHash(value) {
  return value ? String(value).slice(0, 12) : "—";
}

function formatBytes(size) {
  if (size == null) return "—";
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

function formatTime(seconds) {
  if (!seconds) return "—";
  return new Date(seconds * 1000).toLocaleString(state.lang === "zh" ? "zh-CN" : "en-US");
}

function fileUrl(runName, path) {
  const encoded = path.split("/").map(encodeURIComponent).join("/");
  return `/api/runs/${encodeURIComponent(runName)}/file/${encoded}`;
}

function isImage(path) {
  return /\.(png|bmp|jpe?g|webp)$/i.test(path);
}

function truncate(value, length) {
  const text = String(value);
  return text.length > length ? `${text.slice(0, length - 1)}…` : text;
}

function setNav(view) {
  state.view = view;
  if (view !== "run") stopExecutionPolling();
  document.querySelectorAll("#nav button").forEach((button) => {
    const active = button.dataset.view === view;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  document.title = `${t(VIEW_TITLES[view] || "Console")} · ${t("Flowwright Console")}`;
}

function stopExecutionPolling() {
  if (state.runnerTimer != null) {
    clearInterval(state.runnerTimer);
    state.runnerTimer = null;
  }
}

function startExecutionPolling() {
  stopExecutionPolling();
  state.runnerTimer = setInterval(refreshRunnerExecutions, 400);
}

function renderWorkspace() {
  if (!state.overview) return;
  const workspace = state.overview.workspace;
  const workspaceNode = $("#workspace");
  if (workspaceNode) {
    workspaceNode.textContent = workspace.root;
    workspaceNode.title = workspace.path || workspace.root;
  }
  const artifact = $("#artifact-root");
  if (artifact) {
    artifact.textContent = workspace.artifact_root
      ? t("evidence · {path}", { path: workspace.artifact_root })
      : t("no artifact_root configured");
  }
}

function buildCollectionIndex(collections) {
  const byFlow = new Map();
  for (const collection of collections || []) {
    for (const flowId of collection.flows || []) {
      if (!byFlow.has(flowId)) byFlow.set(flowId, []);
      byFlow.get(flowId).push(collection);
    }
  }
  return { byFlow };
}

async function loadAllData() {
  const [overview, flows, collections, actions, runs, executions] = await Promise.all([
    api("/api/overview"),
    api("/api/flows"),
    api("/api/collections"),
    api("/api/actions"),
    api("/api/runs"),
    api("/api/executions"),
  ]);
  state.overview = overview;
  state.flows = flows.flows;
  state.collections = collections.collections || [];
  state.collectionsIndex = buildCollectionIndex(state.collections);
  state.actions = actions;
  state.runs = runs.runs;
  state.executions = executions;
  state.flowDetails.clear();
  state.flowPromises.clear();
  if (executions.active) state.activeExecution = executions.active;
  else state.activeExecution = null;
}

function flowById(flowId) {
  return state.flows.find((flow) => flow.id === flowId);
}

function flowTitle(flowId) {
  const flow = flowById(flowId);
  return flow && localizeText(flow.title) ? localizeText(flow.title) : flowId;
}

function flowHasProvider(flow) {
  return Boolean(flow.provider) || (Array.isArray(flow.contexts) && flow.contexts.length > 0);
}

function flowDestructiveActions(flow) {
  const actions = (state.actions && state.actions.actions) || [];
  const byName = new Map(actions.map((action) => [action.name, action]));
  return (flow.danger || []).filter((name) => {
    const action = byName.get(name);
    return action && action.danger === "destructive";
  });
}

function selectedRunnerFlows() {
  return state.flows.filter(
    (flow) => state.selectedFlows.has(flow.id) && flow.runnable && flowHasProvider(flow)
  );
}

function selectedDestructiveActions() {
  const names = [];
  for (const flow of selectedRunnerFlows()) {
    for (const name of flowDestructiveActions(flow)) {
      if (!names.includes(name)) names.push(name);
    }
  }
  return names;
}

function runnerFlowSelectable(flow, available) {
  return Boolean(available && flow.runnable && flowHasProvider(flow));
}

function flowVisible(flow) {
  const filter = state.filter.trim().toLowerCase();
  const tags = Array.isArray(flow.tags) ? flow.tags : [];
  for (const tag of state.tagFilter) {
    if (!tags.includes(tag)) return false;
  }
  if (state.runnableOnly && !flow.runnable) return false;
  if (state.showSelectedOnly && !state.selectedFlows.has(flow.id)) return false;
  if (state.collectionFilter) {
    const listed = state.collectionsIndex.byFlow.get(flow.id) || [];
    if (state.collectionFilter === "unclassified") {
      if (listed.length > 0) return false;
    } else if (!listed.some((collection) => collection.key === state.collectionFilter)) {
      return false;
    }
  }
  if (!filter) return true;
  const collections = (state.collectionsIndex.byFlow.get(flow.id) || [])
    .map((collection) => `${collection.kind} ${collection.id}`)
    .join(" ");
  const searchable = [
    flow.id,
    localizedSearchText(flow.title),
    localizedSearchText(flow.description),
    flow.path || "",
    flow.suite || "",
    flow.provider || "",
    ...(flow.contexts || []).map((context) => `${context.name} ${context.provider || ""}`),
    collections,
    ...tags,
    ...(flow.requirements || []),
  ].join(" ");
  return searchable.toLowerCase().includes(filter);
}

function visibleFlows() {
  return state.flows.filter(flowVisible);
}

function flowTagCounts() {
  const counts = new Map();
  for (const flow of state.flows) {
    for (const tag of flow.tags || []) {
      counts.set(tag, (counts.get(tag) || 0) + 1);
    }
  }
  return [...counts.entries()].sort((a, b) => a[0].localeCompare(b[0]));
}

function collectionCounts() {
  const map = new Map();
  for (const collection of state.collections) map.set(collection.key, collection.flow_count ?? (collection.flows || []).length);
  let unclassified = 0;
  for (const flow of state.flows) {
    if (!(state.collectionsIndex.byFlow.get(flow.id) || []).length) unclassified += 1;
  }
  return { map, unclassified };
}

function buildFlowTree(flows) {
  const root = {
    path: "root",
    label: t("All matching flows"),
    children: new Map(),
    flows: [],
  };
  if (state.groupBy === "tag") {
    for (const flow of flows) {
      const tags = (flow.tags || []).filter(Boolean);
      if (!tags.length) {
        if (!root.children.has("untagged")) {
          root.children.set("untagged", { path: "tag:__untagged", label: t("Untagged"), children: new Map(), flows: [] });
        }
        root.children.get("untagged").flows.push(flow);
        continue;
      }
      for (const tag of tags) {
        if (!root.children.has(tag)) {
          root.children.set(tag, { path: `tag:${tag}`, label: tag, children: new Map(), flows: [] });
        }
        root.children.get(tag).flows.push(flow);
      }
    }
    return root;
  }
  if (state.groupBy === "collection") {
    for (const flow of flows) {
      const collections = state.collectionsIndex.byFlow.get(flow.id) || [];
      if (!collections.length) {
        if (!root.children.has("unclassified")) {
          root.children.set("unclassified", {
            path: "collection:__unclassified",
            label: t("Unclassified"),
            title: t("Flows that belong to no matrix or suite"),
            children: new Map(),
            flows: [],
          });
        }
        root.children.get("unclassified").flows.push(flow);
      }
      for (const collection of collections) {
        if (!root.children.has(collection.key)) {
          root.children.set(collection.key, {
            path: `collection:${collection.key}`,
            label: `${t("Test plan")} · ${collection.id}${collection.legacy_matrix ? ` (${t("legacy matrix")})` : ""}`,
            title: collection.path || collection.id,
            children: new Map(),
            flows: [],
          });
        }
        root.children.get(collection.key).flows.push(flow);
      }
    }
    return root;
  }
  for (const flow of flows) {
    const parts = String(flow.id).split(".").filter(Boolean);
    let node = root;
    let prefix = "";
    for (let index = 0; index < parts.length - 1; index += 1) {
      const segment = parts[index];
      prefix = prefix ? `${prefix}.${segment}` : segment;
      if (!node.children.has(segment)) {
        node.children.set(segment, {
          path: `ns:${prefix}`,
          label: segment,
          children: new Map(),
          flows: [],
        });
      }
      node = node.children.get(segment);
    }
    node.flows.push(flow);
  }
  return root;
}

function selectableFlowsInNode(node, available, seen = new Set(), output = []) {
  for (const flow of node.flows) {
    if (runnerFlowSelectable(flow, available) && !seen.has(flow.id)) {
      seen.add(flow.id);
      output.push(flow);
    }
  }
  for (const child of node.children.values()) {
    selectableFlowsInNode(child, available, seen, output);
  }
  return output;
}

function focusDataKey(key) {
  if (!key) return;
  const target = Array.from(document.querySelectorAll("[data-filter-key]"))
    .find((element) => element.dataset.filterKey === key);
  if (target) target.focus();
}

function renderFilterPanel(host, onRedraw) {
  host.replaceChildren();
  const change = (key) => {
    onRedraw(key);
  };
  const parts = [];
  const tagCounts = flowTagCounts();
  if (tagCounts.length > 0) {
    parts.push(
      h(
        "div",
        { class: "filter-group" },
        h(
          "div",
          { class: "filter-label-col" },
          h("span", { class: "filter-label" }, t("Tags")),
          state.tagFilter.size ? h("span", { class: "filter-hint" }, t("all match")) : null
        ),
        h(
          "div",
          { class: "filter-chips" },
          tagCounts.map(([tag, count]) => {
            const active = state.tagFilter.has(tag);
            return h(
              "button",
              {
                type: "button",
                class: `filter-chip${active ? " active" : ""}`,
                "data-filter-key": `tag:${tag}`,
                "aria-pressed": active ? "true" : "false",
                onclick: () => {
                  if (state.tagFilter.has(tag)) state.tagFilter.delete(tag);
                  else state.tagFilter.add(tag);
                  change(`tag:${tag}`);
                },
              },
              h("span", { class: "label" }, tag),
              h("span", { class: "count" }, String(count))
            );
          })
        )
      )
    );
  }

  const collectionCountsValue = collectionCounts();
  if (state.collections.length > 0 || collectionCountsValue.unclassified > 0) {
    const collectionSelect = h("select", {
      id: "collection-filter",
      class: "filter-select",
      "data-filter-key": "collection",
      "aria-label": t("Filter by collection"),
      onchange: (event) => {
        state.collectionFilter = event.target.value || null;
        change("collection");
      },
    });
    const addOption = (value, label) => {
      const option = h("option", { value }, label);
      if ((state.collectionFilter ?? "") === value) option.selected = true;
      collectionSelect.append(option);
    };
    addOption("", t("All flows ({count})", { count: state.flows.length }));
    for (const collection of state.collections) {
      const count = collectionCountsValue.map.get(collection.key) ?? 0;
      const suffix = collection.legacy_matrix ? ` (${t("legacy matrix")})` : "";
      addOption(collection.key, `${t("Test plan")} · ${collection.id}${suffix} (${count})`);
    }
    if (collectionCountsValue.unclassified > 0) {
      addOption("unclassified", `${t("Unclassified")} (${collectionCountsValue.unclassified})`);
    }
    parts.push(
      h(
        "div",
        { class: "filter-group" },
        h(
          "div",
          { class: "filter-label-col" },
          h("label", { class: "filter-label", for: "collection-filter" }, t("Collection"))
        ),
        collectionSelect
      )
    );
  }

  const groupOptions = [
    ["namespace", t("Namespace")],
    ["tag", t("Tag")],
    ["collection", t("Collection")],
  ];
  parts.push(
    h(
      "div",
      { class: "filter-group" },
      h("div", { class: "filter-label-col" }, h("span", { class: "filter-label" }, t("Group by"))),
      h(
        "div",
        { class: "segmented", role: "group", "aria-label": t("Group flows in the tree") },
        groupOptions.map(([value, label]) =>
          h(
            "button",
            {
              type: "button",
              class: state.groupBy === value ? "active" : "",
              "data-filter-key": `group:${value}`,
              "aria-pressed": state.groupBy === value ? "true" : "false",
              onclick: () => {
                state.groupBy = value;
                change(`group:${value}`);
              },
            },
            label
          )
        )
      )
    )
  );

  parts.push(
    h(
      "div",
      { class: "filter-options" },
      h(
        "label",
        { class: "check-label" },
        h("input", {
          type: "checkbox",
          "data-filter-key": "option:runnable",
          checked: state.runnableOnly,
          onchange: (event) => {
            state.runnableOnly = event.target.checked;
            change("option:runnable");
          },
        }),
        h("span", {}, t("Runnable only"))
      ),
      h(
        "label",
        { class: "check-label" },
        h("input", {
          type: "checkbox",
          "data-filter-key": "option:selected",
          checked: state.showSelectedOnly,
          onchange: (event) => {
            state.showSelectedOnly = event.target.checked;
            change("option:selected");
          },
        }),
        h("span", {}, t("Selected only"))
      )
    )
  );

  host.append(...parts);
}

function createTreeRenderer(host, options) {
  function draw() {
    const previousFocusKey =
      document.activeElement && document.activeElement.dataset
        ? document.activeElement.dataset.focusKey
        : null;
    const flows = options.flows();
    const available =
      typeof options.available === "function" ? options.available() : options.available;
    const busy = typeof options.busy === "function" ? options.busy() : options.busy;
    host.replaceChildren();
    const tree = buildFlowTree(flows);
    if (flows.length === 0) {
      host.append(h("div", { class: "empty" }, t("No Flows match the current filters.")));
      options.onSelectionChanged?.();
      return;
    }

    function appendLeaf(flow, depth, parentPath) {
      const enabled = runnerFlowSelectable(flow, available);
      const focusKey = `flow:${parentPath}:${flow.id}`;
      const checkbox = h("input", {
        type: "checkbox",
        "data-flow-id": flow.id,
        "data-focus-key": focusKey,
        "aria-label": t("Select {id}", { id: flow.id }),
      });
      checkbox.checked = state.selectedFlows.has(flow.id);
      checkbox.disabled = Boolean(busy) || !enabled;
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) state.selectedFlows.add(flow.id);
        else state.selectedFlows.delete(flow.id);
        draw();
      });
      const tags = flow.tags || [];
      const visibleTags = tags.slice(0, 1);
      const hiddenTags = tags.length - visibleTags.length;
      const danger = flowDestructiveActions(flow);
      const meta = h("div", { class: "tree-meta" });
      if (!flow.runnable) meta.append(pill("reusable", "purple"));
      else if (!flowHasProvider(flow)) meta.append(pill("no provider", "yellow"));
      if (visibleTags.length) {
        meta.append(
          h(
            "div",
            { class: "chips" },
            visibleTags.map((tag) => chip(tag)),
            hiddenTags > 0 ? chip(`+${hiddenTags}`) : null
          )
        );
      }
      if (danger.length) meta.append(chipList(danger, "danger"));
      host.append(
        h(
          "div",
          {
            class: `tree-row leaf${flow.id === state.activeFlow ? " active" : ""}`,
            "data-flow-id": flow.id,
            style: `padding-left:${2 + depth * 8}px`,
          },
          h("span", { class: "tree-spacer" }),
          h("label", { class: "tree-check", title: t("Select {id}", { id: flow.id }) }, checkbox),
          h(
            "div",
            { class: "tree-flow" },
            h(
              "a",
              {
                href: "#",
                class: "flow-link flow-title",
                title: flow.id,
                onclick: (event) => {
                  event.preventDefault();
                  options.onSelectFlow(flow.id);
                },
              },
              localizeText(flow.title) || flow.id
            ),
            !localizeText(flow.title) || localizeText(flow.title) === flow.id
              ? h("span", { class: "flow-id" }, flow.id)
              : null
          ),
          meta
        )
      );
    }

    function appendGroup(node, depth) {
      const collapsed = state.collapsedTree.has(node.path);
      const selectable = selectableFlowsInNode(node, available);
      const total = selectable.length;
      const selected = selectable.filter((flow) => state.selectedFlows.has(flow.id)).length;
      const focusKey = `group:${node.path}`;
      const checkbox = h("input", {
        type: "checkbox",
        "data-focus-key": focusKey,
        "aria-label": node.path === "root" ? t("Select all shown Flows") : t("Select group {label}", { label: node.label }),
      });
      checkbox.checked = total > 0 && selected === total;
      checkbox.indeterminate = selected > 0 && selected < total;
      checkbox.disabled = Boolean(busy) || total === 0;
      checkbox.addEventListener("change", () => {
        for (const flow of selectable) {
          if (checkbox.checked) state.selectedFlows.add(flow.id);
          else state.selectedFlows.delete(flow.id);
        }
        draw();
      });
      const hasChildren = node.children.size > 0 || node.flows.length > 0;
      const toggle = hasChildren
        ? h(
            "button",
            {
              type: "button",
              class: "tree-toggle",
              "data-focus-key": `toggle:${node.path}`,
              "aria-label": collapsed ? t("Expand {label}", { label: node.label }) : t("Collapse {label}", { label: node.label }),
              "aria-expanded": collapsed ? "false" : "true",
              onclick: () => {
                if (state.collapsedTree.has(node.path)) state.collapsedTree.delete(node.path);
                else state.collapsedTree.add(node.path);
                draw();
              },
            },
            collapsed ? "▸" : "▾"
          )
        : h("span", { class: "tree-spacer" });
      host.append(
        h(
          "div",
          {
            class: `tree-row group${node.path === "root" ? " root" : ""}`,
            style: `padding-left:${2 + depth * 8}px`,
          },
          toggle,
          h("label", { class: "tree-check", title: t("Select group {label}", { label: node.label }) }, checkbox),
          h("span", { class: "tree-label", title: node.title || node.label }, node.label),
          h("span", { class: "tree-count" }, `${selected}/${total}`)
        )
      );
      if (collapsed || !hasChildren) return;
      const childNodes = [...node.children.values()].sort((a, b) => a.label.localeCompare(b.label));
      for (const flow of [...node.flows].sort((a, b) => a.id.localeCompare(b.id))) {
        appendLeaf(flow, depth + 1, node.path);
      }
      for (const child of childNodes) appendGroup(child, depth + 1);
    }

    appendGroup(tree, 0);
    options.onSelectionChanged?.();
    if (previousFocusKey) {
      const target = Array.from(host.querySelectorAll("[data-focus-key]"))
        .find((element) => element.dataset.focusKey === previousFocusKey);
      if (target) target.focus();
    }
  }
  return { draw };
}

function tableToolbar({ redrawTree, sync, available, busy, showRunButton }) {
  const selectedCount = h("span", { class: "selected-count" });
  const selectAll = h(
    "button",
    {
      type: "button",
      class: "pill",
      onclick: () => {
        const flows = visibleFlows().filter((flow) => runnerFlowSelectable(flow, available()));
        for (const flow of flows) state.selectedFlows.add(flow.id);
        redrawTree();
      },
    },
    t("Select shown")
  );
  const invert = h(
    "button",
    {
      type: "button",
      class: "pill",
      onclick: () => {
        const flows = visibleFlows().filter((flow) => runnerFlowSelectable(flow, available()));
        for (const flow of flows) {
          if (state.selectedFlows.has(flow.id)) state.selectedFlows.delete(flow.id);
          else state.selectedFlows.add(flow.id);
        }
        redrawTree();
      },
    },
    t("Invert shown")
  );
  const clear = h(
    "button",
    {
      type: "button",
      class: "pill",
      onclick: () => {
        state.selectedFlows.clear();
        redrawTree();
      },
    },
    t("Clear")
  );
  const runButton = showRunButton
    ? h(
        "button",
        {
          type: "button",
          class: "pill blue",
          onclick: () => showRunner(true),
        },
        t("Review in Run")
      )
    : null;
  const toolbar = h(
    "div",
    { class: "toolbar tree-toolbar" },
    h("div", { class: "toolbar-left" }, selectAll, invert, clear),
    h("div", { class: "toolbar-left" }, selectedCount, runButton)
  );
  function syncToolbar() {
    const flows = visibleFlows();
    const selected = selectedRunnerFlows();
    selectedCount.textContent = t("{selected} selected · {shown} of {total} shown", {
      selected: selected.length,
      shown: flows.length,
      total: state.flows.length,
    });
    const disabled = Boolean(busy()) || !available();
    selectAll.disabled = disabled;
    invert.disabled = disabled;
    clear.disabled = disabled || state.selectedFlows.size === 0;
    if (runButton) runButton.disabled = disabled || selected.length === 0;
  }
  return { toolbar, syncToolbar };
}

function loadFlowDetail(flowId) {
  if (state.flowDetails.has(flowId)) return Promise.resolve(state.flowDetails.get(flowId));
  if (state.flowPromises.has(flowId)) return state.flowPromises.get(flowId);
  const promise = api(`/api/flows/${encodeURIComponent(flowId)}`).then(
    (detail) => {
      state.flowDetails.set(flowId, detail);
      state.flowPromises.delete(flowId);
      return detail;
    },
    (error) => {
      state.flowPromises.delete(flowId);
      throw error;
    }
  );
  state.flowPromises.set(flowId, promise);
  return promise;
}

function selectFlow(flowId) {
  state.activeFlow = flowId;
  state.activeRun = null;
  if (state.view !== "explore") {
    showExplore();
    return;
  }
  if (typeof state.exploreTreeDraw === "function") state.exploreTreeDraw();
  if (typeof state.exploreSyncControls === "function") state.exploreSyncControls();
  renderPreviewPane();
}

function showExplore() {
  state.activeRun = null;
  setNav("explore");
  const root = viewRoot();
  root.replaceChildren();
  if (!state.overview) {
    root.append(h("div", { class: "loading" }, t("Loading the workspace…")));
    return;
  }
  const overview = state.overview;
  const collections = state.collections;
  const tagCount = flowTagCounts().length;
  root.append(
    pageHead(
      t("Explore flows"),
      t("See how many Flows exist, group them by namespace, tag or test plan, then preview a Flow's design."),
      h("button", { class: "pill blue", type: "button", onclick: refreshExplore }, t("Refresh"))
    )
  );
  const planText = t(collections.length === 1 ? "1 test plan" : "{count} test plans", { count: collections.length });
  root.append(
    h(
      "div",
      { class: "stat-grid" },
      stat(
        "Flows",
        overview.flows.total,
        t("{runnable} runnable · {reusable} reusable", {
          runnable: overview.flows.runnable,
          reusable: overview.flows.reusable,
        })
      ),
      stat("Test plans", collections.length, planText),
      stat("Tags", tagCount, "available as tree groups and filters"),
      stat("Runs", overview.runs.total, statusSummary(overview.runs.by_status))
    )
  );

  const searchInput = h("input", {
    type: "search",
    id: "explore-search",
    "data-flow-search": true,
    placeholder: t("Filter by id, title, tag or path"),
    autocomplete: "off",
    spellcheck: "false",
    "aria-label": t("Filter flows"),
  });
  searchInput.value = state.filter;
  const searchBox = h(
    "div",
    { class: "search-box" },
    searchInput,
    h("kbd", { "aria-hidden": "true" }, "/")
  );
  const filtersHost = h("div", { class: "filter-panel" });
  const treeHost = h("div", { id: "explore-tree", class: "flow-tree" });
  const treeScroll = h("div", { class: "tree-scroll" }, treeHost);
  const available = () => (state.executions ? Boolean(state.executions.available) : true);
  const busy = () => Boolean(state.executions && state.executions.active);
  const toolbar = tableToolbar({
    redrawTree: () => tree.draw(),
    sync: () => syncControls(),
    available,
    busy,
    showRunButton: true,
  });
  const treePane = h(
    "section",
    { class: "panel tree-pane" },
    h(
      "div",
      { class: "panel-head" },
      h("h2", {}, t("Flow tree")),
      h("span", { class: "hint" }, t("Group by namespace, tag or collection"))
    ),
    h("div", { class: "panel-body" }, searchBox, filtersHost, toolbar.toolbar, treeScroll)
  );
  const previewHost = h("div", { id: "flow-preview", class: "preview-pane" });
  root.append(h("div", { class: "explore-layout" }, treePane, previewHost));
  appendCoverageDetails(root, overview);

  const tree = createTreeRenderer(treeHost, {
    flows: () => visibleFlows(),
    available,
    busy,
    onSelectFlow: selectFlow,
    onSelectionChanged: () => syncControls(),
  });
  function drawFilters() {
    renderFilterPanel(filtersHost, (focusKey) => {
      drawFilters();
      tree.draw();
      focusDataKey(focusKey);
    });
  }
  function syncControls() {
    toolbar.syncToolbar();
    if (state.activeFlow) {
      const previewCheck = $("#preview-select-flow");
      if (previewCheck) {
        previewCheck.checked = state.selectedFlows.has(state.activeFlow);
        previewCheck.disabled =
          Boolean(busy()) ||
          !(available()) ||
          !runnerFlowSelectable(flowById(state.activeFlow) || {}, available());
      }
      const runButton = $("#preview-run-flow");
      if (runButton) {
        runButton.disabled = Boolean(busy()) || !(available());
      }
    }
  }
  function applyFilters() {
    drawFilters();
    tree.draw();
  }
  state.exploreTreeDraw = () => tree.draw();
  state.exploreSyncControls = syncControls;
  state.onFilterChanged = () => {
    searchInput.value = state.filter;
    tree.draw();
  };
  searchInput.addEventListener("input", () => {
    state.filter = searchInput.value;
    tree.draw();
  });
  drawFilters();
  tree.draw();
  syncControls();
  renderPreviewPane();
}

function renderPreviewPane() {
  const host = $("#flow-preview");
  if (!host) return;
  if (!state.activeFlow) {
    host.replaceChildren(
      h(
        "section",
        { class: "panel preview-empty" },
        h("strong", {}, t("Select a Flow to preview")),
        h("span", {}, t("Its graph, steps, tags and collection membership will appear here."))
      )
    );
    return;
  }
  const flowId = state.activeFlow;
  const detail = state.flowDetails.get(flowId);
  if (!detail) {
    host.replaceChildren(
      h(
        "section",
        { class: "panel preview-empty" },
        h("strong", {}, t("Loading Flow preview…")),
        h("span", { class: "mono" }, flowId)
      )
    );
    loadFlowDetail(flowId)
      .then(() => {
        if (state.view === "explore" && state.activeFlow === flowId) renderPreviewPane();
      })
      .catch((error) => {
        if (state.view !== "explore" || state.activeFlow !== flowId) return;
        host.replaceChildren(h("div", { class: "error-box" }, String(error && error.message ? error.message : error)));
      });
    return;
  }
  renderFlowPreview(host, detail);
}

function renderFlowPreview(host, detail) {
  const flow = detail.flow;
  const inventory = detail.inventory;
  const run = flow.run || {};
  const graph = detail.graph;
  const collections = state.collectionsIndex.byFlow.get(flow.id) || [];
  const destructive = flowDestructiveActions(flow);
  const contexts = inventory.contexts || [];
  const canRun = inventory.runnable && flowHasProvider(inventory);
  const quickCheckbox = h("input", {
    type: "checkbox",
    id: "preview-select-flow",
    checked: state.selectedFlows.has(flow.id),
  });
  quickCheckbox.disabled =
    !canRun ||
    Boolean(state.executions && state.executions.active) ||
    (state.executions ? !state.executions.available : false);
  quickCheckbox.addEventListener("change", () => {
    if (quickCheckbox.checked) state.selectedFlows.add(flow.id);
    else state.selectedFlows.delete(flow.id);
    if (typeof state.exploreTreeDraw === "function") state.exploreTreeDraw();
    if (typeof state.exploreSyncControls === "function") state.exploreSyncControls();
  });
  const runButton = h(
    "button",
    {
      type: "button",
      class: "pill blue big",
      id: "preview-run-flow",
      onclick: () => startFlow(flow.id),
      disabled:
        !canRun ||
        Boolean(state.executions && state.executions.active) ||
        (state.executions ? !state.executions.available : false),
    },
    t("Run this Flow")
  );
  const badges = h(
    "div",
    { class: "preview-badges" },
    pill(inventory.runnable ? "runnable" : "reusable", inventory.runnable ? "green" : "purple"),
    run.provider ? pill(t("provider {name}", { name: run.provider }), "blue") : null,
    ...contexts.map((context) =>
      pill(t("context {name} · {provider}", {
        name: context.name,
        provider: context.provider || "—",
      }), "blue")
    ),
    flow.suite ? pill(t("suite {name}", { name: flow.suite }), "mono") : null,
    ...(inventory.tags || []).map((tag) => pill(tag, "mono")),
    ...(collections.length
      ? collections.map((collection) =>
          pill(`${t(collection.kind === "matrix" ? "Matrix" : "Suite")} · ${collection.id}`, "mono")
        )
      : [pill(t("unclassified"), "mono")]),
    ...(destructive.length ? [pill(t("destructive: {list}", { list: destructive.join(", ") }), "red")] : [])
  );
  const hero = h(
    "section",
    { class: "panel preview-hero" },
    h(
      "div",
      { class: "preview-title-row" },
      h("div", {}, h("h2", {}, localizeText(flow.title) || flow.id), h("div", { class: "id" }, flow.id)),
      h(
        "div",
        { class: "preview-actions" },
        canRun ? runButton : null,
        canRun
          ? h("label", { class: "check-label" }, quickCheckbox, h("span", {}, t("Selected for batch")))
          : null
      )
    ),
    localizeText(flow.description) ? h("p", { class: "preview-desc" }, localizeText(flow.description)) : null,
    badges
  );
  const stats = h(
    "div",
    { class: "stat-grid" },
    stat("Steps", graph.nodes.length - 1, t("{count} Actions", { count: (graph.actions || []).length })),
    stat("Actions", (inventory.actions || []).length, (inventory.actions || []).join(", ") || t("none")),
    stat("Calls", (inventory.calls || []).length, (inventory.calls || []).join(", ") || t("none")),
    stat("Covers", (inventory.covers || []).length, (inventory.covers || []).join(", ") || t("none"))
  );
  const graphPanel = panel(
    "Flow graph",
    t("{count} step node(s) · top to bottom execution", { count: graph.nodes.length - 1 }),
    graphView(graph)
  );
  const stepsPanel = panel("Steps", "execution order", stepList(graph), true);
  const detailsPanel = panel(
    "Details",
    null,
    kv([
      [t("Flow id"), h("span", { class: "mono" }, flow.id)],
      [t("Path"), h("span", { class: "mono" }, detail.path)],
      [t("Provider"), run.provider || "—"],
      contexts.length
        ? [t("Contexts"), chipList(contexts.map((context) => `${context.name} · ${context.provider || "—"}`), "mono")]
        : null,
      [t("Suite"), inventory.suite || "—"],
      [t("Tags"), chipList(inventory.tags || [])],
      [
        t("Collections"),
        collections.length
          ? chipList(
              collections.map(
                (collection) => `${t(collection.kind === "matrix" ? "Matrix" : "Suite")} · ${collection.id}`
              )
            )
          : chip(t("none"), "blank"),
      ],
      [t("Requirements"), chipList(inventory.requirements || [])],
      [t("Covers"), chipList(inventory.covers || [])],
      [t("Danger closure"), chipList(inventory.danger || [], "danger")],
    ])
  );
  const raw = h("details", { class: "raw" }, h("summary", {}, t("Flow document")));
  raw.append(h("pre", { class: "json" }, JSON.stringify(flow, null, 2)));
  host.replaceChildren(
    hero,
    stats,
    graphPanel,
    h("div", { class: "preview-columns" }, stepsPanel, detailsPanel),
    h("section", { class: "panel" }, raw)
  );
}

function summarizeArgValue(value) {
  if (Array.isArray(value)) {
    if (value.length === 0) return "[]";
    const simple = value.every((item) => ["string", "number", "boolean"].includes(typeof item));
    if (simple && value.length <= 3) return `[${value.map(String).join(", ")}]`;
    return t("[{count} items]", { count: value.length });
  }
  if (value && typeof value === "object") {
    const keys = Object.keys(value);
    const json = JSON.stringify(value);
    if (keys.length <= 2 && json.length <= 28) return json;
    return `{${t("{count} keys", { count: keys.length })}}`;
  }
  if (typeof value === "string") return value.length > 24 ? `${value.slice(0, 22)}…` : value;
  return String(value);
}

function argsSignature(args) {
  if (!args || typeof args !== "object") return "";
  const entries = Object.entries(args);
  if (!entries.length) return "";
  const parts = entries.slice(0, 3).map(([key, value]) => `${key}=${summarizeArgValue(value)}`);
  if (entries.length > 3) parts.push(t("+{count} more", { count: entries.length - 3 }));
  return parts.join(", ");
}

function nodeCallText(node) {
  if (node.id === "$") return node.flow ? t("flow {id}", { id: node.flow }) : "flow";
  if (node.action) {
    const summary = argsSignature(node.args);
    return `${node.action}(${summary})`;
  }
  if (node.flow) {
    return node.kind === "call_flow"
      ? t("call_flow {id}", { id: node.flow })
      : t("flow {id}", { id: node.flow });
  }
  return t(node.kind);
}

function nodeHeadline(node) {
  if (node.id === "$") return t("Flow start");
  if (localizeText(node.description)) return localizeText(node.description);
  if (node.assert_message) return node.assert_message;
  if (node.action) return node.action;
  if (node.flow) {
    return node.kind === "call_flow"
      ? t("Call flow {id}", { id: node.flow })
      : t("Flow {id}", { id: node.flow });
  }
  return t(node.kind);
}

function nodePointerText(node) {
  if (node.id === "$") return t("entry point");
  const context = node.context ? ` · ${t("context {name}", { name: node.context })}` : "";
  return `${node.id}${node.bind ? ` · ${t("bind {name}", { name: node.bind })}` : ""}${context}`;
}

function graphView(graph) {
  const nodeIds = new Set(graph.nodes.map((node) => node.id));
  const depth = new Map([["$", 0]]);
  for (let pass = 0; pass < graph.nodes.length + 1; pass += 1) {
    let changed = false;
    for (const edge of graph.edges) {
      if (!depth.has(edge.from) || !nodeIds.has(edge.to)) continue;
      const next = depth.get(edge.from) + 1;
      if ((depth.get(edge.to) ?? -1) < next && next <= graph.nodes.length) {
        depth.set(edge.to, next);
        changed = true;
      }
    }
    if (!changed) break;
  }
  for (const node of graph.nodes) if (!depth.has(node.id)) depth.set(node.id, 0);

  const groups = new Map();
  for (const node of graph.nodes) {
    const level = depth.get(node.id);
    if (!groups.has(level)) groups.set(level, []);
    groups.get(level).push(node);
  }
  const nodeWidth = 372;
  const nodeHeight = 60;
  const gapX = 26;
  const gapY = 24;
  const pad = 22;
  let maxCols = 1;
  let maxLevel = 0;
  for (const [level, nodes] of groups) {
    maxCols = Math.max(maxCols, nodes.length);
    maxLevel = Math.max(maxLevel, level);
  }
  const width = Math.max(320, pad * 2 + maxCols * (nodeWidth + gapX) - gapX);
  const height = Math.max(104, pad * 2 + (maxLevel + 1) * (nodeHeight + gapY) - gapY);
  const positions = new Map();
  for (const [level, nodes] of groups) {
    const rowWidth = nodes.length * (nodeWidth + gapX) - gapX;
    const startX = (width - rowWidth) / 2;
    nodes.forEach((node, index) => {
      positions.set(node.id, {
        x: startX + index * (nodeWidth + gapX),
        y: pad + level * (nodeHeight + gapY),
      });
    });
  }
  const picture = svg("svg", {
    width,
    height,
    viewBox: `0 0 ${width} ${height}`,
    role: "img",
    "aria-label": t("Flow graph"),
  });
  const arrowDefs = svg(
    "defs",
    {},
    ["next", "call_flow", "finally", "branch"].map((kind) => {
      const id = kind === "next" ? "graph-arrow" : `graph-arrow-${kind}`;
      const cls = kind === "next" ? "graph-arrow" : `graph-arrow ${kind}`;
      return svg(
        "marker",
        {
          id,
          viewBox: "0 0 10 10",
          refX: 8,
          refY: 5,
          markerWidth: 7,
          markerHeight: 7,
          orient: "auto-start-reverse",
        },
        svg("path", { class: cls, d: "M 0 1 L 9 5 L 0 9 Z" })
      );
    })
  );
  picture.append(arrowDefs);

  for (const edge of graph.edges) {
    const from = positions.get(edge.from);
    const to = positions.get(edge.to);
    if (!from || !to || edge.from === edge.to) continue;
    let d;
    if (to.y > from.y) {
      const x1 = from.x + nodeWidth / 2;
      const y1 = from.y + nodeHeight;
      const x2 = to.x + nodeWidth / 2;
      const y2 = to.y - 3;
      const bend = Math.max(18, (y2 - y1) / 2);
      d = `M ${x1} ${y1} C ${x1} ${y1 + bend}, ${x2} ${y2 - bend}, ${x2} ${y2}`;
    } else {
      const x1 = from.x + nodeWidth / 2;
      const y1 = from.y + nodeHeight / 2;
      const x2 = to.x + nodeWidth / 2;
      const y2 = to.y + nodeHeight / 2;
      d = `M ${x1} ${y1} C ${x1 + 42} ${y1}, ${x2 - 42} ${y2}, ${x2} ${y2}`;
    }
    const kind = edge.kind || "next";
    const marker = kind === "next" ? "graph-arrow" : `graph-arrow-${kind}`;
    picture.append(
      svg("path", {
        class: `graph-edge ${kind}`,
        d,
        "marker-end": `url(#${marker})`,
      })
    );
  }

  for (const node of graph.nodes) {
    const position = positions.get(node.id);
    const headline = nodeHeadline(node);
    const call = nodeCallText(node);
    const pointer = nodePointerText(node);
    const args = argsSignature(node.args);
    const title = [
      node.id,
      node.kind,
      localizeText(node.description),
      node.assert_message,
      node.action ? `${node.action}(${args})` : null,
      node.flow ? t("flow {id}", { id: node.flow }) : null,
      node.context ? t("context {name}", { name: node.context }) : null,
      node.bind ? t("bind {name}", { name: node.bind }) : null,
    ]
      .filter(Boolean)
      .join("\n");
    picture.append(
      svg(
        "g",
        { class: `graph-node ${node.kind}` },
        svg("title", {}, title),
        svg("rect", { x: position.x, y: position.y, width: nodeWidth, height: nodeHeight, rx: 8 }),
        svg("text", { class: "label", x: position.x + 12, y: position.y + 18 }, truncate(headline, 56)),
        svg("text", { class: "call", x: position.x + 12, y: position.y + 34 }, truncate(call, 56)),
        svg("text", { class: "kind", x: position.x + 12, y: position.y + 49 }, truncate(pointer, 58))
      )
    );
  }
  return h("div", { class: "graph-wrap" }, picture);
}

function stepList(graph) {
  const list = h("div", { class: "step-list" });
  for (const node of graph.nodes) {
    if (node.id === "$") continue;
    const indent = Math.max(0, node.id.split("/").length - 2);
    const meta = h("div", { class: "step-meta" });
    if (node.context) meta.append(pill(t("context {name}", { name: node.context }), "blue"));
    if (node.danger && node.danger !== "none") meta.append(pill(node.danger, "red"));
    for (const effect of node.effects || []) meta.append(pill(effect, "mono"));
    const args = argsSignature(node.args);
    list.append(
      h(
        "div",
        { class: "step-row" },
        h(
          "div",
          { class: "step-main", style: `padding-left:${indent * 12}px` },
          h("span", { class: "step-kind" }, t(node.kind)),
          h("span", { class: "step-name" }, node.action || node.flow || node.id),
          localizeText(node.description) || node.assert_message
            ? h("span", { class: "step-desc" }, localizeText(node.description) || node.assert_message)
            : null,
          args ? h("span", { class: "step-args" }, args) : null
        ),
        meta
      )
    );
  }
  return list;
}

function collectGaps(overview) {
  const gaps = [];
  if (overview.flows.unreachable.length) gaps.push(["Unreachable Flows", overview.flows.unreachable, ""]);
  if (overview.flows.duplicates.length) gaps.push(["Duplicate ids", overview.flows.duplicates, ""]);
  if (overview.flows.cycles.length) gaps.push(["Cycles", overview.flows.cycles, "danger"]);
  if (overview.actions.required_uncovered.length) {
    gaps.push(["Required, uncovered Actions", overview.actions.required_uncovered, "action"]);
  }
  if ((overview.actions.expired_waivers || []).length) {
    gaps.push([
      "Expired coverage waivers",
      overview.actions.expired_waivers.map((item) => `${item.action} (${item.expires})`),
      "danger",
    ]);
  }
  if ((overview.actions.unmatched_required || []).length) {
    gaps.push(["Required patterns matching no Action", overview.actions.unmatched_required, "danger"]);
  }
  return gaps;
}

function appendCoverageDetails(root, overview) {
  const gaps = collectGaps(overview);
  const body = gaps.length
    ? h(
        "div",
        { class: "kv" },
        ...gaps.flatMap(([label, values, className]) => [
          h("dt", {}, t(label)),
          h("dd", {}, chipList(values, className)),
        ])
      )
    : h("div", { class: "empty" }, t("No coverage or declaration gaps detected."));
  const details = h(
    "details",
    { class: "panel coverage-details" },
    h(
      "summary",
      {},
      gaps.length
        ? t("Coverage and declaration checks · {count} item(s) need attention", { count: gaps.length })
        : t("Coverage and declaration checks · all clear")
    ),
    h("div", { class: "panel-body" }, body)
  );
  root.append(details);
}

async function refreshExplore() {
  try {
    await loadAllData();
    renderWorkspace();
    if (state.view === "explore") showExplore();
  } catch (error) {
    toast(String(error && error.message ? error.message : error), "error");
  }
}

function showRunner(resetCompleted) {
  stopExecutionPolling();
  if (resetCompleted) {
    state.completedExecution = null;
  }
  state.activeFlow = null;
  state.activeRun = null;
  setNav("run");
  const root = viewRoot();
  root.replaceChildren(h("div", { class: "loading" }, t("Loading executions…")));
  api("/api/executions")
    .then((data) => {
      if (state.view !== "run") return;
      state.executions = data;
      if (data.active) {
        state.activeExecution = data.active;
        state.completedExecution = null;
      } else if (!state.completedExecution) {
        state.activeExecution = null;
      }
      renderRunnerView();
      if (data.active) startExecutionPolling();
    })
    .catch(renderError);
}

function renderRunnerView() {
  const root = viewRoot();
  root.replaceChildren();
  const data = state.executions || {
    available: false,
    active: null,
    recent: [],
    reason: "unavailable",
  };
  const active = data.active || state.activeExecution;
  if (active) {
    renderLiveView(root, active, data);
    return;
  }
  if (state.completedExecution) {
    renderCompletedView(root, state.completedExecution, data);
    return;
  }
  renderRunSelectionView(root, data);
}

function renderRunSelectionView(root, data) {
  const available = Boolean(data.available);
  const searchInput = h("input", {
    type: "search",
    id: "run-search",
    "data-flow-search": true,
    placeholder: t("Filter by id, title, tag or path"),
    autocomplete: "off",
    spellcheck: "false",
    "aria-label": t("Filter flows for the batch"),
  });
  searchInput.value = state.filter;
  const searchBox = h(
    "div",
    { class: "search-box" },
    searchInput,
    h("kbd", { "aria-hidden": "true" }, "/")
  );
  const filtersHost = h("div", { class: "filter-panel" });
  const treeHost = h("div", { id: "runner-tree", class: "flow-tree" });
  const treeScroll = h("div", { class: "tree-scroll" }, treeHost);
  const isAvailable = () => available;
  const isBusy = () => !available;
  const toolbar = tableToolbar({
    redrawTree: () => tree.draw(),
    sync: () => syncSelection(),
    available: isAvailable,
    busy: isBusy,
    showRunButton: false,
  });
  const treePane = h(
    "section",
    { class: "panel tree-pane" },
    h(
      "div",
      { class: "panel-head" },
      h("h2", {}, t("Select Flows")),
      h("span", { class: "hint" }, t("Group, filter, then check the runnable leaves"))
    ),
    h("div", { class: "panel-body" }, searchBox, filtersHost, toolbar.toolbar, treeScroll)
  );

  const queueHost = h("div", { class: "queue-list" });
  const approvalInput = h("input", { id: "runner-approve", type: "checkbox" });
  const approvalLabel = h("span", {});
  const approvalWrap = h("div", { class: "approval-row", hidden: true }, h("label", { class: "check-label" }, approvalInput, approvalLabel));
  approvalInput.addEventListener("change", () => {
    state.approveDestructive = approvalInput.checked;
  });
  const startButton = h(
    "button",
    { type: "button", class: "pill blue big", id: "start-batch", onclick: startSelectedExecution },
    t("Start batch")
  );
  const summary = h(
    "section",
    { class: "panel run-summary" },
    h("div", { class: "panel-head" }, h("h2", {}, t("Batch queue")), h("span", { class: "hint" }, t("serial · one Flow at a time"))),
    h(
      "div",
      { class: "panel-body" },
      queueHost,
      approvalWrap,
      h("div", { class: "run-start-row" }, startButton, h("span", { class: "muted" }, t("Approved destructive Actions apply to this batch only.")))
    )
  );
  const layout = h("div", { class: "run-layout" }, treePane, summary);

  root.append(
    pageHead(
      t("Run a batch"),
      t("Select runnable Flows here; the queue runs them one at a time through the flowwright CLI."),
      pill(t(available ? "execution ready" : "execution unavailable"), available ? "green" : "yellow"),
      h("button", { class: "pill", type: "button", onclick: () => showHistory("runs") }, t("Open history"))
    )
  );
  if (!available) {
    root.append(
      h("div", { class: "error-box" }, t("Execution unavailable: {reason}", { reason: t(data.reason || "unknown reason") }))
    );
  }
  root.append(layout);

  const tree = createTreeRenderer(treeHost, {
    flows: () => visibleFlows(),
    available: isAvailable,
    busy: isBusy,
    onSelectFlow: selectFlow,
    onSelectionChanged: () => syncSelection(),
  });
  function drawFilters() {
    renderFilterPanel(filtersHost, (focusKey) => {
      drawFilters();
      tree.draw();
      focusDataKey(focusKey);
    });
  }
  function syncSelection() {
    toolbar.syncToolbar();
    const selected = selectedRunnerFlows();
    queueHost.replaceChildren();
    if (selected.length === 0) {
      queueHost.append(h("div", { class: "queue-empty" }, t("No Flows selected yet. Check leaves in the tree to build the batch.")));
    } else {
      selected.forEach((flow, index) => {
        queueHost.append(
          h(
            "div",
            { class: "queue-item" },
            h("span", { class: "order" }, String(index + 1).padStart(2, "0")),
            h(
              "div",
              { class: "body" },
              h(
                "a",
                {
                  href: "#",
                  class: "flow-link title",
                  onclick: (event) => {
                    event.preventDefault();
                    selectFlow(flow.id);
                  },
                },
                localizeText(flow.title) || flow.id
              ),
              h("span", { class: "id" }, flow.id)
            ),
            h(
              "button",
              {
                type: "button",
                class: "pill red",
                "aria-label": t("Remove {id} from the batch", { id: flow.id }),
                onclick: () => {
                  state.selectedFlows.delete(flow.id);
                  tree.draw();
                },
              },
              t("Remove")
            )
          )
        );
      });
    }
    const destructive = selectedDestructiveActions();
    if (destructive.length === 0) state.approveDestructive = false;
    approvalWrap.hidden = destructive.length === 0;
    approvalInput.checked = destructive.length > 0 && state.approveDestructive;
    approvalInput.disabled = !available;
    approvalLabel.textContent = t("Approve destructive Actions: {list}", { list: destructive.join(", ") });
    startButton.disabled = !available || selected.length === 0;
    startButton.textContent = selected.length ? t("Start batch ({count})", { count: selected.length }) : t("Start batch");
  }
  state.onFilterChanged = () => {
    searchInput.value = state.filter;
    tree.draw();
  };
  searchInput.addEventListener("input", () => {
    state.filter = searchInput.value;
    tree.draw();
  });
  drawFilters();
  tree.draw();
  syncSelection();
}

function liveStepBlock(current, progress, extraActive) {
  const elapsed = Number(current.elapsed_s || 0);
  const long = elapsed >= 8.0;
  const event = progress && progress.last_event;
  const eventText = event
    ? [
        event.kind,
        event.context ? t("context {name}", { name: event.context }) : null,
        event.action,
        event.status ? t(event.status) : null,
      ].filter(Boolean).join(" ")
    : null;
  const note = long
    ? t("This step has been active for {elapsed} — it may be waiting or stuck.", { elapsed: formatElapsed(elapsed) })
    : eventText
      ? t("Last event: {event}", { event: eventText })
      : t("Waiting for the step to finish");
  const others = extraActive || [];
  return h(
    "div",
    { class: `live-step${long ? " long" : ""}` },
    h(
      "div",
      { class: "step-line" },
      h("span", { class: "step-pointer" }, current.pointer || "—"),
      current.context ? pill(t("context {name}", { name: current.context }), "blue") : null,
      current.action ? h("span", { class: "step-action" }, current.action) : null,
      h("span", { class: "step-time" }, t("running {elapsed}", { elapsed: formatElapsed(elapsed) }))
    ),
    h("div", { class: "step-note" }, note),
    others.length
      ? h(
          "div",
          { class: "step-parallel" },
          h("span", { class: "muted" }, t("{count} other active step(s):", { count: others.length })),
          others.map((entry) =>
            h(
              "span",
              { class: "step-parallel-item" },
              h("span", { class: "step-pointer" }, entry.pointer || "—"),
              entry.context ? pill(t("context {name}", { name: entry.context }), "blue") : null,
              entry.action ? h("span", { class: "step-action" }, entry.action) : null,
              h("span", { class: "step-time" }, formatElapsed(entry.elapsed_s || 0))
            )
          )
        )
      : null
  );
}

function renderLiveView(root, job, data) {
  const totals = job.totals || {};
  const total = (job.flows || []).length;
  const finished =
    (totals.passed || 0) +
    (totals.failed || 0) +
    (totals.error || 0) +
    (totals.cancelled || 0);
  const failed = (totals.failed || 0) + (totals.error || 0);
  const percent = total ? Math.round((finished / total) * 100) : 0;
  const stopButton = h(
    "button",
    { type: "button", class: "pill red big", onclick: cancelExecution },
    t("Stop batch")
  );
  root.append(
    pageHead(
      t("Live execution"),
      t("Batch {id} · serial queue through the flowwright CLI", { id: job.id }),
      statusPill(job.status),
      pill(t("{finished}/{total} finished", { finished, total }), "mono"),
      pill(durationText(job.duration_s), "mono"),
      failed ? pill(t("{count} failed", { count: failed }), "red") : null,
      (totals.cancelled || 0) ? pill(t("{count} cancelled", { count: totals.cancelled }), "purple") : null,
      stopButton
    )
  );
  const progressPanel = h(
    "section",
    { class: "panel" },
    h(
      "div",
      { class: "panel-body live-summary" },
      h(
        "div",
        { class: "progress-caption" },
        h("span", {}, t("{finished} of {total} Flows finished", { finished, total })),
        h("span", { class: "mono" }, `${percent}% · ${durationText(job.duration_s)}`)
      ),
      h(
        "div",
        {
          class: "progress-track",
          role: "progressbar",
          "aria-label": t("Batch progress"),
          "aria-valuemin": "0",
          "aria-valuemax": String(total || 1),
          "aria-valuenow": String(finished),
        },
        h("div", { class: `progress-fill${job.status === "cancelled" ? " failed" : ""}`, style: `width:${percent}%` })
      )
    )
  );
  root.append(progressPanel);

  const items = job.items || [];
  const activeItem = items.find((item) => item.status === "running");
  const activeCard = h("section", { class: "panel live-active" });
  if (activeItem) {
    const progress = activeItem.progress;
    const current = progress && progress.current;
    activeCard.append(
      h("div", { class: "label" }, t("Currently running")),
      h(
        "div",
        { class: "flow-line" },
        h("span", { class: "flow-title" }, flowTitle(activeItem.flow_id)),
        h("span", { class: "mono muted" }, activeItem.flow_id),
        statusPill("running")
      ),
      current
        ? liveStepBlock(
            current,
            progress,
            (progress.active || []).filter((entry) => entry.pointer !== current.pointer)
          )
        : h(
            "div",
            { class: "detail muted" },
            progress ? t("Phase: {phase}…", { phase: t(progress.phase) }) : t("Starting the Flow process…")
          ),
      h(
        "div",
        { class: "detail muted" },
        progress
          ? t("Phase: {phase} · {finished} step(s) finished · {started} started", {
              phase: t(progress.phase || "starting"),
              finished: progress.steps_finished || 0,
              started: progress.steps_started || 0,
            })
          : t("Waiting for the first progress event.")
      )
    );
  } else {
    activeCard.append(h("div", { class: "label" }, t("Current Flow")), h("div", { class: "muted" }, t("No Flow is active right now.")));
  }
  root.append(activeCard);

  const itemsHost = h("div", { class: "live-items" });
  items.forEach((item, index) => {
    const right = h(
      "div",
      { class: "right" },
      statusPill(item.status),
      h("span", { class: "mono faint" }, durationText(item.duration_s)),
      item.run_name
        ? h("button", { type: "button", class: "pill blue", onclick: () => showRun(item.run_name) }, t("View run"))
        : null
    );
    const row = h(
      "div",
      { class: `live-item${item.status === "running" ? " running" : ""}` },
      h(
        "div",
        { class: "live-item-head" },
        h("span", { class: "order" }, String(index + 1).padStart(2, "0")),
        h(
          "a",
          {
            href: "#",
            class: "flow-link flow-title",
            onclick: (event) => {
              event.preventDefault();
              selectFlow(item.flow_id);
            },
          },
          flowTitle(item.flow_id)
        ),
        h("span", { class: "flow-id" }, item.flow_id),
        right
      )
    );
    if (item.status === "running") {
      if (item.progress && item.progress.current) {
        row.append(liveStepBlock(item.progress.current, item.progress));
      } else {
        row.append(
          h(
            "div",
            { class: "detail muted" },
            item.progress ? t("Phase: {phase}…", { phase: t(item.progress.phase) }) : t("Starting…")
          )
        );
      }
    } else if (item.status === "pending") {
      row.append(h("div", { class: "detail muted" }, t("Queued — waiting for earlier Flows in the batch.")));
    }
    if (item.error) row.append(h("div", { class: "detail", style: "color: var(--red)" }, item.error));
    itemsHost.append(row);
  });
  const itemsPanel = h(
    "section",
    { class: "panel" },
    h("div", { class: "panel-head" }, h("h2", {}, t("Batch items")), h("span", { class: "hint" }, t("{count} Flow(s) · live state every 0.4s", { count: items.length }))),
    itemsHost
  );
  root.append(itemsPanel);
}

function renderCompletedView(root, job, data) {
  const totals = job.totals || {};
  const total = (job.flows || []).length;
  const finished =
    (totals.passed || 0) +
    (totals.failed || 0) +
    (totals.error || 0) +
    (totals.cancelled || 0);
  const failed = (totals.failed || 0) + (totals.error || 0);
  const cancelled = job.status === "cancelled";
  root.append(
    pageHead(
      t(cancelled ? "Batch cancelled" : "Batch finished"),
      t("Batch {id} · serial queue through the flowwright CLI", { id: job.id }),
      statusPill(job.status),
      pill(t("{finished}/{total} finished", { finished, total }), "mono"),
      pill(durationText(job.duration_s), "mono"),
      (totals.failed || 0) ? pill(t("{count} failed", { count: totals.failed }), "red") : null,
      (totals.error || 0) ? pill(t("{count} error", { count: totals.error }), "yellow") : null
    )
  );
  root.append(
    h(
      "div",
      { class: "completed-actions" },
      h(
        "button",
        {
          type: "button",
          class: "pill blue big",
          onclick: () => {
            state.completedExecution = null;
            renderRunnerView();
          },
        },
        t("Start another batch")
      ),
      h("button", { type: "button", class: "pill big", onclick: () => showHistory("runs") }, t("Open run history"))
    )
  );
  const percent = total ? Math.round((finished / total) * 100) : 0;
  root.append(
    h(
      "section",
      { class: "panel" },
      h(
        "div",
        { class: "panel-body live-summary" },
        h(
          "div",
          { class: "progress-caption" },
          h(
            "span",
            {},
            failed
              ? t("{finished} of {total} Flows finished · {failed} need attention", { finished, total, failed })
              : t("{finished} of {total} Flows finished", { finished, total })
          ),
          h("span", { class: "mono" }, `${percent}%`)
        ),
        h(
          "div",
          { class: "progress-track", role: "progressbar", "aria-label": t("Batch result"), "aria-valuemin": "0", "aria-valuemax": String(total || 1), "aria-valuenow": String(finished) },
          h("div", { class: `progress-fill${cancelled ? " failed" : failed ? " failed" : " done"}`, style: `width:${percent}%` })
        ),
        (job.approvals || []).length
          ? h("div", { class: "muted" }, t("Approved destructive Actions: {list}", { list: job.approvals.join(", ") }))
          : h("div", { class: "muted" }, t("No destructive Actions were approved for this batch."))
      )
    )
  );
  const body = h("tbody");
  (job.items || []).forEach((item, index) => {
    body.append(
      h(
        "tr",
        {},
        h("td", { class: "num" }, index + 1),
        h(
          "td",
          {},
          h(
            "a",
            {
              href: "#",
              class: "flow-link",
              onclick: (event) => {
                event.preventDefault();
                selectFlow(item.flow_id);
              },
            },
            flowTitle(item.flow_id)
          ),
          h("div", { class: "mono faint" }, item.flow_id)
        ),
        h("td", {}, statusPill(item.status)),
        h("td", { class: "num" }, item.exit_code ?? "—"),
        h("td", { class: "num" }, durationText(item.duration_s)),
        h("td", {}, item.run_name ? h("button", { type: "button", class: "pill blue", onclick: () => showRun(item.run_name) }, t("View run")) : "—"),
        h("td", {}, item.error ? h("span", { class: "muted" }, item.error) : "—")
      )
    );
  });
  root.append(
    panel(
      "Results",
      t("{count} Flow(s)", { count: total }),
      h(
        "table",
        {},
        h(
          "thead",
          {},
          h("tr", {}, h("th", {}, "#"), h("th", {}, "Flow"), h("th", {}, t("Status")), h("th", {}, t("Exit")), h("th", {}, t("Time")), h("th", {}, t("Evidence")), h("th", {}, t("Detail")))
        ),
        body
      ),
      true
    )
  );
}

async function cancelExecution() {
  const active = (state.executions && state.executions.active) || state.activeExecution;
  if (!active) return;
  try {
    await postJson(`/api/executions/${encodeURIComponent(active.id)}/cancel`, {});
    await refreshRunnerExecutions();
  } catch (error) {
    toast(String(error.message || error), "error");
  }
}

async function refreshRunnerExecutions() {
  if (state.view !== "run") {
    stopExecutionPolling();
    return;
  }
  try {
    const data = await api("/api/executions");
    if (state.view !== "run") return;
    const previous = state.activeExecution;
    state.executions = data;
    if (data.active) {
      state.activeExecution = data.active;
      state.completedExecution = null;
      renderRunnerView();
      return;
    }
    state.activeExecution = null;
    if (previous) {
      const finished = (data.recent || []).find((job) => job.id === previous.id);
      if (finished) state.completedExecution = finished;
    }
    stopExecutionPolling();
    renderRunnerView();
    api("/api/runs")
      .then((runs) => {
        state.runs = runs.runs;
      })
      .catch(() => {});
  } catch (error) {
    stopExecutionPolling();
    toast(String(error.message || error), "error");
  }
}

async function submitExecution(flowIds, approvals) {
  try {
    const data = await postJson("/api/executions", { flows: flowIds, approvals: approvals || [] });
    const previous = state.executions || {
      schema: "flowwright.console.executions/v1",
      available: true,
      recent: [],
      active: null,
    };
    const active = data.execution;
    state.executions = Object.assign({}, previous, { active });
    state.activeExecution = active;
    state.completedExecution = null;
    state.approveDestructive = false;
    if (state.view === "run") {
      renderRunnerView();
      startExecutionPolling();
      setTimeout(() => {
        if (state.view === "run") refreshRunnerExecutions();
      }, 80);
    }
    return true;
  } catch (error) {
    toast(String(error.message || error), "error");
    if (state.view === "run") renderRunnerView();
    return false;
  }
}

async function startFlow(flowId) {
  const flow = flowById(flowId);
  const destructive = flow ? flowDestructiveActions(flow) : [];
  if (
    destructive.length > 0 &&
    !window.confirm(t("Approve destructive Actions: {list}?", { list: destructive.join(", ") }))
  ) {
    return;
  }
  if (state.executions && state.executions.active) {
    showRunner(false);
    return;
  }
  const ok = await submitExecution([flowId], destructive);
  if (ok) showRunner(false);
}

async function startSelectedExecution() {
  const flows = selectedRunnerFlows().map((flow) => flow.id);
  if (flows.length === 0) {
    toast(t("Select at least one runnable Flow."), "error");
    return;
  }
  const destructive = selectedDestructiveActions();
  if (destructive.length > 0 && !state.approveDestructive) {
    toast(t("Check \"Approve destructive Actions\" before starting: {list}", { list: destructive.join(", ") }), "error");
    return;
  }
  await submitExecution(flows, destructive.length > 0 ? destructive : []);
}

const HISTORY_TABS = [
  { id: "runs", label: "Runs" },
  { id: "plans", label: "Test plan results" },
  { id: "cleanup", label: "Cleanup" },
];

function historyTabs(active) {
  return h(
    "div",
    { class: "subtabs", role: "tablist", "aria-label": t("History sections") },
    HISTORY_TABS.map((tab) =>
      h(
        "button",
        {
          type: "button",
          role: "tab",
          class: tab.id === active ? "active" : "",
          "aria-selected": tab.id === active ? "true" : "false",
          onclick: () => showHistory(tab.id),
        },
        t(tab.label)
      )
    )
  );
}

function showHistory(tab) {
  const activeTab = tab || "runs";
  state.activeFlow = null;
  state.activeRun = null;
  state.historyTab = activeTab;
  state.historyDetail = null;
  setNav("history");
  const root = viewRoot();
  root.replaceChildren(h("div", { class: "loading" }, t("Loading history…")));
  const source =
    activeTab === "runs"
      ? api("/api/runs")
      : activeTab === "plans"
        ? api("/api/test-plans")
        : api("/api/history");
  source
    .then((data) => {
      if (state.view !== "history" || state.historyTab !== activeTab) return;
      if (activeTab === "runs") state.runs = data.runs;
      if (activeTab === "cleanup") state.historyInfo = data;
      const root = viewRoot();
      root.replaceChildren();
      const badges = [];
      if (activeTab === "runs") badges.push(pill(t("{count} run(s)", { count: data.runs.length }), "blue"));
      else if (activeTab === "plans") badges.push(pill(t("{count} result(s)", { count: data.plans.length }), "blue"));
      else badges.push(pill(t("{count} result(s)", { count: data.total }), "blue"));
      root.append(
        pageHead(
          t("History"),
          t("Evidence runs and test plan summaries under artifact_root."),
          ...badges,
          h(
            "button",
            { type: "button", class: "pill blue", onclick: () => showHistory(state.historyTab) },
            t("Refresh")
          )
        )
      );
      root.append(historyTabs(activeTab));
      if (activeTab === "runs") {
        root.append(panel("Runs", "newest first", runsTable(data.runs), true));
        return;
      }
      if (activeTab === "cleanup") {
        renderHistoryCleanup(root, data);
        return;
      }
      if (activeTab === "plans") {
        root.append(panel("Test plan results", "newest first", testPlansTable(data.plans), true));
        return;
      }
      const declared = (state.overview && state.overview.suites && state.overview.suites.items) || [];
      if (declared.length) {
        root.append(panel("Declared suites", t("{count} declared", { count: declared.length }), suitesTable(declared), true));
      }
      root.append(panel("Suite results", "newest first", suiteResultsTable(data.suites), true));
    })
    .catch(renderError);
}

function historyCleanupTable(rows) {
  if (!rows || !rows.length) return h("div", { class: "empty" }, t("No result directories match these filters."));
  const body = h("tbody");
  for (const row of rows) {
    body.append(
      h(
        "tr",
        {},
        h("td", { class: "mono" }, row.name),
        h("td", {}, pill(t(row.kind), row.kind === "run" ? "blue" : "purple")),
        h("td", { class: "mono" }, row.flow_id || "—"),
        h("td", {}, t("{days} d", { days: row.age_days })),
        h("td", { class: "num" }, formatBytes(row.bytes)),
        h("td", { class: "num" }, row.files),
        h("td", { class: "mono" }, formatTime(row.modified))
      )
    );
  }
  return h(
    "table",
    {},
    h(
      "thead",
      {},
      h(
        "tr",
        {},
        h("th", {}, t("Name")),
        h("th", {}, t("Kind")),
        h("th", {}, "Flow"),
        h("th", {}, t("Age")),
        h("th", {}, t("Size")),
        h("th", {}, t("Files")),
        h("th", {}, t("Modified"))
      )
    ),
    body
  );
}

function renderHistoryCleanup(root, info) {
  const byKind = info.by_kind || {};
  const summary = kv([
    [t("Artifact root"), h("span", { class: "mono" }, info.root || "—")],
    [t("Stored results"), String(info.total ?? 0)],
    [t("Stored size"), formatBytes(info.total_bytes || 0)],
    [
      t("By kind"),
      ["run", "suite", "matrix"]
        .filter((kind) => byKind[kind])
        .map((kind) => `${kind}: ${byKind[kind].count} (${formatBytes(byKind[kind].bytes)})`)
        .join(" · ") || t("none"),
    ],
  ]);
  const days = h("input", {
    type: "number",
    min: "1",
    step: "1",
    inputmode: "numeric",
    placeholder: "14",
    id: "history-cleanup-days",
    "aria-label": t("Older than days"),
  });
  const keep = h("input", {
    type: "number",
    min: "0",
    step: "1",
    inputmode: "numeric",
    placeholder: "10",
    id: "history-cleanup-keep",
    "aria-label": t("Keep newest per kind"),
  });
  const kinds = ["run", "suite", "matrix"].map((kind) => ({
    kind,
    node: h("input", { type: "checkbox", checked: true, "data-cleanup-kind": kind }),
  }));
  const previewHost = h("div", { id: "history-cleanup-result" });
  const readPayload = (dryRun) => {
    const payload = { dry_run: dryRun };
    const rawDays = String(days.value || "").trim();
    const rawKeep = String(keep.value || "").trim();
    if (rawDays) {
      const value = Number(rawDays);
      if (!Number.isFinite(value) || value <= 0) {
        throw new Error(t("Older than days must be a positive number."));
      }
      payload.older_than_days = value;
    }
    if (rawKeep) {
      const value = Number(rawKeep);
      if (!Number.isInteger(value) || value < 0) {
        throw new Error(t("Keep newest per kind must be a non-negative integer."));
      }
      payload.keep = value;
    }
    if (payload.older_than_days == null && payload.keep == null) {
      throw new Error(t("Set an age or keep count."));
    }
    const selected = kinds.filter((item) => item.node.checked).map((item) => item.kind);
    if (!selected.length) throw new Error(t("Select at least one result kind."));
    if (selected.length < kinds.length) payload.kinds = selected;
    return payload;
  };
  const runPrune = async (dryRun) => {
    let payload;
    try {
      payload = readPayload(dryRun);
    } catch (error) {
      toast(String(error.message || error), "error");
      return;
    }
    if (!dryRun) {
      const scope = payload.older_than_days != null ? t("older than {days} day(s)", { days: payload.older_than_days }) : "";
      const newest = payload.keep != null ? t("outside the newest {keep} per kind", { keep: payload.keep }) : "";
      const rule = [scope, newest].filter(Boolean).join(", ");
      if (!window.confirm(t("Delete stored results {rule}? This cannot be undone.", { rule }))) return;
    }
    try {
      const report = await postJson("/api/history/prune", payload);
      if (!dryRun) {
        toast(
          t("Deleted {count} result(s), freed {bytes}.", {
            count: report.deleted_count,
            bytes: formatBytes(report.bytes_freed),
          })
        );
        showHistory("cleanup");
        return;
      }
      const deleteButton = h(
        "button",
        {
          type: "button",
          class: "pill red",
          id: "history-cleanup-delete",
          disabled: !report.candidate_count,
          onclick: () => runPrune(false),
        },
        t("Delete {count} result(s)", { count: report.candidate_count })
      );
      previewHost.replaceChildren(
        h(
          "div",
          { class: "toolbar cleanup-summary", id: "history-cleanup-preview" },
          pill(
            t("Would delete {count} result(s) ({bytes})", {
              count: report.candidate_count,
              bytes: formatBytes(report.candidate_bytes),
            }),
            report.candidate_count ? "red" : "green"
          ),
          deleteButton
        ),
        (report.failures || []).length
          ? h(
              "div",
              { class: "error-box" },
              (report.failures || []).map((item) => `${item.name}: ${item.error}`).join(" · ")
            )
          : null,
        historyCleanupTable(report.candidates)
      );
    } catch (error) {
      toast(String(error.message || error), "error");
    }
  };
  const controls = h(
    "div",
    { class: "cleanup-controls" },
    h("label", {}, h("span", {}, t("Older than days")), days),
    h("label", {}, h("span", {}, t("Keep newest per kind")), keep),
    h(
      "div",
      { class: "cleanup-kinds" },
      h("span", { class: "faint" }, t("Kinds")),
      kinds.map((item) =>
        h("label", { class: "check-label" }, item.node, h("span", {}, t(item.kind)))
      )
    ),
    h(
      "div",
      { class: "toolbar" },
      h(
        "button",
        { type: "button", class: "pill blue", id: "history-cleanup-preview-btn", onclick: () => runPrune(true) },
        t("Preview cleanup")
      )
    )
  );
  root.append(panel("History cleanup", "preview first, then delete", summary));
  root.append(
    panel(
      "Cleanup rule",
      "runs, suites and matrix results under artifact_root",
      h(
        "div",
        {},
        h(
          "p",
          { class: "muted cleanup-hint" },
          t("Combined rules keep the newest N per kind and only remove entries older than the age threshold. Nothing outside artifact_root is touched.")
        ),
        controls,
        previewHost
      )
    )
  );
}

function suitesTable(rows) {
  const body = h("tbody");
  for (const suite of rows) {
    const modifiers = Object.entries(suite.modifiers || {})
      .map(([flowId, kind]) => `${t(kind)}: ${flowId}`)
      .join(", ");
    const lifecycle = [
      (suite.setup || []).length ? `${t("setup")}: ${suite.setup.join(", ")}` : "",
      (suite.teardown || []).length ? `${t("teardown")}: ${suite.teardown.join(", ")}` : "",
      modifiers,
    ].filter(Boolean).join(" · ") || t("none");
    body.append(
      h(
        "tr",
        {},
        h("td", { class: "mono" }, suite.id),
        h("td", {}, chipList(suite.tags || [], "mono")),
        h("td", {}, chipList(suite.flows || [], "action")),
        h("td", { class: "muted" }, lifecycle),
        h("td", { class: "mono" }, suite.path || "—")
      )
    );
  }
  return h(
    "table",
    {},
    h(
      "thead",
      {},
      h("tr", {}, h("th", {}, "Suite"), h("th", {}, t("Tags")), h("th", {}, t("Flows")), h("th", {}, t("Lifecycle")), h("th", {}, t("Path")))
    ),
    body
  );
}

function statusSummary(byStatus) {
  const parts = Object.entries(byStatus || {});
  if (!parts.length) return t("no evidence yet");
  return parts.map(([status, count]) => `${count} ${t(status)}`).join(" · ");
}

function runsTable(rows) {
  if (!rows || rows.length === 0) return h("div", { class: "empty" }, t("No runs under artifact_root."));
  const body = h("tbody");
  for (const run of rows) {
    body.append(
      h(
        "tr",
        { class: "clickable", onclick: () => showRun(run.name) },
        h("td", {}, statusPill(run.status)),
        h("td", { class: "mono" }, run.flow_id || "—"),
        h("td", { class: "mono" }, run.name),
        h("td", { class: "num" }, run.exit_code ?? "—"),
        h("td", { class: "mono" }, shortHash(run.flow_hash)),
        h("td", { class: "muted" }, formatTime(run.modified))
      )
    );
  }
  return h(
    "table",
    {},
    h(
      "thead",
      {},
      h("tr", {}, h("th", {}, t("Status")), h("th", {}, "Flow"), h("th", {}, t("Evidence")), h("th", {}, t("Exit")), h("th", {}, t("Flow hash")), h("th", {}, t("Time")))
    ),
    body
  );
}

function testPlansTable(rows) {
  if (!rows || rows.length === 0) return h("div", { class: "empty" }, t("No test plan results under artifact_root."));
  const body = h("tbody");
  for (const row of rows) {
    const legacy = row.kind === "legacy-matrix" || row.legacy_matrix;
    const open = () => (legacy ? showMatrix(row.name) : showSuiteResult(row.name));
    const shard = row.shard ? `${row.shard.index}/${row.shard.count}` : t("all");
    body.append(
      h(
        "tr",
        { class: "clickable", onclick: open },
        h("td", {}, pill(t("exit {code}", { code: row.exit_code ?? "—" }), row.exit_code === 0 ? "green" : row.exit_code === 1 ? "red" : "yellow")),
        h("td", {}, legacy ? pill(t("legacy matrix"), "yellow") : pill(t("Test plan (suite)"), "blue")),
        h("td", { class: "mono" }, row.plan_id || "—"),
        h("td", {}, localizeText(row.title) || "—"),
        h("td", {}, chipList(row.tags || [], "mono")),
        h("td", { class: "num" }, row.entry_count ?? 0),
        h("td", {}, totalsText(row.totals)),
        h("td", { class: "mono" }, legacy ? shard : (row.name || "—")),
        h("td", { class: "muted" }, formatTime(row.modified))
      )
    );
  }
  return h(
    "table",
    {},
    h(
      "thead",
      {},
      h("tr", {}, h("th", {}, t("Exit")), h("th", {}, t("Kind")), h("th", {}, t("Plan")), h("th", {}, t("Title")), h("th", {}, t("Tags")), h("th", {}, t("Entries")), h("th", {}, t("Totals")), h("th", {}, t("Evidence")), h("th", {}, t("Time")))
    ),
    body
  );
}

function matricesTable(rows) {
  if (!rows || rows.length === 0) return h("div", { class: "empty" }, t("No matrix summaries under artifact_root."));
  const body = h("tbody");
  for (const row of rows) {
    const shard = row.shard ? `${row.shard.index}/${row.shard.count}` : t("all");
    body.append(
      h(
        "tr",
        { class: "clickable", onclick: () => showMatrix(row.name) },
        h("td", {}, pill(t("exit {code}", { code: row.exit_code ?? "—" }), row.exit_code === 0 ? "green" : row.exit_code === 1 ? "red" : "yellow")),
        h("td", { class: "mono" }, row.name),
        h("td", { class: "mono" }, shortHash(row.matrix_id)),
        h("td", { class: "num" }, row.cell_count ?? 0),
        h("td", {}, totalsText(row.totals)),
        h("td", { class: "mono" }, shard),
        h("td", { class: "muted" }, formatTime(row.modified))
      )
    );
  }
  return h(
    "table",
    {},
    h(
      "thead",
      {},
      h("tr", {}, h("th", {}, t("Exit")), h("th", {}, t("Result")), h("th", {}, t("Matrix")), h("th", {}, t("Cells")), h("th", {}, t("Totals")), h("th", {}, t("Shard")), h("th", {}, t("Time")))
    ),
    body
  );
}

function suiteResultsTable(rows) {
  if (!rows || rows.length === 0) return h("div", { class: "empty" }, t("No suite results under artifact_root."));
  const body = h("tbody");
  for (const row of rows) {
    body.append(
      h(
        "tr",
        { class: "clickable", onclick: () => showSuiteResult(row.name) },
        h("td", {}, pill(t("exit {code}", { code: row.exit_code ?? "—" }), row.exit_code === 0 ? "green" : row.exit_code === 1 ? "red" : "yellow")),
        h("td", { class: "mono" }, row.id || "—"),
        h("td", {}, localizeText(row.title) || "—"),
        h("td", {}, chipList(row.tags || [], "mono")),
        h("td", { class: "num" }, row.entry_count ?? 0),
        h("td", {}, totalsText(row.totals)),
        h("td", { class: "mono" }, row.name),
        h("td", { class: "muted" }, formatTime(row.modified))
      )
    );
  }
  return h(
    "table",
    {},
    h(
      "thead",
      {},
      h("tr", {}, h("th", {}, t("Exit")), h("th", {}, "Suite"), h("th", {}, t("Title")), h("th", {}, t("Tags")), h("th", {}, t("Entries")), h("th", {}, t("Totals")), h("th", {}, t("Evidence")), h("th", {}, t("Time")))
    ),
    body
  );
}

function actionNamespace(action) {
  const name = String(action.name || "");
  const dot = name.indexOf(".");
  return dot > 0 ? name.slice(0, dot) : "(other)";
}

function actionSecondSegment(action) {
  const name = String(action.name || "");
  const parts = name.split(".");
  return parts.length > 2 ? parts[1] : "(root)";
}

function actionArgs(action) {
  return action.args && action.args.properties ? Object.keys(action.args.properties) : [];
}

function actionCard(action) {
  const args = actionArgs(action);
  const required = new Set((action.args && action.args.required) || []);
  const dangerous = action.danger && action.danger !== "none";
  const description = localizeText(action.description);
  return h(
    "article",
    { class: "action-card" },
    h(
      "div",
      { class: "action-card-head" },
      h("code", { class: "action-name", title: action.name }, action.name),
      dangerous ? pill(action.danger, "red") : null
    ),
    h(
      "p",
      { class: `action-desc${description ? "" : " faint"}` },
      description || t("No description")
    ),
    h(
      "div",
      { class: "action-card-meta" },
      chipList(
        (action.effects || []).map((effect) => t(effect)),
        (action.effects || []).includes("mutate") ? "danger" : ""
      ),
      chipList(action.providers || [], "mono")
    ),
    h(
      "div",
      { class: "action-card-args" },
      h("span", { class: "faint" }, t("args ")),
      h("span", { class: "mono" }, args.length ? args.join(", ") : t("none"))
    ),
    required.size
      ? h(
          "div",
          { class: "action-card-args" },
          h("span", { class: "faint" }, t("required ")),
          h("span", { class: "mono" }, [...required].join(", "))
        )
      : null
  );
}

function actionCards(actions) {
  return h("div", { class: "action-cards" }, actions.map(actionCard));
}

function actionMatches(action, query) {
  if (!query) return true;
  const haystack = [
    action.name,
    localizedSearchText(action.description),
    action.danger,
    ...(action.effects || []),
    ...(action.providers || []),
    ...actionArgs(action),
  ]
    .join(" ")
    .toLowerCase();
  return haystack.includes(query);
}

function showActions() {
  state.activeFlow = null;
  state.activeRun = null;
  setNav("actions");
  const actions = (state.actions && state.actions.actions) || [];
  const root = viewRoot();
  root.replaceChildren();
  root.append(
    pageHead(
      t("Actions"),
      t("Grouped by Action namespace; expand a group or search to inspect arguments, effects and providers."),
      pill(t("{count} registered", { count: actions.length }), "blue"),
      pill(t("version {version}", { version: state.actions?.registry_version || "—" }), "mono")
    )
  );
  if (actions.length === 0) {
    root.append(h("div", { class: "empty" }, t("This workspace has no Action manifest.")));
    return;
  }

  const groups = new Map();
  for (const action of actions) {
    const key = actionNamespace(action);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(action);
  }
  const orderedGroups = [...groups.entries()].sort((a, b) => a[0].localeCompare(b[0]));

  const searchInput = h("input", {
    type: "search",
    id: "action-search",
    placeholder: t("Filter Actions by name, argument, effect or provider"),
    autocomplete: "off",
    spellcheck: "false",
    "aria-label": t("Filter Actions"),
  });
  const matchSummary = h("span", { class: "muted action-match-count" });
  const expandAll = h(
    "button",
    { type: "button", class: "pill", onclick: () => groupsHost.querySelectorAll("details").forEach((node) => { node.open = true; }) },
    t("Expand all")
  );
  const collapseAll = h(
    "button",
    { type: "button", class: "pill", onclick: () => groupsHost.querySelectorAll("details").forEach((node) => { node.open = false; }) },
    t("Collapse all")
  );
  const groupsHost = h("div", { class: "action-groups" });

  function renderGroups() {
    const query = searchInput.value.trim().toLowerCase();
    groupsHost.replaceChildren();
    let matches = 0;
    for (const [prefix, groupActions] of orderedGroups) {
      const matched = groupActions.filter((action) => actionMatches(action, query));
      if (!matched.length) continue;
      matches += matched.length;
      const providers = [...new Set(matched.flatMap((action) => action.providers || []))].sort();
      const dangerCount = matched.filter((action) => action.danger && action.danger !== "none").length;
      const mutated = matched.filter((action) => (action.effects || []).includes("mutate")).length;
      const summary = h(
        "summary",
        {},
        h("span", { class: "action-group-name" }, t(prefix)),
        h(
          "span",
          { class: "action-group-count" },
          query
            ? t("{matched} / {total} actions", { matched: matched.length, total: groupActions.length })
            : t("{count} actions", { count: matched.length })
        ),
        h(
          "span",
          { class: "action-group-meta" },
          [
            providers.length ? t("providers {list}", { list: providers.join(", ") }) : null,
            dangerCount ? t("{count} guarded/destructive", { count: dangerCount }) : null,
            mutated ? t("{count} mutate", { count: mutated }) : null,
          ]
            .filter(Boolean)
            .join(" · ")
        )
      );
      const children = [];
      const second = new Map();
      for (const action of matched) {
        const key = actionSecondSegment(action);
        if (!second.has(key)) second.set(key, []);
        second.get(key).push(action);
      }
      const familyCount = [...second.keys()].filter((key) => key !== "(root)").length;
      if (matched.length > 12 && familyCount >= 4) {
        for (const [segment, segmentActions] of [...second.entries()].sort((a, b) => a[0].localeCompare(b[0]))) {
          children.push(
            h(
              "details",
              { class: "action-subgroup", open: Boolean(query) || undefined },
              h(
                "summary",
                {},
                h("span", { class: "action-subgroup-name" }, t(segment)),
                h("span", { class: "action-group-count" }, t("{count} actions", { count: segmentActions.length }))
              ),
              actionCards(segmentActions)
            )
          );
        }
      } else {
        children.push(actionCards(matched));
      }
      const details = h(
        "details",
        { class: "action-group", open: Boolean(query) || undefined },
        summary,
        ...children
      );
      groupsHost.append(details);
    }
    if (matches === 0) {
      groupsHost.append(h("div", { class: "empty" }, t("No Actions match this filter.")));
    }
    matchSummary.textContent = query
      ? t("{matches} of {total} Actions shown", { matches, total: actions.length })
      : t("{groups} groups · {total} Actions", { groups: orderedGroups.length, total: actions.length });
  }

  searchInput.addEventListener("input", renderGroups);
  const toolbar = h(
    "div",
    { class: "actions-toolbar" },
    h("div", { class: "search-box" }, searchInput),
    matchSummary,
    expandAll,
    collapseAll
  );
  root.append(toolbar, groupsHost);
  renderGroups();
}

function showMatrix(name) {
  state.activeRun = null;
  state.activeFlow = null;
  state.historyTab = "plans";
  state.historyDetail = { kind: "matrix", name };
  setNav("history");
  const root = viewRoot();
  root.replaceChildren(h("div", { class: "loading" }, t("Loading {name}…", { name })));
  api(`/api/matrices/${encodeURIComponent(name)}`)
    .then((detail) => {
      const summary = detail.summary || {};
      const cells = summary.cells || [];
      const root = viewRoot();
      root.replaceChildren();
      root.append(
        pageHead(
          t("Test plan result (legacy matrix)"),
          detail.name,
          pill(t("legacy matrix"), "yellow"),
          pill(t("exit {code}", { code: summary.exit_code ?? "—" }), summary.exit_code === 0 ? "green" : "red"),
          pill(t("matrix {hash}", { hash: shortHash(summary.matrix_id) }), "mono"),
          summary.shard
            ? pill(t("shard {index}/{count}", { index: summary.shard.index, count: summary.shard.count }), "mono")
            : null,
          h("button", { type: "button", class: "pill blue", onclick: () => showMatrix(detail.name) }, t("Reload")),
          h("button", { type: "button", class: "pill", onclick: () => showHistory("plans") }, t("Back"))
        )
      );
      root.append(
        h(
          "div",
          { class: "stat-grid" },
          stat("Cells", cells.length, totalsText(summary.totals)),
          stat("Flows", ((summary.matrix || {}).flows || []).length, ((summary.matrix || {}).flows || []).join(", ") || t("none")),
          stat(
            "Flake rate",
            summary.flake_rate == null ? "—" : `${(summary.flake_rate * 100).toFixed(1)}%`,
            t("budget {count}", { count: summary.flake_budget ?? 0 })
          ),
          stat("Shard", summary.shard ? `${summary.shard.index}/${summary.shard.count}` : t("all"), null)
        )
      );
      const body = h("tbody");
      for (const cell of cells) {
        const attempts = cell.attempts || [];
        const inputs = cell.inputs && Object.keys(cell.inputs).length ? JSON.stringify(cell.inputs) : "";
        body.append(
          h(
            "tr",
            { class: cell.artifacts ? "clickable" : "", onclick: cell.artifacts ? () => showRun(PathName(cell.artifacts)) : undefined },
            h("td", {}, statusPill(cell.status)),
            h("td", { class: "mono" }, cell.id || "—"),
            h("td", { class: "mono" }, cell.error_category || "—"),
            h("td", { class: "mono" }, inputs || "—"),
            h("td", { class: "num" }, durationText(cell.duration_s)),
            h("td", { class: "num" }, attempts.length || "—"),
            h("td", {}, cell.error ? h("span", { class: "muted" }, cell.error) : cell.flaky ? pill("flaky", "yellow") : "")
          )
        );
      }
      root.append(
        panel(
          "Cells",
          t("{count} cell(s)", { count: cells.length }),
          h(
            "table",
            {},
            h(
              "thead",
              {},
              h(
                "tr",
                {},
                h("th", {}, t("Status")),
                h("th", {}, t("Cell")),
                h("th", {}, t("Category")),
                h("th", {}, t("Inputs")),
                h("th", {}, t("Time")),
                h("th", {}, t("Attempts")),
                h("th", {}, t("Detail"))
              )
            ),
            body
          ),
          true
        )
      );
      const raw = h("details", { class: "raw" }, h("summary", {}, t("Legacy matrix summary JSON")));
      raw.append(h("pre", { class: "json" }, JSON.stringify(summary, null, 2)));
      root.append(h("section", { class: "panel" }, raw));
    })
    .catch(renderError);
}

function PathName(value) {
  const text = String(value || "");
  const parts = text.replace(/\\/g, "/").split("/").filter(Boolean);
  return parts.length ? parts[parts.length - 1] : text;
}

function showSuiteResult(name) {
  state.activeRun = null;
  state.activeFlow = null;
  state.historyTab = "plans";
  state.historyDetail = { kind: "suite", name };
  setNav("history");
  const root = viewRoot();
  root.replaceChildren(h("div", { class: "loading" }, t("Loading {name}…", { name })));
  api(`/api/suite-results/${encodeURIComponent(name)}`)
    .then((detail) => {
      const summary = detail.summary || {};
      const suite = summary.suite || {};
      const entries = summary.entries || [];
      const root = viewRoot();
      root.replaceChildren();
      root.append(
        pageHead(
          t("Test plan result"),
          detail.name,
          pill(t("exit {code}", { code: summary.exit_code ?? "—" }), summary.exit_code === 0 ? "green" : "red"),
          suite.id ? pill(t("suite {id}", { id: suite.id }), "mono") : null,
          h("button", { type: "button", class: "pill blue", onclick: () => showSuiteResult(detail.name) }, t("Reload")),
          h("button", { type: "button", class: "pill", onclick: () => showHistory("plans") }, t("Back"))
        )
      );
      root.append(
        h(
          "div",
          { class: "stat-grid" },
          stat("Entries", entries.length, totalsText(summary.totals)),
          stat("Flows", (summary.flows || []).length, (summary.flows || []).join(", ") || t("none")),
          stat(
            "Setup / Teardown",
            `${(summary.setup || []).length} / ${(summary.teardown || []).length}`,
            [...(summary.setup || []), ...(summary.teardown || [])].join(", ") || t("none")
          ),
          stat(
            "Env keys",
            (summary.environment_keys || []).length,
            (summary.environment_keys || []).join(", ") || t("none")
          )
        )
      );
      const body = h("tbody");
      for (const entry of entries) {
        body.append(
          h(
            "tr",
            { class: entry.artifacts ? "clickable" : "", onclick: entry.artifacts ? () => showRun(PathName(entry.artifacts)) : undefined },
            h("td", {}, statusPill(entry.status)),
            h("td", { class: "mono" }, entry.role || "—"),
            h("td", { class: "mono" }, entry.id || entry.flow_id || "—"),
            h("td", { class: "mono" }, entry.error_category || "—"),
            h("td", { class: "mono" }, entry.modifier || "—"),
            h("td", { class: "num" }, durationText(entry.duration_s)),
            h(
              "td",
              {},
              entry.error ||
                entry.reason ||
                ((entry.soft_failures || []).length
                  ? t("{count} soft failure(s)", { count: entry.soft_failures.length })
                  : "")
            )
          )
        );
      }
      root.append(
        panel(
          "Entries",
          t("{count} entry/entries", { count: entries.length }),
          h(
            "table",
            {},
            h(
              "thead",
              {},
              h(
                "tr",
                {},
                h("th", {}, t("Status")),
                h("th", {}, t("Role")),
                h("th", {}, "Flow"),
                h("th", {}, t("Category")),
                h("th", {}, t("Modifier")),
                h("th", {}, t("Time")),
                h("th", {}, t("Detail"))
              )
            ),
            body
          ),
          true
        )
      );
      const raw = h("details", { class: "raw" }, h("summary", {}, t("Suite summary JSON")));
      raw.append(h("pre", { class: "json" }, JSON.stringify(summary, null, 2)));
      root.append(h("section", { class: "panel" }, raw));
    })
    .catch(renderError);
}

function showRun(name) {
  state.activeRun = name;
  state.activeFlow = null;
  state.historyTab = "runs";
  state.historyDetail = { kind: "run", name };
  setNav("history");
  const root = viewRoot();
  root.replaceChildren(h("div", { class: "loading" }, t("Loading {name}…", { name })));
  api(`/api/runs/${encodeURIComponent(name)}`)
    .then((detail) => renderRun(detail))
    .catch(renderError);
}

function compareControls(detail) {
  const others = (state.runs || []).filter((run) => run.name !== detail.name);
  if (others.length === 0) return null;
  const flowId = detail.outcome && detail.outcome.flow_id;
  others.sort((a, b) => Number(b.flow_id === flowId) - Number(a.flow_id === flowId));
  const select = h("select", { "aria-label": t("Compare with run") });
  for (const run of others) {
    const statusLabel = run.status ? t(run.status) : "?";
    const label = `${run.name} · ${statusLabel}${run.flow_id ? ` · ${run.flow_id}` : ""}`;
    select.append(h("option", { value: run.name }, label));
  }
  return panel(
    "Compare with another run",
    "diff verdict, trace kinds and artifact files",
    h(
      "div",
      { class: "toolbar" },
      select,
      h("button", { type: "button", class: "pill blue", onclick: () => showCompare(select.value, detail.name) }, t("Compare"))
    )
  );
}

function renderRecording(recording) {
  if (!recording) return null;
  const document = recording.document || {};
  const actions = document.actions || [];
  const hasContext = actions.some((action) => action.context);
  const body = h("tbody");
  actions.forEach((action, index) => {
    const payload =
      action.status === "error"
        ? `${action.category || t("error")}: ${action.error || ""}`
        : JSON.stringify(action.result);
    body.append(
      h(
        "tr",
        {},
        h("td", { class: "num" }, index + 1),
        h("td", { class: "mono" }, action.action || "—"),
        h("td", { class: "mono" }, action.pointer || "—"),
        hasContext ? h("td", { class: "mono" }, action.context || "—") : null,
        h("td", {}, statusPill(action.status)),
        h("td", {}, h("details", { class: "trace-detail" }, h("summary", {}, truncate(payload, 100)), h("pre", {}, payload.slice(0, 20000))))
      )
    );
  });
  const table = actions.length
    ? h(
        "table",
        {},
        h(
          "thead",
          {},
          h("tr", {}, h("th", {}, "#"), h("th", {}, t("Action")), h("th", {}, t("Pointer")), hasContext ? h("th", {}, t("Context")) : null, h("th", {}, t("Status")), h("th", {}, t("Result / error")))
        ),
        body
      )
    : h("div", { class: "empty" }, t("Recording has no Actions."));
  return panel("Recording", t("{count} action(s) · {source}", { count: actions.length, source: recording.source }), table, true);
}

function renderOtel(otel, runName) {
  if (!otel) return null;
  const spans = otel.spans || [];
  const body = h("tbody");
  for (const span of spans) {
    const spanTone = span.status === "error" ? "red" : span.status === "ok" ? "green" : "";
    body.append(
      h(
        "tr",
        {},
        h("td", { class: "mono" }, span.name || "—"),
        h("td", {}, pill(span.status || "unset", spanTone)),
        h("td", {}, chipList(span.events || [], "mono")),
        h("td", { class: "num" }, `${span.duration_ms ?? 0} ms`)
      )
    );
  }
  const summary = h(
    "div",
    { class: "panel-body toolbar" },
    h(
      "a",
      { class: "pill blue", href: `/api/runs/${encodeURIComponent(runName)}/otel`, target: "_blank", rel: "noopener" },
      t("Raw OTLP/JSON")
    ),
    (otel.problems || []).length
      ? h("span", { class: "pill red" }, t("{count} validation problem(s)", { count: otel.problems.length }))
      : h("span", { class: "pill green" }, t("valid OTLP structure"))
  );
  const table = spans.length
    ? h(
        "table",
        {},
        h("thead", {}, h("tr", {}, h("th", {}, t("Span")), h("th", {}, t("Status")), h("th", {}, t("Events")), h("th", {}, t("Duration")))),
        body
      )
    : h("div", { class: "empty" }, t("This trace has no spans."));
  return panel(
    "OTel",
    t("{source} · {spans} span(s) · {events} event(s)", {
      source: otel.source,
      spans: otel.span_count,
      events: otel.event_count,
    }),
    h("div", {}, summary, table),
    true
  );
}

function namedContexts(contexts) {
  if (!Array.isArray(contexts) || !contexts.length) return [];
  if (contexts.length > 1) return contexts;
  return contexts.filter(
    (context) => context && (context.name !== "default" || context.artifacts)
  );
}

function contextCloseText(context) {
  if (!context) return "—";
  if (context.close_error) return context.close_error;
  const close = context.close;
  if (!close) return "—";
  const state = t(close.clean ? "clean" : "failed");
  const detail = close.reason || close.notes;
  return detail ? `${state} · ${detail}` : state;
}

function renderScreenshots(runName, screenshots) {
  if (!screenshots || !screenshots.length) return null;
  const grid = h("div", { class: "screenshot-grid" });
  for (const shot of screenshots) {
    const url = fileUrl(runName, shot.path);
    const meta = [shot.pointer, shot.step_id ? `id: ${shot.step_id}` : "", shot.context && shot.context !== "default" ? `context: ${shot.context}` : ""]
      .filter(Boolean)
      .join(" · ");
    grid.append(
      h(
        "figure",
        { class: "screenshot-card" },
        h(
          "a",
          { href: url, target: "_blank", rel: "noopener" },
          h("img", { src: url, alt: shot.label || shot.name || shot.path, loading: "lazy" })
        ),
        h(
          "figcaption",
          {},
          h("span", { class: "screenshot-label" }, shot.label || shot.name || shot.path),
          meta ? h("span", { class: "screenshot-meta mono" }, meta) : null,
          h("span", { class: "screenshot-meta mono" }, `${shot.role || "screenshot"} · ${shot.path}`)
        )
      )
    );
  }
  return panel(
    "Screenshots",
    t("{count} screenshot(s) · attached to steps", { count: screenshots.length }),
    grid
  );
}

function renderContexts(contexts) {
  const shown = namedContexts(contexts);
  if (!shown.length) return null;
  const body = h("tbody");
  shown.forEach((context) => {
    const capture =
      context.failure_capture == null
        ? "—"
        : truncate(JSON.stringify(context.failure_capture), 120);
    body.append(
      h(
        "tr",
        {},
        h("td", { class: "mono" }, context.name || "—"),
        h("td", { class: "mono" }, context.provider || "—"),
        h("td", {}, contextCloseText(context)),
        h("td", { class: "mono" }, capture),
        h("td", { class: "mono" }, context.artifacts || "—")
      )
    );
  });
  return panel(
    "Contexts",
    t("{count} context(s)", { count: shown.length }),
    h(
      "table",
      {},
      h(
        "thead",
        {},
        h("tr", {}, h("th", {}, t("Context")), h("th", {}, t("Provider")), h("th", {}, t("Close")), h("th", {}, t("Failure capture")), h("th", {}, t("Artifacts")))
      ),
      body
    ),
    true
  );
}

function renderRun(detail) {
  const outcome = detail.outcome || {};
  const manifest = detail.manifest || {};
  const status = outcome.status || "unknown";
  const root = viewRoot();
  root.replaceChildren();
  const hasOtel = detail.otel != null;
  const hasRecording = detail.recording != null;
  const flowId = outcome.flow_id || manifest.flow_id || null;
  const subtitle = flowId
    ? h(
        "span",
        {},
        h(
          "a",
          {
            href: "#",
            class: "flow-link mono",
            onclick: (event) => {
              event.preventDefault();
              selectFlow(flowId);
            },
          },
          flowId
        )
      )
    : null;
  root.append(
    pageHead(
      detail.name,
      subtitle,
      statusPill(status),
      pill(t("exit {code}", { code: outcome.exit_code ?? "—" }), "mono"),
      hasRecording ? pill("recording", "purple") : null,
      hasOtel ? pill(t("OTel {count}", { count: detail.otel.span_count }), "blue") : null,
      h("button", { type: "button", class: "pill blue", onclick: () => showRun(detail.name) }, t("Reload")),
      h("button", { type: "button", class: "pill", onclick: () => showHistory("runs") }, t("Back to runs"))
    )
  );
  if (outcome.error) root.append(h("div", { class: "error-box" }, outcome.error));
  root.append(
    h(
      "div",
      { class: "stat-grid" },
      stat("Flow hash", shortHash(outcome.flow_hash || manifest.flow_hash), "canonical AST + referenced Flows"),
      stat(
        "Registry hash",
        shortHash(outcome.registry_hash || manifest.registry_hash),
        t("provider {name}", { name: manifest.provider || "—" })
      ),
      stat("Events", detail.trace.length, "trace.jsonl"),
      stat("Screenshots", (detail.screenshots || []).length, t("step-attached visuals")),
      stat("Files", detail.files.length, formatBytes(detail.files.reduce((sum, file) => sum + file.size, 0)))
    )
  );
  const compare = compareControls(detail);
  if (compare) root.append(compare);
  const softFailures = (outcome.soft_failures || []).join(" · ");
  const cleanup = outcome.cleanup_error
    ? `${outcome.cleanup_category || t("error")}: ${outcome.cleanup_error}`
    : "—";
  const capture = outcome.failure_capture ? JSON.stringify(outcome.failure_capture) : "—";
  root.append(
    panel(
      "Outcome",
      null,
      kv([
        [t("Status"), statusPill(status)],
        [t("Exit code"), String(outcome.exit_code ?? "—")],
        [t("Category"), outcome.error_category || "—"],
        [t("Soft failures"), softFailures || "—"],
        [t("Cleanup"), cleanup],
        [t("Failure capture"), capture],
        [t("Close"), outcome.close ? t(outcome.close.clean ? "clean" : "failed") : "—"],
        [t("Close detail"), outcome.close ? outcome.close.reason || outcome.close.notes || "—" : "—"],
      ])
    )
  );
  const contexts = renderContexts(outcome.contexts || manifest.contexts);
  if (contexts) root.append(contexts);
  const screenshots = renderScreenshots(detail.name, detail.screenshots || []);
  if (screenshots) root.append(screenshots);
  const recording = renderRecording(detail.recording);
  if (recording) root.append(recording);
  const otel = renderOtel(detail.otel, detail.name);
  if (otel) root.append(otel);
  root.append(panel("Files", t("{count} artifact(s)", { count: detail.files.length }), fileGrid(detail.name, detail.files), true));
  root.append(panel("Trace", t("{count} event(s)", { count: detail.trace.length }), traceTable(detail.trace), true));
  const raw = h("details", { class: "raw" }, h("summary", {}, t("Manifest and outcome JSON")));
  raw.append(h("pre", { class: "json" }, JSON.stringify({ manifest: detail.manifest, outcome: detail.outcome }, null, 2)));
  root.append(h("section", { class: "panel" }, raw));
}

function displayValue(value) {
  if (value == null) return "—";
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

function showCompare(leftName, rightName) {
  state.activeRun = rightName;
  state.activeFlow = null;
  state.historyDetail = { kind: "compare", left: leftName, right: rightName };
  setNav("history");
  const root = viewRoot();
  root.replaceChildren(h("div", { class: "loading" }, t("Comparing runs…")));
  api(`/api/runs/compare?left=${encodeURIComponent(leftName)}&right=${encodeURIComponent(rightName)}`)
    .then(renderCompare)
    .catch(renderError);
}

function renderCompare(data) {
  const left = data.left || {};
  const right = data.right || {};
  const root = viewRoot();
  root.replaceChildren();
  root.append(
    pageHead(
      t("Run comparison"),
      `${left.name} → ${right.name}`,
      pill(t(data.same_flow ? "same flow" : "different flow"), data.same_flow ? "green" : "yellow"),
      pill(t(data.same_flow_hash ? "same flow hash" : "flow hash changed"), data.same_flow_hash ? "green" : "yellow"),
      pill(t(data.same_registry_hash ? "same registry" : "registry changed"), data.same_registry_hash ? "green" : "yellow"),
      h("button", { type: "button", class: "pill", onclick: () => showRun(left.name) }, t("Left run")),
      h("button", { type: "button", class: "pill", onclick: () => showRun(right.name) }, t("Right run")),
      h("button", { type: "button", class: "pill", onclick: () => showHistory("runs") }, t("Back to history"))
    )
  );
  const cards = h(
    "div",
    { class: "compare-pair" },
    [left, right].map((side) =>
      h(
        "div",
        { class: "compare-card" },
        h("div", { class: "title" }, h("span", {}, side.name), " ", statusPill(side.status)),
        h("div", { class: "path" }, side.flow_id || "—"),
        h(
          "div",
          { class: "muted" },
          t("exit {code} · {events} event(s) · {files} file(s)", {
            code: side.exit_code ?? "—",
            events: side.event_count ?? 0,
            files: side.file_count ?? 0,
          })
        )
      )
    )
  );
  root.append(cards);
  const verdict = data.verdict || {};
  const leftValues = Object.assign({}, verdict.left || {}, { flow_hash: left.flow_hash, registry_hash: left.registry_hash });
  const rightValues = Object.assign({}, verdict.right || {}, { flow_hash: right.flow_hash, registry_hash: right.registry_hash });
  const labels = {
    status: t("Status"),
    exit_code: t("Exit code"),
    error_category: t("Category"),
    error: t("Error"),
    cleanup_error: t("Cleanup error"),
    cleanup_category: t("Cleanup category"),
    failure_capture: t("Failure capture"),
    soft_failures: t("Soft failures"),
    close: t("Close"),
    flow_hash: t("Flow hash"),
    registry_hash: t("Registry hash"),
  };
  const verdictBody = h("tbody");
  for (const [key, label] of Object.entries(labels)) {
    const leftText = key === "status" ? t(displayValue(leftValues[key])) : displayValue(leftValues[key]);
    const rightText = key === "status" ? t(displayValue(rightValues[key])) : displayValue(rightValues[key]);
    const changed = JSON.stringify(leftValues[key] ?? null) !== JSON.stringify(rightValues[key] ?? null);
    verdictBody.append(
      h("tr", { class: changed ? "compare-changed" : "" }, h("td", {}, label), h("td", { class: "mono" }, leftText), h("td", { class: "mono" }, rightText))
    );
  }
  root.append(
    panel(
      "Verdict and identity",
      t(verdict.changed ? "verdict changed" : "verdict identical"),
      h(
        "table",
        {},
        h("thead", {}, h("tr", {}, h("th", {}, t("Field")), h("th", {}, left.name), h("th", {}, right.name))),
        verdictBody
      ),
      true
    )
  );
  const trace = data.trace || {};
  const kindBody = h("tbody");
  for (const row of trace.by_kind || []) {
    kindBody.append(
      h(
        "tr",
        { class: row.delta ? "compare-changed" : "" },
        h("td", { class: "mono" }, row.kind),
        h("td", { class: "num" }, row.left),
        h("td", { class: "num" }, row.right),
        h("td", { class: "num" }, row.delta > 0 ? `+${row.delta}` : row.delta)
      )
    );
  }
  const traceParts = [
    h(
      "table",
      {},
      h("thead", {}, h("tr", {}, h("th", {}, t("Kind")), h("th", {}, t("Left")), h("th", {}, t("Right")), h("th", {}, t("Delta")))),
      kindBody
    ),
  ];
  if (trace.first_difference) {
    const diff = trace.first_difference;
    traceParts.push(
      h(
        "div",
        { class: "panel-body" },
        h("strong", {}, t("First event difference at index {index}", { index: diff.index })),
        h("pre", { class: "json" }, JSON.stringify({ left: diff.left, right: diff.right }, null, 2))
      )
    );
  }
  root.append(
    panel(
      "Trace",
      trace.changed
        ? t("{left} → {right} event(s), different", { left: trace.left_events, right: trace.right_events })
        : t("{left} event(s), identical", { left: trace.left_events }),
      h("div", {}, traceParts),
      true
    )
  );
  const files = data.files || {};
  const fileRows = [
    [t("Only left"), files.only_left || []],
    [t("Only right"), files.only_right || []],
    [t("Changed size"), files.changed_paths || []],
  ];
  root.append(
    panel(
      "Artifact files",
      t(files.changed ? "file set changed" : "file set identical"),
      kv(fileRows.map(([label, values]) => [label, chipList(values, "mono")]))
    )
  );
}

function fileGrid(runName, files) {
  if (!files || files.length === 0) return h("div", { class: "empty" }, t("This run wrote no files."));
  const grid = h("div", { class: "file-grid" });
  for (const file of files) {
    const url = fileUrl(runName, file.path);
    const suffix = file.path.includes(".") ? file.path.split(".").pop().toUpperCase() : "FILE";
    const card = h(
      "a",
      { class: "file-card", href: url, target: "_blank", rel: "noopener" },
      isImage(file.path)
        ? h("img", { src: url, alt: file.path, loading: "lazy" })
        : h("span", { class: "file-kind" }, suffix),
      h("span", { class: "file-name" }, file.path),
      h("span", { class: "file-size" }, formatBytes(file.size))
    );
    grid.append(card);
  }
  return grid;
}

function traceTable(events) {
  if (!events || events.length === 0) return h("div", { class: "empty" }, t("No trace events."));
  const shown = events.slice(0, 800);
  const body = h("tbody");
  shown.forEach((event, index) => {
    const detail = event.detail == null ? "" : JSON.stringify(event.detail, null, 2);
    const context =
      event.detail && typeof event.detail === "object" && event.detail.context
        ? String(event.detail.context)
        : "—";
    body.append(
      h(
        "tr",
        {},
        h("td", { class: "num" }, index + 1),
        h("td", { class: "mono" }, event.kind || "—"),
        h("td", { class: "mono" }, event.pointer || "—"),
        h("td", { class: "mono" }, context),
        h("td", { class: "mono" }, event.action || "—"),
        h("td", {}, event.status ? statusPill(event.status) : ""),
        h("td", {}, detail ? h("details", { class: "trace-detail" }, h("summary", {}, truncate(detail.replace(/\s+/g, " "), 90)), h("pre", {}, detail.slice(0, 20000))) : "")
      )
    );
  });
  const table = h(
    "table",
    {},
    h(
      "thead",
      {},
      h("tr", {}, h("th", {}, "#"), h("th", {}, t("Kind")), h("th", {}, t("Pointer")), h("th", {}, t("Context")), h("th", {}, t("Action")), h("th", {}, t("Status")), h("th", {}, t("Detail")))
    ),
    body
  );
  if (events.length > shown.length) {
    return h(
      "div",
      {},
      table,
      h("div", { class: "panel-body muted" }, t("Showing {shown} of {total} events.", { shown: shown.length, total: events.length }))
    );
  }
  return table;
}

function renderError(error) {
  const root = viewRoot();
  root.replaceChildren();
  root.append(pageHead(t("Console error"), String(error && error.message ? error.message : error)));
  root.append(
    h("div", { class: "error-box" }, t("The console could not read this view. Check the server terminal for details."))
  );
}

function reportConsoleError(error) {
  const message = error && error.message ? error.message : String(error);
  document.documentElement.dataset.consoleError = message;
  const root = document.getElementById("view");
  if (root && !root.querySelector(".fatal-error")) {
    root.replaceChildren(
      h("div", { class: "error-box fatal-error", id: "console-error", role: "alert" }, `Console UI error: ${message}`)
    );
  }
}

function applyDeepLink() {
  const params = new URLSearchParams(window.location.search);
  const view = params.get("view");
  const run = params.get("run");
  const plan = params.get("plan");
  const flow = params.get("flow");
  if (run) {
    showRun(run);
    return true;
  }
  if (plan) {
    if (view === "matrix") showMatrix(plan);
    else showSuiteResult(plan);
    return true;
  }
  if (view === "history") {
    showHistory(params.get("tab") || "runs");
    return true;
  }
  if (view === "actions") {
    showActions();
    return true;
  }
  if (view === "run") {
    showRunner(true);
    return true;
  }
  if (flow) {
    showExplore();
    selectFlow(flow);
    return true;
  }
  if (view === "explore") {
    showExplore();
    return true;
  }
  return false;
}

function boot() {
  try {
    const requestedLang = new URLSearchParams(window.location.search).get("lang");
    if (requestedLang === "zh" || requestedLang === "en") {
      state.lang = requestedLang;
      writeStored("flowwright.console.lang", requestedLang);
    }
  } catch (_error) {
    // URL parsing is best-effort; the stored/default language still applies.
  }
  applyStaticI18n();
  applyTheme();
  const initialWorkspace = document.getElementById("workspace");
  if (initialWorkspace && !state.overview) initialWorkspace.textContent = t("loading…");

  const themeButton = document.getElementById("theme-toggle");
  if (themeButton) {
    themeButton.addEventListener("click", () => {
      const index = THEME_CYCLE.indexOf(state.themePref);
      state.themePref = THEME_CYCLE[(index + 1) % THEME_CYCLE.length];
      applyTheme();
    });
  }
  const langButton = document.getElementById("lang-toggle");
  if (langButton) {
    langButton.addEventListener("click", () => setLanguage(state.lang === "zh" ? "en" : "zh"));
  }
  if (window.matchMedia) {
    const query = window.matchMedia("(prefers-color-scheme: dark)");
    if (query.addEventListener) {
      query.addEventListener("change", () => {
        if (state.themePref === "system") applyTheme();
      });
    }
  }

  loadAllData()
    .then(() => {
      renderWorkspace();
      if (!applyDeepLink()) showExplore();
    })
    .catch(renderError);

  document.querySelectorAll("#nav button").forEach((button) => {
    button.addEventListener("click", () => {
      const view = button.dataset.view;
      if (view === "explore") showExplore();
      else if (view === "run") showRunner(true);
      else if (view === "history") showHistory("runs");
      else if (view === "actions") showActions();
    });
  });

  document.addEventListener("keydown", (event) => {
    const active = document.activeElement;
    const isInput = active && (active.tagName === "INPUT" || active.tagName === "TEXTAREA");
    if (event.key === "/" && !isInput) {
      const search = document.querySelector("[data-flow-search]");
      if (search) {
        event.preventDefault();
        search.focus();
      }
    } else if (event.key === "Escape" && active && active.matches && active.matches("[data-flow-search]")) {
      active.value = "";
      state.filter = "";
      if (typeof state.onFilterChanged === "function") state.onFilterChanged();
      active.blur();
    }
  });
}

window.addEventListener("error", (event) => reportConsoleError(event.error || event.message));
window.addEventListener("unhandledrejection", (event) => reportConsoleError(event.reason));
boot();
