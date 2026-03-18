import { useEffect, useMemo, useState } from "react";
import DOMPurify from "dompurify";
import { marked } from "marked";

type BackendType = "pipeline" | "hybrid-auto-engine";
type OutputLevel = "standard" | "complete";
type TaskStatus =
  | "draft"
  | "uploading"
  | "queued"
  | "running"
  | "partial_success"
  | "done"
  | "error";
type PreviewKind = "markdown" | "json" | "image" | "other";

type FileItemState = {
  name: string;
  index: number;
  status: "queued" | "running" | "done" | "error";
  stage: string;
  error: string | null;
};

type ServerFile = {
  path: string;
  size: number;
};

type TaskProgress = {
  total_files: number;
  completed_files: number;
  failed_files: number;
  current_file: string | null;
  current_index: number | null;
  percent: number;
};

type TaskRecord = {
  localId: string;
  taskName: string;
  backend: BackendType;
  parseMethod: string;
  language: string;
  outputLevel: OutputLevel;
  formulaEnable: boolean;
  tableEnable: boolean;
  createdAt: string;
  status: TaskStatus;
  stage: string;
  message: string;
  uploadProgress: number;
  taskId?: string;
  fileNames: string[];
  fileItems: FileItemState[];
  progress: TaskProgress;
  files: ServerFile[];
  error: string | null;
};

type DraftTask = {
  taskName: string;
  backend: BackendType;
  parseMethod: string;
  language: string;
  outputLevel: OutputLevel;
  formulaEnable: boolean;
  tableEnable: boolean;
  files: File[];
};

type PreviewState = {
  taskId: string | null;
  pdfName: string | null;
  path: string | null;
  content: string;
  kind: PreviewKind;
  loading: boolean;
  error: string | null;
};

type DebugLogEntry = {
  id: string;
  time: string;
  message: string;
};

type TaskStatusResponse = {
  status: TaskStatus;
  stage: string;
  message: string;
  files?: ServerFile[];
  file_items?: FileItemState[];
  progress?: TaskProgress;
  error?: string | null;
};

type ServerTaskState = TaskStatusResponse & {
  task_id: string;
  task_name?: string;
  backend: BackendType;
  parse_method: string;
  file_names: string[];
  file_items?: FileItemState[];
  progress?: TaskProgress;
  files?: ServerFile[];
  created_at?: string;
  request_options?: {
    task_name?: string;
    lang_list?: string[];
    formula_enable?: boolean;
    table_enable?: boolean;
    return_middle_json?: boolean;
    return_model_output?: boolean;
    return_content_list?: boolean;
  };
};

type GroupedFiles = {
  pdfName: string;
  files: ServerFile[];
};

type TreeNode = {
  key: string;
  name: string;
  path: string;
  kind: "folder" | "file";
  size?: number;
  children?: TreeNode[];
};

const API_PREFIX = "/api";
const STORAGE_KEY = "mineru-web-tasks-v1";

const defaultPreview: PreviewState = {
  taskId: null,
  pdfName: null,
  path: null,
  content: "",
  kind: "other",
  loading: false,
  error: null,
};

function createDraft(): DraftTask {
  return {
    taskName: "",
    backend: "hybrid-auto-engine",
    parseMethod: "auto",
    language: "en",
    outputLevel: "standard",
    formulaEnable: true,
    tableEnable: true,
    files: [],
  };
}

function stripExtension(name: string): string {
  return name.replace(/\.[^.]+$/, "");
}

function createId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `id-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

function createLocalTask(draft: DraftTask): TaskRecord {
  const fileNames = draft.files.map((file) => stripExtension(file.name));
  return {
    localId: createId(),
    taskName: draft.taskName.trim() || `任务 ${new Date().toLocaleString("zh-CN")}`,
    backend: draft.backend,
    parseMethod: draft.parseMethod,
    language: draft.language,
    outputLevel: draft.outputLevel,
    formulaEnable: draft.formulaEnable,
    tableEnable: draft.tableEnable,
    createdAt: new Date().toISOString(),
    status: "uploading",
    stage: "uploading",
    message: "正在上传文件",
    uploadProgress: 0,
    fileNames,
    fileItems: fileNames.map((name, index) => ({
      name,
      index,
      status: "queued",
      stage: "uploading",
      error: null,
    })),
    progress: {
      total_files: fileNames.length,
      completed_files: 0,
      failed_files: 0,
      current_file: fileNames[0] ?? null,
      current_index: fileNames[0] ? 0 : null,
      percent: 0,
    },
    files: [],
    error: null,
  };
}

function loadTasks(): TaskRecord[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    return raw ? (JSON.parse(raw) as TaskRecord[]) : [];
  } catch {
    return [];
  }
}

function saveTasks(tasks: TaskRecord[]) {
  window.localStorage.setItem(STORAGE_KEY, JSON.stringify(tasks));
}

function fromServerTask(task: ServerTaskState): TaskRecord {
  const options = task.request_options ?? {};
  const complete = Boolean(
    options.return_middle_json || options.return_model_output || options.return_content_list,
  );
  return {
    localId: task.task_id,
    taskId: task.task_id,
    taskName: task.task_name || options.task_name || `任务 ${task.task_id.slice(0, 8)}`,
    backend: task.backend,
    parseMethod: task.parse_method,
    language: options.lang_list?.[0] ?? "en",
    outputLevel: complete ? "complete" : "standard",
    formulaEnable: Boolean(options.formula_enable ?? true),
    tableEnable: Boolean(options.table_enable ?? true),
    createdAt: task.created_at ?? new Date().toISOString(),
    status: task.status,
    stage: task.stage,
    message: task.message,
    uploadProgress: task.progress?.percent ?? 0,
    fileNames: task.file_names ?? [],
    fileItems: task.file_items ?? [],
    progress:
      task.progress ?? {
        total_files: task.file_names?.length ?? 0,
        completed_files: 0,
        failed_files: 0,
        current_file: null,
        current_index: null,
        percent: 0,
      },
    files: task.files ?? [],
    error: task.error ?? null,
  };
}

function formatTime(iso: string): string {
  return new Date(iso).toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function truncateMiddle(value: string, keep = 12): string {
  if (value.length <= keep * 2) return value;
  return `${value.slice(0, keep)}...${value.slice(-keep)}`;
}

function canOpenResults(task: TaskRecord): boolean {
  return task.status === "done" || task.status === "partial_success";
}

function buildSubmitPayload(draft: DraftTask): Record<string, string> {
  const complete = draft.outputLevel === "complete";
  return {
    task_name: draft.taskName.trim(),
    backend: draft.backend,
    parse_method: draft.parseMethod,
    lang_list: draft.language,
    formula_enable: String(draft.formulaEnable),
    table_enable: String(draft.tableEnable),
    return_md: "true",
    return_images: "false",
    return_middle_json: String(complete),
    return_model_output: String(complete),
    return_content_list: String(complete),
  };
}

function classifyPath(path: string): PreviewKind {
  if (path.endsWith(".md")) return "markdown";
  if (path.endsWith(".json")) return "json";
  if (/\.(png|jpg|jpeg|webp|gif)$/i.test(path)) return "image";
  return "other";
}

function normalizeRelativePath(path: string): string {
  const normalized = path.replace(/\\/g, "/");
  const parts = normalized.split("/");
  const stack: string[] = [];
  for (const part of parts) {
    if (!part || part === ".") continue;
    if (part === "..") {
      stack.pop();
      continue;
    }
    stack.push(part);
  }
  return stack.join("/");
}

function dirname(path: string): string {
  const normalized = normalizeRelativePath(path);
  const index = normalized.lastIndexOf("/");
  return index === -1 ? "" : normalized.slice(0, index);
}

function resolvePreviewPath(basePath: string, target: string): string {
  if (!target) return target;
  if (/^(?:[a-z]+:)?\/\//i.test(target) || target.startsWith("data:") || target.startsWith("#")) {
    return target;
  }
  if (target.startsWith("/")) {
    return normalizeRelativePath(target.slice(1));
  }
  const baseDir = dirname(basePath);
  return normalizeRelativePath(baseDir ? `${baseDir}/${target}` : target);
}

function buildTaskFileUrl(taskId: string, path: string): string {
  return `${API_PREFIX}/file_parse_file/${taskId}?path=${encodeURIComponent(path)}`;
}

function rewriteMarkdownPreviewHtml(html: string, taskId: string, markdownPath: string): string {
  const parser = new DOMParser();
  const document = parser.parseFromString(html, "text/html");

  for (const image of document.querySelectorAll("img")) {
    const src = image.getAttribute("src");
    if (!src) continue;
    const resolvedPath = resolvePreviewPath(markdownPath, src);
    if (resolvedPath !== src) {
      image.setAttribute("src", buildTaskFileUrl(taskId, resolvedPath));
    }
  }

  for (const link of document.querySelectorAll("a")) {
    const href = link.getAttribute("href");
    if (!href) continue;
    const resolvedPath = resolvePreviewPath(markdownPath, href);
    if (resolvedPath !== href) {
      link.setAttribute("href", buildTaskFileUrl(taskId, resolvedPath));
      link.setAttribute("target", "_blank");
      link.setAttribute("rel", "noreferrer");
    }
  }

  return document.body.innerHTML;
}

function groupFilesByPdf(files: ServerFile[]): GroupedFiles[] {
  const grouped = new Map<string, ServerFile[]>();
  for (const file of files) {
    const pdfName = file.path.split("/")[0] ?? "unknown";
    const current = grouped.get(pdfName) ?? [];
    current.push(file);
    grouped.set(pdfName, current);
  }
  return [...grouped.entries()]
    .map(([pdfName, pdfFiles]) => ({
      pdfName,
      files: pdfFiles.sort((a, b) => a.path.localeCompare(b.path)),
    }))
    .sort((a, b) => a.pdfName.localeCompare(b.pdfName));
}

function buildFileTree(group: GroupedFiles): TreeNode[] {
  const root: TreeNode[] = [];
  for (const file of group.files) {
    const parts = file.path.split("/").slice(1);
    let pointer = root;
    let currentPath = group.pdfName;
    parts.forEach((part, index) => {
      currentPath = `${currentPath}/${part}`;
      const isLast = index === parts.length - 1;
      const existing = pointer.find((node) => node.name === part);
      if (existing) {
        if (!isLast) pointer = existing.children ?? [];
        return;
      }
      const nextNode: TreeNode = isLast
        ? { key: currentPath, name: part, path: file.path, kind: "file", size: file.size }
        : { key: currentPath, name: part, path: currentPath, kind: "folder", children: [] };
      pointer.push(nextNode);
      if (!isLast) pointer = nextNode.children ?? [];
    });
  }
  const sortNodes = (nodes: TreeNode[]) => {
    nodes.sort((a, b) => {
      if (a.kind !== b.kind) return a.kind === "folder" ? -1 : 1;
      return a.name.localeCompare(b.name);
    });
    nodes.forEach((node) => {
      if (node.children) sortNodes(node.children);
    });
  };
  sortNodes(root);
  return root;
}

async function fetchTaskStatus(taskId: string): Promise<TaskStatusResponse> {
  const response = await fetch(`${API_PREFIX}/file_parse_status/${taskId}`);
  if (!response.ok) throw new Error(`获取任务状态失败: ${taskId}`);
  return (await response.json()) as TaskStatusResponse;
}

async function fetchTaskList(): Promise<TaskRecord[]> {
  const response = await fetch(`${API_PREFIX}/file_parse_tasks?limit=200`);
  if (!response.ok) throw new Error("获取任务列表失败");
  const payload = (await response.json()) as { tasks: ServerTaskState[] };
  return (payload.tasks ?? []).map(fromServerTask);
}

async function fetchTextFile(taskId: string, path: string) {
  const response = await fetch(
    `${API_PREFIX}/file_parse_file/${taskId}?path=${encodeURIComponent(path)}`,
  );
  if (!response.ok) throw new Error("加载预览文件失败");
  return response.text();
}

async function submitTaskUpload(
  draft: DraftTask,
  onProgress: (percent: number) => void,
  onLog: (message: string) => void,
): Promise<{ task_id: string }> {
  const form = new FormData();
  for (const file of draft.files) form.append("files", file);
  const payload = buildSubmitPayload(draft);
  for (const [key, value] of Object.entries(payload)) form.append(key, value);

  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_PREFIX}/file_parse_async`);
    xhr.timeout = 10 * 60 * 1000;
    onLog(`开始发送请求: ${API_PREFIX}/file_parse_async`);
    xhr.upload.onprogress = (event) => {
      if (!event.lengthComputable) return;
      onProgress(Math.round((event.loaded / event.total) * 100));
      onLog(`上传进度 ${Math.round((event.loaded / event.total) * 100)}% (${event.loaded}/${event.total})`);
    };
    xhr.onloadstart = () => onLog("浏览器已开始上传文件");
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(JSON.parse(xhr.responseText) as { task_id: string });
        return;
      }
      reject(new Error(xhr.responseText || `上传失败: ${xhr.status}`));
    };
    xhr.onerror = () => reject(new Error("上传失败"));
    xhr.ontimeout = () => reject(new Error("上传超时，请检查本机代理设置或网络连通性"));
    xhr.onabort = () => reject(new Error("上传已中断"));
    xhr.send(form);
  });
}

async function downloadTaskZip(task: TaskRecord) {
  if (!task.taskId) return;
  const link = document.createElement("a");
  link.href = `${API_PREFIX}/file_parse_download/${task.taskId}`;
  link.download = `${task.taskName}.zip`;
  link.click();
}

async function deleteTaskRequest(taskId: string) {
  const response = await fetch(`${API_PREFIX}/file_parse_task/${taskId}`, {
    method: "DELETE",
  });
  if (!response.ok) {
    const message = await response.text();
    throw new Error(message || "删除任务失败");
  }
}

function mergeTaskStatus(task: TaskRecord, payload: TaskStatusResponse): TaskRecord {
  return {
    ...task,
    status: payload.status,
    stage: payload.stage,
    message: payload.message,
    files: payload.files ?? task.files,
    fileItems: payload.file_items ?? task.fileItems,
    progress: payload.progress ?? task.progress,
    error: payload.error ?? null,
  };
}

function pickDefaultPreview(task: TaskRecord): { pdfName: string | null; path: string | null } {
  const groups = groupFilesByPdf(task.files);
  const firstGroup = groups[0];
  if (!firstGroup) return { pdfName: null, path: null };
  const defaultFile =
    firstGroup.files.find((file) => file.path.endsWith(".md")) ?? firstGroup.files[0] ?? null;
  return {
    pdfName: firstGroup.pdfName,
    path: defaultFile?.path ?? null,
  };
}

function getFileStageLabel(item: FileItemState): string | null {
  const stage = (item.stage || "").trim();
  const status = (item.status || "").trim();
  if (!stage) return null;
  if (stage.toLowerCase() === status.toLowerCase()) return null;
  return stage;
}

export default function App() {
  const [tasks, setTasks] = useState<TaskRecord[]>([]);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [taskFilter, setTaskFilter] = useState<"all" | TaskStatus>("all");
  const [composerOpen, setComposerOpen] = useState(false);
  const [draft, setDraft] = useState<DraftTask>(createDraft());
  const [submitting, setSubmitting] = useState(false);
  const [debugLogs, setDebugLogs] = useState<DebugLogEntry[]>([]);
  const [preview, setPreview] = useState<PreviewState>(defaultPreview);
  const [taskPanelCollapsed, setTaskPanelCollapsed] = useState(false);
  const [filePanelCollapsed, setFilePanelCollapsed] = useState(false);
  const [expandedPdfs, setExpandedPdfs] = useState<Record<string, boolean>>({});
  const [expandedFolders, setExpandedFolders] = useState<Record<string, boolean>>({});

  useEffect(() => {
    async function loadRemoteTasks() {
      try {
        const remoteTasks = await fetchTaskList();
        appendDebugLog(`task-list loaded ${remoteTasks.length} tasks from server`);
        setTasks(remoteTasks);
      } catch {
        appendDebugLog("task-list fallback to local cache");
        setTasks(loadTasks());
      }
    }
    void loadRemoteTasks();
  }, []);

  useEffect(() => {
    saveTasks(tasks);
  }, [tasks]);

  useEffect(() => {
    if (!selectedTaskId && tasks[0]) setSelectedTaskId(tasks[0].localId);
  }, [selectedTaskId, tasks]);

  useEffect(() => {
    const active = tasks.filter(
      (task) => task.taskId && ["uploading", "queued", "running"].includes(task.status),
    );
    if (!active.length) return;

    const timer = window.setInterval(() => {
      void Promise.allSettled(active.map((task) => fetchTaskStatus(task.taskId!))).then((results) => {
        setTasks((current) =>
          current.map((task) => {
            const index = active.findIndex((item) => item.localId === task.localId);
            const result = results[index];
            if (!result || result.status !== "fulfilled") return task;
            if (task.status !== result.value.status || task.stage !== result.value.stage) {
              appendDebugLog(
                `task-status ${task.taskId ?? task.localId} ${task.status}/${task.stage} -> ${result.value.status}/${result.value.stage}`,
              );
            }
            return mergeTaskStatus(task, result.value);
          }),
        );
      });
    }, 3000);

    return () => window.clearInterval(timer);
  }, [tasks]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      void fetchTaskList()
        .then((remoteTasks) => {
          setTasks((current) => {
            const currentUploading = current.filter((task) => !task.taskId);
            return [...currentUploading, ...remoteTasks];
          });
        })
        .catch(() => undefined);
    }, 5000);

    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    if (composerOpen) {
      setDebugLogs([]);
      appendDebugLog("composer opened");
    }
  }, [composerOpen]);

  const visibleTasks =
    taskFilter === "all" ? tasks : tasks.filter((task) => task.status === taskFilter);
  const selectedTask = tasks.find((task) => task.localId === selectedTaskId) ?? null;
  const groupedFiles = useMemo(
    () => (selectedTask ? groupFilesByPdf(selectedTask.files) : []),
    [selectedTask],
  );

  function appendDebugLog(message: string) {
    const entry: DebugLogEntry = {
      id: createId(),
      time: new Date().toLocaleTimeString("zh-CN", { hour12: false }),
      message,
    };
    console.log(`[submit-debug ${entry.time}] ${message}`);
    setDebugLogs((current) => [...current.slice(-79), entry]);
  }

  useEffect(() => {
    if (!selectedTask) return;
    setExpandedPdfs((current) => {
      const next = { ...current };
      for (const item of selectedTask.fileItems) {
        if (!(item.name in next)) next[item.name] = true;
      }
      return next;
    });
  }, [selectedTask]);

  useEffect(() => {
    if (!selectedTask || !canOpenResults(selectedTask)) {
      setPreview(defaultPreview);
      return;
    }
    if (
      preview.taskId === (selectedTask.taskId ?? null) &&
      preview.path &&
      selectedTask.files.some((file) => file.path === preview.path)
    ) {
      return;
    }
    const nextPreview = pickDefaultPreview(selectedTask);
    setPreview({
      taskId: selectedTask.taskId ?? null,
      pdfName: nextPreview.pdfName,
      path: nextPreview.path,
      content: "",
      kind: nextPreview.path ? classifyPath(nextPreview.path) : "other",
      loading: false,
      error: null,
    });
  }, [preview.path, selectedTask]);

  useEffect(() => {
    async function loadPreview() {
      if (!preview.taskId || !preview.path) return;
      const kind = classifyPath(preview.path);
      if (kind === "image") {
        setPreview((current) => ({
          ...current,
          kind,
          content: "",
          loading: false,
          error: null,
        }));
        return;
      }

      setPreview((current) => ({
        ...current,
        kind,
        loading: true,
        error: null,
      }));

      try {
        const text = await fetchTextFile(preview.taskId, preview.path);
        setPreview((current) => ({
          ...current,
          kind,
          content: text,
          loading: false,
          error: null,
        }));
      } catch (error) {
        setPreview((current) => ({
          ...current,
          loading: false,
          error: error instanceof Error ? error.message : "加载预览失败",
        }));
      }
    }

    void loadPreview();
  }, [preview.path, preview.taskId]);

  async function handleSubmit() {
    appendDebugLog(`submit click task="${draft.taskName || "(empty)"}" files=${draft.files.length}`);
    if (!draft.files.length || submitting) {
      appendDebugLog("submit blocked: no files or already submitting");
      return;
    }
    setSubmitting(true);
    setDebugLogs((current) => current.slice(-79));
    appendDebugLog(`submit payload backend=${draft.backend} lang=${draft.language} output=${draft.outputLevel}`);
    appendDebugLog(`submit files ${draft.files.map((file) => `${file.name} (${file.size})`).join(", ")}`);

    const localTask = createLocalTask(draft);
    appendDebugLog(`local task created ${localTask.localId}`);
    setTasks((current) => [localTask, ...current]);
    setSelectedTaskId(localTask.localId);

    try {
      const result = await submitTaskUpload(draft, (percent) => {
        setTasks((current) =>
          current.map((task) =>
            task.localId === localTask.localId
              ? {
                  ...task,
                  uploadProgress: percent,
                  progress: { ...task.progress, percent },
                }
              : task,
          ),
        );
      }, appendDebugLog);

      appendDebugLog(`server task created ${result.task_id}`);
      const serverStatus = await fetchTaskStatus(result.task_id);
      appendDebugLog(`initial status ${serverStatus.status}/${serverStatus.stage}`);
      setTasks((current) =>
        current.map((task) =>
          task.localId === localTask.localId
            ? { ...mergeTaskStatus(task, serverStatus), taskId: result.task_id }
            : task,
        ),
      );
      setDraft(createDraft());
      appendDebugLog("submit success");
      setComposerOpen(false);
    } catch (error) {
      appendDebugLog(
        `submit failed ${error instanceof Error ? error.message : "unknown error"}`,
      );
      setTasks((current) =>
        current.map((task) =>
          task.localId === localTask.localId
            ? {
                ...task,
                status: "error",
                stage: "error",
                message: "上传失败",
                error: error instanceof Error ? error.message : "上传失败",
              }
            : task,
        ),
      );
    } finally {
      appendDebugLog("submit finished");
      setSubmitting(false);
    }
  }

  function updateDraft<K extends keyof DraftTask>(key: K, value: DraftTask[K]) {
    if (key === "files") {
      const files = value as File[];
      appendDebugLog(
        `draft files updated count=${files.length} names=${files.map((file) => file.name).join(", ") || "-"}`,
      );
    }
    setDraft((current) => ({ ...current, [key]: value }));
  }

  function togglePdf(pdfName: string) {
    setExpandedPdfs((current) => ({ ...current, [pdfName]: !current[pdfName] }));
  }

  function toggleFolder(path: string) {
    setExpandedFolders((current) => ({ ...current, [path]: !current[path] }));
  }

  function isFolderExpanded(path: string, name: string) {
    if (path in expandedFolders) return expandedFolders[path];
    return name !== "images";
  }

  async function handlePrimaryDownload() {
    if (!selectedTask || !canOpenResults(selectedTask)) return;
    await downloadTaskZip(selectedTask);
  }

  async function handleDeleteTask() {
    if (!selectedTask?.taskId) return;
    if (!window.confirm(`确定删除任务“${selectedTask.taskName}”及其结果文件吗？`)) return;

    try {
      await deleteTaskRequest(selectedTask.taskId);
      setTasks((current) => current.filter((task) => task.localId !== selectedTask.localId));
      setSelectedTaskId((current) => (current === selectedTask.localId ? null : current));
      setPreview(defaultPreview);
    } catch (error) {
      window.alert(error instanceof Error ? error.message : "删除任务失败");
    }
  }

  function renderTree(nodes: TreeNode[], pdfName: string, depth = 0) {
    return (
      <ul className={`tree tree-depth-${depth}`}>
        {nodes.map((node) => {
          if (node.kind === "folder") {
            const open = isFolderExpanded(node.path, node.name);
            return (
              <li key={node.key}>
                <button className="tree-folder" onClick={() => toggleFolder(node.path)}>
                  <span className="tree-arrow">{open ? "▾" : "▸"}</span>
                  <span className="tree-label">{node.name}</span>
                </button>
                {open && node.children?.length ? renderTree(node.children, pdfName, depth + 1) : null}
              </li>
            );
          }

          return (
            <li key={node.key}>
              <button
                className={`tree-file ${preview.path === node.path ? "selected" : ""}`}
                onClick={() =>
                  setPreview({
                    taskId: selectedTask?.taskId ?? null,
                    pdfName,
                    path: node.path,
                    content: "",
                    kind: classifyPath(node.path),
                    loading: false,
                    error: null,
                  })
                }
                title={node.name}
              >
                <span className="tree-file-name">{truncateMiddle(node.name)}</span>
                <span className="tree-file-size">{formatSize(node.size ?? 0)}</span>
              </button>
            </li>
          );
        })}
      </ul>
    );
  }

  function renderPreview() {
    if (preview.loading) return <div className="preview-empty">正在加载预览...</div>;
    if (preview.error) return <div className="preview-empty error-text">{preview.error}</div>;
    if (!preview.path || !preview.taskId) {
      return <div className="preview-empty">请选择一个生成结果进行预览。</div>;
    }
    if (preview.kind === "markdown") {
      const renderedHtml = rewriteMarkdownPreviewHtml(
        marked.parse(preview.content) as string,
        preview.taskId,
        preview.path,
      );
      return (
        <article
          className="markdown-preview"
          dangerouslySetInnerHTML={{
            __html: DOMPurify.sanitize(renderedHtml),
          }}
        />
      );
    }
    if (preview.kind === "json") return <pre className="code-preview">{preview.content}</pre>;
    if (preview.kind === "image") {
      return (
        <div className="image-preview-wrap">
          <img
            className="image-preview"
              src={`${API_PREFIX}/file_parse_file/${preview.taskId}?path=${encodeURIComponent(preview.path)}`}
            alt={preview.path}
          />
        </div>
      );
    }
    return <div className="preview-empty">该文件类型暂不支持在线预览。</div>;
  }

  return (
    <div className="shell">
      <header className="hero">
        <div className="hero-copy-wrap">
          <p className="eyebrow">MinerU 任务中心</p>
          <h1>批量 PDF 解析工作台</h1>
          <p className="hero-copy">
            一次上传多个 PDF，自动创建任务，按文件查看进度和结果。任务栏和文件树都可以收起，把主界面留给预览区。
          </p>
        </div>
        <div className="hero-actions">
          <button className="primary" onClick={() => setComposerOpen(true)}>
            新建任务
          </button>
          <button className="ghost" onClick={() => window.location.reload()}>
            刷新
          </button>
        </div>
      </header>

      <section className={`workspace ${taskPanelCollapsed ? "task-collapsed" : ""}`}>
        <aside className={`task-panel ${taskPanelCollapsed ? "collapsed" : ""}`}>
          <div className="task-panel-header">
            {!taskPanelCollapsed ? (
              <>
                <div className="task-heading">
                  <p className="eyebrow">队列</p>
                  <h2>任务列表</h2>
                </div>
                <div className="task-filter-row">
                  <select
                    value={taskFilter}
                    onChange={(event) => setTaskFilter(event.target.value as "all" | TaskStatus)}
                  >
                    <option value="all">全部</option>
                    <option value="uploading">上传中</option>
                    <option value="queued">排队中</option>
                    <option value="running">处理中</option>
                    <option value="done">已完成</option>
                    <option value="partial_success">部分完成</option>
                    <option value="error">失败</option>
                  </select>
                  <button className="sidebar-toggle" aria-label="收起任务栏" onClick={() => setTaskPanelCollapsed(true)}>
                    收起
                  </button>
                </div>
              </>
            ) : (
              <button className="ghost rail-button" onClick={() => setTaskPanelCollapsed(false)}>
                展开任务栏
              </button>
            )}
          </div>

          {!taskPanelCollapsed ? (
            <div className="task-list">
              {visibleTasks.length === 0 ? (
                <div className="empty-state">还没有任务。先新建一个批量解析任务。</div>
              ) : (
                visibleTasks.map((task) => (
                  <button
                    key={task.localId}
                    className={`task-card ${task.localId === selectedTaskId ? "active" : ""}`}
                    onClick={() => setSelectedTaskId(task.localId)}
                  >
                    <div className="task-card-top">
                      <strong>{task.taskName}</strong>
                      <span className={`badge ${task.status}`}>{task.status}</span>
                    </div>
                    <p className="task-card-copy">{task.message}</p>
                    <div className="progress-row">
                      <div className="progress-track">
                        <div className="progress-fill" style={{ width: `${task.progress.percent}%` }} />
                      </div>
                      <span>{task.progress.percent}%</span>
                    </div>
                    <div className="task-card-meta">
                      <span>{task.backend}</span>
                      <span>{task.progress.completed_files}/{task.progress.total_files} 已完成</span>
                      <span>{formatTime(task.createdAt)}</span>
                    </div>
                  </button>
                ))
              )}
            </div>
          ) : null}
        </aside>
        
        <main className="detail-panel">
          {!selectedTask ? (
            <div className="empty-state large">从左侧选择一个任务，查看进度和解析结果。</div>
          ) : (
            <>
              <section className="detail-header">
                <div className="detail-header-main">
                  <p className="eyebrow">任务详情</p>
                  <h2>{selectedTask.taskName}</h2>
                  <p className="detail-copy">{selectedTask.message}</p>
                </div>
                <div className="detail-actions">
                  <button
                    className="ghost danger"
                    disabled={!selectedTask.taskId || ["queued", "running", "uploading"].includes(selectedTask.status)}
                    onClick={() => void handleDeleteTask()}
                  >
                    删除任务
                  </button>
                  <button
                    className="primary"
                    disabled={!canOpenResults(selectedTask)}
                    onClick={() => void handlePrimaryDownload()}
                  >
                    下载结果
                  </button>
                </div>
              </section>

              <section className="summary-grid">
                <div className="summary-card">
                  <span>输出级别</span>
                  <strong>{selectedTask.outputLevel === "standard" ? "标准结果" : "完整结果"}</strong>
                </div>
                <div className="summary-card">
                  <span>文件进度</span>
                  <strong>{selectedTask.progress.completed_files}/{selectedTask.progress.total_files}</strong>
                </div>
              </section>

              <section className={`detail-columns ${filePanelCollapsed ? "preview-only" : ""}`}>
                {filePanelCollapsed ? (
                  <button
                    className="sidebar-toggle file-panel-rail"
                    aria-label="展开结果树"
                    onClick={() => setFilePanelCollapsed(false)}
                  >
                    展开
                  </button>
                ) : null}
                {!filePanelCollapsed ? (
                  <div className="file-browser">
                    <div className="section-head file-browser-head">
                      <div className="file-browser-title">
                        <h3>PDF 结果树</h3>
                        <span>已上传 {selectedTask.fileItems.length} 个</span>
                      </div>
                      <button
                        className="sidebar-toggle file-panel-toggle"
                        aria-label="收起结果树"
                        onClick={() => setFilePanelCollapsed(true)}
                      >
                        收起
                      </button>
                    </div>

                    <div className="pdf-groups">
                      {selectedTask.fileItems.map((item) => {
                        const group = groupedFiles.find((entry) => entry.pdfName === item.name);
                        const open = expandedPdfs[item.name] ?? true;
                        const tree = group ? buildFileTree(group) : [];
                        return (
                          <article className="pdf-card" key={item.name}>
                            <button className="pdf-card-top pdf-toggle" onClick={() => togglePdf(item.name)}>
                              <div className="pdf-title">
                                <span className="tree-arrow">{open ? "▾" : "▸"}</span>
                                <div>
                                  <strong>{item.name}.pdf</strong>
                                  {getFileStageLabel(item) ? <p>{getFileStageLabel(item)}</p> : null}
                                </div>
                              </div>
                              <span className={`badge ${item.status}`}>{item.status}</span>
                            </button>

                            {open ? (
                              group ? (
                                <div className="tree-wrap">{renderTree(tree, item.name)}</div>
                              ) : (
                                <div className="file-placeholder">该 PDF 完成后，结果会显示在这里。</div>
                              )
                            ) : null}

                            {item.error ? <p className="inline-error">{item.error}</p> : null}
                          </article>
                        );
                      })}
                    </div>
                  </div>
                ) : null}

                <div className="preview-panel">
                  <div className="section-head">
                    <h3>结果预览</h3>
                    <div className="preview-head-actions">
                      <span>{preview.path ?? "尚未选择文件"}</span>
                    </div>
                  </div>
                  {renderPreview()}
                </div>
              </section>
            </>
          )}
        </main>
      </section>

      {composerOpen ? (
        <div className="modal-backdrop" onClick={() => setComposerOpen(false)}>
          <div className="modal" onClick={(event) => event.stopPropagation()}>
            <div className="modal-head">
              <div>
                <p className="eyebrow">创建任务</p>
                <h2>新建批量解析任务</h2>
              </div>
              <button className="icon-button" onClick={() => setComposerOpen(false)}>
                关闭
              </button>
            </div>

            <div className="form-grid">
              <label>
                <span>任务名称</span>
                <input
                  value={draft.taskName}
                  onChange={(event) => updateDraft("taskName", event.target.value)}
                  placeholder="例如：三月合同批量解析"
                />
              </label>
              <label>
                <span>解析后端</span>
                <select
                  value={draft.backend}
                  onChange={(event) => updateDraft("backend", event.target.value as BackendType)}
                >
                  <option value="hybrid-auto-engine">Hybrid Auto Engine</option>
                  <option value="pipeline">Pipeline</option>
                </select>
              </label>
              <label>
                <span>语言</span>
                <select
                  value={draft.language}
                  onChange={(event) => updateDraft("language", event.target.value)}
                >
                  <option value="en">英文</option>
                  <option value="ch">中文</option>
                  <option value="japan">日文</option>
                </select>
              </label>
              <label>
                <span>输出级别</span>
                <select
                  value={draft.outputLevel}
                  onChange={(event) => updateDraft("outputLevel", event.target.value as OutputLevel)}
                >
                  <option value="standard">标准结果：md + 图片</option>
                  <option value="complete">完整结果：md + 图片 + JSON</option>
                </select>
              </label>
            </div>

            <div className="switch-row">
              <label className="toggle">
                <input
                  type="checkbox"
                  checked={draft.formulaEnable}
                  onChange={(event) => updateDraft("formulaEnable", event.target.checked)}
                />
                <span>启用公式解析</span>
              </label>
              <label className="toggle">
                <input
                  type="checkbox"
                  checked={draft.tableEnable}
                  onChange={(event) => updateDraft("tableEnable", event.target.checked)}
                />
                <span>启用表格解析</span>
              </label>
            </div>

            <label className="upload-zone">
              <input
                type="file"
                accept="application/pdf"
                multiple
                onChange={(event) => updateDraft("files", Array.from(event.target.files ?? []))}
              />
              <strong>拖拽 PDF 到这里，或一次选择多个文件</strong>
              <p>上传完成后，任务会自动开始解析。</p>
            </label>

            <ul className="draft-file-list">
              {draft.files.length === 0 ? (
                <li className="file-placeholder">还没有选择 PDF。</li>
              ) : (
                draft.files.map((file) => (
                  <li key={`${file.name}-${file.size}`}>
                    <span>{file.name}</span>
                    <span>{formatSize(file.size)}</span>
                  </li>
                ))
              )}
            </ul>

            <section className="debug-panel">
              <div className="section-head">
                <h3>提交日志</h3>
                <span>{debugLogs.length} 条</span>
              </div>
              <div className="debug-log-list">
                {debugLogs.length === 0 ? (
                  <div className="debug-log-empty">等待操作...</div>
                ) : (
                  debugLogs.map((entry) => (
                    <div className="debug-log-item" key={entry.id}>
                      <span className="debug-log-time">{entry.time}</span>
                      <span className="debug-log-message">{entry.message}</span>
                    </div>
                  ))
                )}
              </div>
            </section>

            <div className="modal-actions">
              <button className="ghost" onClick={() => setComposerOpen(false)}>
                取消
              </button>
              <button
                className="primary"
                disabled={!draft.files.length || submitting}
                onClick={() => void handleSubmit()}
              >
                {submitting ? "提交中..." : "创建并启动"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
